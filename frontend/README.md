# Flood Dashboard — React front-end

A separate, standalone front-end for the flood pipeline: a **single scrollable
page** in the dark **UAP Intel** design system (recreated from a Claude Design
handoff), wired to the **same backend** as the Streamlit app via a thin FastAPI
layer. It mirrors the Streamlit app's tabs — flattened onto one page rather than
behind tab navigation.

```
frontend/ (React + Vite + TS)  ──HTTP /api──▶  api/ (FastAPI)
                                                 │  imports pipeline.* + reads the .gpkg
                                                 ▼
                              Flood Hub gauges · floods_hydrology · floods_weather
                              · floods_gdelt_doc · event polygons · SAR flood-stats
```

## Run it (two processes)

**1 — the API** (from the repo root). `uvicorn` lives in the project venv, not on
PATH, so use one of:

```powershell
uv run uvicorn api.main:app --reload --port 8000
# or, the explicit venv form:
.venv\Scripts\python.exe -m uvicorn api.main:app --reload --port 8000
```

It reads the GeoPackage at `DASHBOARD_GPKG` (defaults to
`C:\Users\sinan\Documents\Bangladesh_Floods.gpkg`) and the Flood Hub key from
`GOOGLE_FLOOD_API_KEY` (env) or `.streamlit/secrets.toml`. Check it:
`curl http://127.0.0.1:8000/api/health`.

**2 — the front-end:**

```bash
cd frontend
npm install      # first time only
npm run dev      # → http://localhost:5173  (proxies /api → :8000)
```

Open http://localhost:5173. Pick a flood event from the top-bar selector — the
tag in each option shows which data it has (`[HYD/RAIN/NEWS/SAR]`).

## Page layout (top → bottom) — all real data

| Section | Source / endpoint |
|---|---|
| Summary metric cards | event id / admin / window / area / flooding-gauge count / risk |
| Map (gauge markers + tooltips) | Flood Hub gauges projected into the event bbox, severity-colored — `/api/gauges` |
| Risk gauge · Affected Area · Gauge-Status donut | worst Flood Hub severity · event `area_km2` + SAR stats · live severity mix — `/api/overview` |
| River Levels chart | `floods_hydrology` discharge (Open-Meteo GloFAS) — `/api/hydrology` |
| Rainfall & ET chart | `floods_weather` precip + ET (Open-Meteo ERA5) — `/api/weather` |
| GDELT Articles table | `floods_gdelt_doc`, DMRetriever-ranked — `/api/table?name=gdelt` |
| Recent Alerts | top articles + flooding gauges — `/api/alerts` |
| YouTube table | `floods_youtube` — `/api/table?name=youtube` |
| OSM Landmarks table | `floods_osm` — `/api/table?name=osm` |
| Run History table | `floods_run_meta` — `/api/table?name=runs` |

The map's river/terrain/inundation base is the design's stylized vector delta
(decorative); the real data layer on top is the severity-colored gauge markers.
No fabricated content — the design's CCTV feeds and evacuation numbers were
dropped; the evacuation donut became a real gauge-status donut.

## Notes

- Bangladesh has **0 flooding gauges** most of the time, so the default view
  reads "Normal · Monitoring". Event **84738** (Feni) has rich GDELT alerts;
  event **2** has a 15-point river series — use the event picker to see panels
  populate.
- The **Tweaks** island (bottom-right) adjusts density + accent; risk/status are
  data-driven, so there's no manual severity override.
- `npm run build` type-checks (`tsc --noEmit`) and bundles to `dist/`.
