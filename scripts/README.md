# Flood + open-source signal pipeline

Two-stage workflow that turns a Sentinel-1 SAR change-detection flood map
into a contextualised "what people were saying" report scoped to the same
event window.

## What's in this folder

| File | Purpose |
|---|---|
| `bangladesh_flood_signal_pipeline.py` | The full Python pipeline (Stage 1 + Stage 2). |
| `sar_flood_mapping.js` | Cleaned-up Earth Engine Code Editor version of the UN-SPIDER 2019 SAR change-detection workflow — useful for picking your AOI and dates interactively before configuring the Python pipeline. |
| `sar_flood_mapping_geemap.py` | Same workflow as the JS version, ported to **geemap** for use in Jupyter / Colab. Interactive map with layers, legends, exposed-population colourbar, and a pinned HTML result panel. Run as `%run sar_flood_mapping_geemap.py` and display the `Map` variable in a notebook cell. |
| `requirements.txt` | Python dependencies. |

## Stage 1 — SAR flood mapping (port of UN-SPIDER)

A Python translation of the JavaScript version. Same logic:

1. Filter `COPERNICUS/S1_GRD` Sentinel-1 GRD imagery by polarization, pass direction, AOI.
2. Mosaic the **before** and **after** windows; apply 50 m focal-mean speckle smoothing.
3. Change detection: `after / before > threshold` (default 1.25).
4. Refine: mask permanent / seasonal water using JRC GSW seasonality (>= 10 mo/yr); drop connected components < 8 px; mask slopes >= 5° using HydroSHEDS DEM.
5. Damage stats: flood area (ha), exposed population (JRC GHSL 2015), affected cropland and urban (MODIS LC MCD12Q1).
6. Vectorise the flood extent; emit a GeoJSON.

## Stage 2 — Open-source social + news fan-out

After Stage 1 completes, the pipeline takes the after-flood window, pads
it by `social_window_days` (default ±3 days) and queries five open-source
sources scoped to Bangladesh:

| Source | What | Auth |
|---|---|---|
| **ReliefWeb** | UN OCHA humanitarian reports filtered to BGD and the date window. | None |
| **GDELT 2.0 DOC** | Open archive of global news, filtered to `sourcecountry:BG`. | None |
| **Mastodon** | Public-search statuses on `mastodon.social` and `mas.to`. | None |
| **Bluesky** | Public AT Protocol search via `public.api.bsky.app`. | None |
| **RSS** | Daily Star, Business Standard, Prothom Alo, ReliefWeb country feed; filtered by date and term. | None |

Results are deduplicated on URL.

## Outputs

In `./outputs/` (relative to wherever you run the script):

- `flood_extent.geojson` — vector flood polygons.
- `flood_stats.json` — area, exposure, affected cropland/urban, AOI bbox + GeoJSON.
- `social_signals.json` — raw aggregated signals.
- `social_signals.md` — human-readable digest grouped by source.

## Setup

```bash
pip install -r requirements.txt
earthengine authenticate                  # one-time GEE auth
```

If `earthengine authenticate` is unavailable in your environment, you can
swap `ee.Initialize()` for a service-account flow:

```python
from ee import ServiceAccountCredentials
SA = "your-sa@project.iam.gserviceaccount.com"
KEY = "/path/to/key.json"
ee.Initialize(ServiceAccountCredentials(SA, KEY))
```

## Run

Edit the `CONFIG` dict at the top of `bangladesh_flood_signal_pipeline.py`:

- `geometry` — list of `[lon, lat]` vertices closing back to the start vertex.
- `before_start` / `before_end` — pre-event reference window.
- `after_start` / `after_end` — flood window.
- `polarization`, `pass_direction`, `difference_threshold` — SAR knobs.
- `social_window_days` — `±N` days padding around the after window for social/news.
- `districts` — Bangladesh place names that bias the RSS filter.

Then:

```bash
python bangladesh_flood_signal_pipeline.py
```

## Picking dates

Sentinel-1 has a ~6-day repeat. Make each window at least 7–10 days wide so
you actually capture acquisitions. If `S1 tiles: before=0 after=0` flip
`pass_direction` between `DESCENDING` and `ASCENDING`, or change
`polarization` from `VH` to `VV`. Some Bangladesh AOIs are better covered
by one combination than the other.

## Caveats

- This product has no validation. Not for operational response.
- Mastodon search is **per-instance** — to broaden coverage, add more
  instances in the `aggregate()` function.
- GDELT geocodes by *source* country, not story-subject country. A
  Bangladeshi outlet covering a Pakistani flood will still appear under
  `sourcecountry:BG`. Use the publisher and snippet to filter.
- Bluesky returns mixed-quality short posts; expect noise. The pipeline
  preserves it; downstream consumers should rank.
- The pipeline assumes English-language search; Bengali coverage is partial.
  Add Bengali term variants (e.g. বন্যা, বাংলাদেশ) to `social_query_terms`
  for better Mastodon / Bluesky hits.

## Where to put the outputs in the wiki

The pipeline writes to a generic `./outputs/` folder. If you want the
results to land alongside the wiki, run from `C:\Users\sinan\FLOOD_BENGLADESH`
and rename the output folder to e.g. `raw/2025-monsoon-pipeline-run/`. Then
file the digest as a new `wiki/sources/<run-slug>.md` page following the
[CLAUDE.md](../CLAUDE.md) source-page skeleton.
