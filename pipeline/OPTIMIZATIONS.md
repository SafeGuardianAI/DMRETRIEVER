# Pipeline Optimization Proposal

Scope: `pipeline/batch.py`, `pipeline/pipeline.py`, `pipeline/ranker.py`,
`pipeline/sources/*`. Ordered by impact ÷ effort. Estimates assume the
111k-row Bangladesh gpkg and the app's observed ~3 s/event/skill.

## P0 — Throughput (the batch is serial; this is ~90% of wall time)

**1. Parallelize the event loop.**
`main()` runs `events × skills` strictly sequentially. All skills are
I/O-bound (HTTP or subprocess). Run events through a
`ThreadPoolExecutor(max_workers=8)`, keeping one global token-bucket for
the GDELT DOC throttle (its 6 s gap must stay serialized; everything else
can overlap it). Expected: 5–8× wall-time reduction with zero API-policy
changes. ~40 lines in `main()`.

**2. Kill the subprocess-per-event for Open-Meteo.**
`fetch_omflood` / `fetch_omhist` spawn a fresh Python interpreter per
event (~1–2 s startup each, dwarfing the API call). Two fixes, pick one:
(a) call the Open-Meteo REST endpoints directly in-process with the shared
session, or (b) better — Open-Meteo accepts comma-separated coordinate
lists, so batch up to ~100 event centroids per request. Turns 2 N
subprocesses into ⌈N/100⌉ HTTP calls. Biggest single win for omflood/omhist
runs.

**3. Resume / skip-done.**
`floods_run_meta` already records `(event_id, skill, ok)`. Read it at
startup and skip events with `ok=1` unless `--force`. Today a crash at
event 49,999 means a full re-run.

**4. Incremental writes.**
All results accumulate in RAM (`*_rows` lists) and flush once at the end —
unbounded memory and total loss on crash. Flush per chunk of ~200 events
inside the loop (append mode already supports this), and emit the joined
CSV at the end as now.

## P1 — Per-source efficiency

**5. Shared `requests.Session` everywhere.**
`gdelt.py`, `youtube.py`, `osm.py` create a fresh connection (TLS
handshake) per call. Reuse the module-level pooled-session pattern already
added to `google_flood.py`. ~5 lines per module.

**6. Cache GDELT DOC by query signature.**
Thousands of upazila events share the same district name and overlapping
windows → identical DOC queries. Memoize `search_doc` on
`(query, start.date(), end.date())` (dict or `functools.lru_cache` with a
frozen key). Each hit saves an API call **and** a 6 s throttle slot — on
monsoon-season batches this can halve DOC wall time.

**7. YouTube quota guard.**
Each event costs 100 units; free tier = 10,000/day = 100 events. Pre-check
`len(events) × 100` against the quota and fail fast (or auto-truncate with
a warning) instead of silently 403-ing mid-run.

**8. Events CSV → Parquet.**
`gdelt_csv.py` caches the parsed CSV (good) but pays the full
`read_csv` once per process. Convert to Parquet on first load
(`<path>.parquet` side-file): ~10–20× faster cold start, ~5× smaller. Also
pre-sort by `_date` once and slice with `searchsorted` instead of a boolean
mask per event.

## P2 — Reranker (`ranker.py`)

**9. Cheap inference settings.**
Wrap in `torch.inference_mode()` (stronger than `no_grad`), load with
`torch_dtype=torch.float16` on CUDA, and drop `max_length` 512 → 256 —
inputs are titles, rarely >40 tokens; padding to the batch max already
handles it, but shorter cap protects against pathological titles.

**10. Cross-event embedding cache.**
Neighboring events retrieve overlapping article sets. LRU-cache doc
embeddings keyed by text hash (CPU tensors) so each unique title embeds
once per run. With dense district clusters this typically saves 30–60% of
embed time on `--rerank` batches.

**11. Batch the rerank across events.**
Instead of `rerank()` per event, collect all (query, docs) pairs and embed
all docs in one large batched pass — better GPU utilization than 75-doc
mini-batches.

## P3 — GeoPackage I/O

**12. Index the output tables.**
The app reads `SELECT … WHERE event_id = ?` against tables with 10⁵–10⁶
rows and no index → full scans on every tab switch. After each
`write_table`:
`CREATE INDEX IF NOT EXISTS idx_<table>_event ON <table>(event_id)`.
One line; makes the UI reads O(log n).

**13. WAL mode.**
`PRAGMA journal_mode=WAL` on the batch connection lets the Streamlit app
read while the batch writes, eliminating the "database is locked" window
during long runs.

**14. Faster bulk insert.**
`to_sql(..., method="multi", chunksize=5000)` inside a single transaction
per flush — several × faster than default row-at-a-time inserts.

## P4 — Strategy-level (matches the prediction-first plan)

**15. Prioritize events by predicted impact.**
Before processing, intersect the event polygons with current Flood Hub
flash-flood / significant-event polygons (already fetchable in one
parallel batch via `gf.get_polygons_batch`) and sort the queue so
high-impact events run first. Partial runs then cover what matters; this
is the "model prediction as entry point to constrain the social search
space" mechanism, and it cuts spend on the per-call sources (YouTube
quota, DOC throttle slots) for low-impact events.

**16. Evaluation hooks.**
Log per-run precision/recall inputs: matched GroundSource records
(precision) and GDACS events in-window (recall) into `floods_run_meta`, so
each batch run produces the validation signal needed for continuous model
adaptation.

## Suggested order

1 → 2 → 12/13 (one-liners) → 5 → 6 → 3 → 4, then P2 if `--rerank` is used
routinely, then 15/16 when the prediction-first flow lands.
