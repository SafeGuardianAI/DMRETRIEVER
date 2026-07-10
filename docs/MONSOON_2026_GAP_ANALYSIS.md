# Monsoon 2026 — Repo Diagnosis & Gap Analysis

**Date:** 2026-07-10
**Scope:** alignment of this repository against the Monsoon 2026 (June–October)
proposal to Rubiklab: prediction-first flood monitoring for Bangladesh with the
**Predict → Monitor → Verify → Deliver** chain and delivery packages
A (Pilot, 250 reports / 30 verified), B (Standard, 500 reports / ≥100 with
pictures / 100 verified — the client spec), and C (Full season).

Run `python scripts/spec_compliance.py --package B` at any time to measure the
live report store against the selected package.

---

## 1. Verdict

The prototype claim in the proposal is accurate: **the full chain exists and
runs**. Every Package A capability and most of Package B is implemented in
some form. The gaps are concentrated in (a) Package C's advanced features,
(b) operational glue — per-prediction report weighting, natural-distribution
QA, media/picture counting discipline — and (c) repo hygiene (the monitoring
platform was undocumented at the top level; several machine-specific defaults
blocked out-of-the-box runs).

## 2. Chain-by-chain status

### Predict — Google Flood Hub

| Capability | Status | Where |
| --- | --- | --- |
| Riverine gauge forecasts, warning/danger thresholds | ✅ full API client | `pipeline/sources/google_flood.py` |
| Flash-flood alerts (polygons via KML) | ✅ | `google_flood.py` flashFloods endpoints |
| Prediction → targeted search windows (geofence + time pad) | ✅ | `pipeline/flood_trigger.py` |
| **Severity filter actually firing** | ✅ **fixed on this branch** | trigger ranked `EXTREME_DANGER/DANGER/WARNING` but the API emits `EXTREME/SEVERE/ABOVE_NORMAL` — every live gauge silently filtered to zero events. Now ranks on the API vocabulary with the map-threshold names kept as aliases. |
| Scheduled trigger runs (cron during monsoon) | ⚠️ manual CLI only | run `python -m pipeline.flood_trigger` on a schedule |

### Monitor — targeted multi-source collection

| Source | Status | Where |
| --- | --- | --- |
| GDELT (DOC, GKG, CAMEO events) | ✅ | `pipeline/sources/gdelt.py`, `gdelt_bq.py`, `gdelt_csv.py` |
| ReliefWeb, RSS | ✅ | `scripts/bangladesh_flood_signal_pipeline.py` |
| Telegram (backfill + always-on stream) | ✅ | same + `bangladesh_flood_signal_stream.py`, watchlist CSV |
| YouTube | ✅ | `pipeline/sources/youtube.py` |
| Mastodon / Bluesky (supplementary) | ✅ | `bangladesh_flood_signal_pipeline.py` |
| Facebook pages (curated list) — Package B | ✅ gated on `META_SYSTEM_USER_TOKEN` | `scripts/app_helpers.py`, Graph API v25, token in header |
| Facebook groups / Twitter-X (paid, Apify) | ✅ optional | `pipeline/sources/facebook_groups.py`, `twitter.py` |
| Bangla + English collection | ✅ | `pipeline/keywords.py` (canonical bilingual vocabulary) |
| Disaster-specialized AI ranking | ✅ DMRetriever rerank | `pipeline/ranker.py`, `scripts/dmretriever_adapter.py` (33M default) |
| Photos/videos attached for triage | ⚠️ partial | `media_url` exists in the report schema, but only some lanes populate it; picture-count KPI (≥100) depends on it |

### Verify — cross-check against SAR extent

| Capability | Status | Where |
| --- | --- | --- |
| Sentinel-1 SAR change detection (UN-SPIDER method) | ✅ | Stage 1 of `bangladesh_flood_signal_pipeline.py`; JS + geemap variants in `scripts/` |
| Report-vs-extent containment per location/date | ✅ | `api/v3.py` `_sar_flag` (shapely containment against simplified extent) |
| Optical before/after when skies allow | ✅ | `pipeline/sources/sentinel2.py` (+ Dynamic World water) |
| Operator triage queue (verify / reject / need-more) | ✅ | React v3 console (`frontend/src/v3/`), Streamlit fallback (`scripts/app_v3.py dashboard`), decisions persisted to DuckDB/JSON |
| Exposed-population estimates | ✅ GHSL overlay | Stage 1 pipeline; Flood Hub `affectedPopulation` surfaced in `app_v2.py` |

### Deliver — structured outputs

| Capability | Status | Where |
| --- | --- | --- |
| Incident database (CSV/GeoJSON) | ✅ | `scripts/app_v3.py export reports\|verified` |
| Flood-extent maps | ✅ | `app_v3.py map` (folium HTML), kepler maps in Streamlit apps |
| Operator dashboard | ✅ | FastAPI (`api/`) + React (`frontend/`), Streamlit v2/v3 |
| KPI tracking vs client spec (500/100/100) | ✅ targets already encoded | `scripts/app_v3.py` `KPI_TARGETS` |
| **Package-tier compliance check (A/B/C + natural distribution)** | ✅ **added on this branch** | `scripts/spec_compliance.py` |
| Mid-season / final report generation | ⚠️ manual | operator deliverable; snapshot JSON feeds it |
| Cross-year comparison (2023/2024/2025 monsoons) | ⚠️ data exists (historical gpkg events), no comparison view | `pipeline/batch.py` over historical events; build a comparison notebook/page |

## 3. Package C gaps (in proposal order)

| Feature | Status |
| --- | --- |
| VIIRS nighttime-lights outage detection | ✅ **added on this branch** — `pipeline/sources/viirs.py` (VNP46A2 baseline-vs-event ratio detection, area stats, thumbnail, optional polygons). Not yet wired into batch/dashboard. |
| Near-real-time alerting | ⚠️ Telegram stream exists; no alert fan-out (email/webhook) on trigger events |
| Multimodal search across images/videos | ❌ roadmap only (`app_v2.py` Roadmap tab); `pipeline/geolocate.py` (Claude VLM landmark extraction) is the seed |
| Weighted report counts per flash-flood prediction | ❌ trigger events and reports are not joined; needs an `event_id ↔ report` linkage table |
| Custom structured-data extraction to client fields | ❌ not built (schema mapping layer) |
| Radio-stream transcription + event mapping | ❌ roadmap only |

## 4. Defects found & fixed on this branch

1. **Severity vocabulary mismatch** (`pipeline/flood_trigger.py`) — live
   triggering silently produced zero events. Fixed; both vocabularies accepted.
2. **Machine-specific defaults** — `C:\Users\sinan\…` paths baked into
   `api/main.py`, `api/skills.py`, `app.py`, `app_v2.py`. Now repo-relative
   (`data/Bangladesh_Floods.gpkg`, `scripts/`) with the same env overrides.
3. **Stale pipeline docs** — `pipeline/README.md` advertised the removed
   GDELT GEO API and misdescribed the extension seam. Corrected.
4. **Stray zero-byte files** in `scripts/` (`2025-06-08`, `Bluesky`, `GDELT`,
   `Mastodon`, `RSS`, `ReliefWeb`). Removed.
5. **No top-level documentation of the platform** — the root README only
   covered the DMRetriever model family. Rewritten (model docs preserved in
   `docs/DMRETRIEVER_MODELS.md`).

## 5. Known remaining risks

- `pipeline/geolocate.py` uses a JSON-schema `output_config` parameter that
  requires a recent `anthropic` SDK; pin/verify before the demo.
- `api/main.py` CORS is wide-open (`*`) — dev-only; tighten for deployment.
- `google_flood.py` `MIN_CUTOFF_TIME` is `2025-08-01`; confirm the API still
  serves the current season before the demo.
- Media/picture coverage (≥100 with pictures) depends on lanes that populate
  `media_url` (Telegram, YouTube, Facebook); GDELT/RSS lanes rarely carry
  images — monitor with `spec_compliance.py` early in the season.
- Peak-monsoon cloud can shrink usable VIIRS coverage; check
  `valid_fraction` before quoting outage numbers.

## 6. Suggested next steps (priority order)

1. Wire `viirs.py` into `pipeline/batch.py` as a `viirs` skill and surface it
   in the dashboards (closes the last physical-signal Package C gap).
2. Join trigger events to collected reports (`event_id` on every report row)
   to enable weighted report counts per flash-flood prediction — this is also
   the proposal's validation mechanism.
3. Add an alert fan-out (email/webhook/Telegram bot) on new trigger events for
   near-real-time alerting.
4. Cross-year comparison view over the 2023/2024/2025 historical events
   already loadable by `pipeline/batch.py`.
5. Schedule `flood_trigger` + collection on a cron cadence for June–October.
