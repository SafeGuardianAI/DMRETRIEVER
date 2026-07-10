# Bangladesh Flood Monitoring Platform

Prediction-first flood monitoring for the Bangladesh monsoon season, built on
the **DMRetriever** disaster-domain retrieval models. Instead of scraping the
whole country continuously, the platform uses flood forecasting to anticipate
impact zones, points targeted collection only at those windows, cross-checks
every report against satellite-derived flood extent, and delivers a structured,
verified incident database.

```
PREDICT            MONITOR                 VERIFY                DELIVER
Google Flood Hub → GDELT · ReliefWeb ·   → Sentinel-1 SAR      → incident DB (CSV/GeoJSON)
gauges + flash     RSS · Telegram ·        extent containment,   flood-extent maps,
floods trigger     YouTube · Facebook ·    Sentinel-2 optical    exposed-population
geofenced search   Mastodon · Bluesky,     before/after,         estimates, operator
windows            Bangla + English,       operator triage       dashboard, KPI &
                   DMRetriever ranking                           package compliance
```

This repo also contains the **DMRetriever model family** (33M–7.6B dense
retrievers for disaster management, ACL 2026) that powers the relevance
ranking — see **[docs/DMRETRIEVER_MODELS.md](docs/DMRETRIEVER_MODELS.md)**
for the leaderboard, training framework, datasets, and checkpoints.

---

## Repository layout

| Path | What it is |
| --- | --- |
| `pipeline/` | Core library: flood-event fan-out (`batch.py`), live Flood Hub triggering (`flood_trigger.py`), bilingual keywords, DMRetriever reranker, VLM image geolocation, and source clients (`pipeline/sources/`: Google Flood Hub, GDELT DOC/GKG/events, YouTube, Twitter/X, Facebook groups, OSM, Sentinel-2, VIIRS nighttime lights, Street View) |
| `scripts/` | Operational tooling: the Stage-1 SAR + Stage-2 social/news pipeline (`bangladesh_flood_signal_pipeline.py`), always-on Telegram stream, operator console + full CLI (`app_v3.py`), package compliance checker (`spec_compliance.py`), Telegram channel discovery, watchlist, SAR mapping variants, and DMRetriever training scripts (`pretrain/`, `finetune/`, `eval/`) |
| `api/` | FastAPI backend: dashboard API (`main.py`), skill-run jobs (`skills.py`), v3 incident-monitor API with SAR containment and gazetteer geolocation (`v3.py`) |
| `frontend/` | React 18 + Vite dashboards: per-event console (`App.tsx`) and the v3 operator **triage console** (`src/v3/`) with verification queue, SVG map, SAR overlay |
| `app.py`, `app_v2.py` | Streamlit apps: v1 event browser and the lean "Disaster Alert BD" rebuild (live Flood Hub, SAR overlay, imagery, social signals) |
| `DMRetriever/` | Model training library (bi-encoder, bidirectional Qwen3, LoRA, DeepSpeed) |
| `docs/` | Data formats, dashboard design spec, disaster-response framework, source curation, **[Monsoon 2026 gap analysis](docs/MONSOON_2026_GAP_ANALYSIS.md)** |
| `data/` | GeoPackage of flood events, admin boundaries (`bd-districts/upazilas/divisions.geojson`), SAR outputs |

## Quick start

Python 3.12 + [uv](https://docs.astral.sh/uv/). Node 20+ for the React frontend.

```bash
uv sync                                   # installs from pyproject.toml / uv.lock

# 1. PREDICT — what would we search right now? (needs GOOGLE_FLOOD_API_KEY)
uv run python -m pipeline.flood_trigger --dry-run

# 2. MONITOR — full Stage-1 (SAR) + Stage-2 (social/news) run
uv run python scripts/app_v3.py run

# ...or fan out over historical events in the GeoPackage
uv run python -m pipeline.batch --gpkg data/Bangladesh_Floods.gpkg \
    --skills doc,youtube,omflood,omhist --bilingual --rerank

# 3. VERIFY — operator triage console (Streamlit)
uv run python scripts/app_v3.py dashboard

# 4. DELIVER — exports and compliance vs the delivery packages
uv run python scripts/app_v3.py export reports --format geojson -o reports.geojson
uv run python scripts/spec_compliance.py --package B
```

Web dashboard (FastAPI + React):

```bash
uv run uvicorn api.main:app --reload      # backend on :8000
cd frontend && npm install && npm run dev # UI on :5173
```

Streamlit event browsers: `uv run streamlit run app_v2.py` (lean) or `app.py` (full).

## Configuration & credentials

No credentials are committed. Copy `.streamlit/secrets.toml.example` to
`.streamlit/secrets.toml` or export environment variables. Everything degrades
gracefully — lanes without keys are skipped and reported by
`python scripts/app_v3.py fetchers`.

| Variable | Enables |
| --- | --- |
| `GOOGLE_FLOOD_API_KEY` | Flood Hub prediction + live gauges (Predict) |
| `YOUTUBE_API_KEY` | YouTube search lane |
| `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` | Telegram backfill + live stream (one-time `app_v3.py telegram-login`) |
| `META_SYSTEM_USER_TOKEN` | Facebook Pages lane (Package B) |
| `BLUESKY_HANDLE` / `BLUESKY_APP_PASSWORD` | authenticated Bluesky reads |
| `GCP_PROJECT_ID` | GDELT GKG/events via BigQuery |
| `EE_PROJECT` / `EARTHENGINE_PROJECT` | Earth Engine: Sentinel-1 SAR, Sentinel-2, VIIRS (`earthengine authenticate` once) |
| `APIFY_TOKEN` | paid Twitter/X + Facebook-groups scrapers (optional) |
| `ANTHROPIC_API_KEY` | Claude VLM photo geolocation (`pipeline/geolocate.py`) |
| `DASHBOARD_GPKG` | GeoPackage path (default `data/Bangladesh_Floods.gpkg`) |
| `REPORTS_DB` | reports DuckDB (default `scripts/outputs/reports.duckdb`) |

## Delivery packages (Monsoon 2026)

The client spec is encoded in `scripts/spec_compliance.py` and tracked live by
the dashboards' KPI strip:

- **A — Pilot**: 250 reports (news/Telegram/YouTube), 30 SAR+optical verified
  cases, triage interface, exposed-population estimates, database + maps.
- **B — Standard** (client spec): 500 reports, ≥100 with pictures, 100
  verified, curated Facebook pages/groups, dashboard access.
- **C — Full season**: B plus VIIRS nighttime-lights outage detection
  (`pipeline/sources/viirs.py`), near-real-time alerting, multimodal search,
  weighted report counts per flash-flood prediction, custom extraction, radio
  transcription. Status of each item: see the
  [gap analysis](docs/MONSOON_2026_GAP_ANALYSIS.md).

Reports are checked for **natural distribution** (no single source dominating,
minimum district coverage) rather than per-source quotas.

## The DMRetriever models

Relevance ranking uses the DMRetriever family — the first dense retrievers
specialized for disaster management (33M–7.6B, SOTA across six search intents;
ACL 2026 Main). The default reranker is
[`DMIR01/DMRetriever-33M`](https://huggingface.co/DMIR01/DMRetriever-33M);
swap scales via `--rerank-model`. Full model card, leaderboard, three-stage
training framework, and datasets: **[docs/DMRETRIEVER_MODELS.md](docs/DMRETRIEVER_MODELS.md)**.

```bibtex
@article{yin2025dmretriever,
    title={DMRETRIEVER: A Family of Models for Improved Text Retrieval in Disaster Management},
    author={Yin, Kai and Dong, Xiangjue and Liu, Chengkai and Lin Allen and Shi, Lingfeng and Mostafavi, Ali and Caverlee, James},
    journal={arXiv preprint arXiv:2510.15087},
    year={2025}
}
```

## License

See [LICENSE](LICENSE).
