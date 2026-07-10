# Spatiotemporal Search Pipeline

Disaster-domain news search over a space + time window, with optional
DMRetriever re-ranking. Ships with a Streamlit UI (`app.py`) and a
small Python API.

## What's in scope today

- **GDELT 2.0 DOC API** — article search with publication time,
  source country, source language, and GKG theme filters.
- **DMRetriever re-ranking** — cosine similarity between the user
  query and each retrieved title, computed from DMRetriever
  mean-pooled embeddings.

GDELT requires no API key. (The GDELT 2.0 GEO API helper was removed —
the endpoint now 404s; geocoded mentions come from GKG via BigQuery in
`pipeline/sources/gdelt_bq.py` instead.)

`run_search` covers the single-query GDELT DOC path. Multi-source
fan-out (YouTube, Twitter/X, Facebook groups, OSM, hydrology/weather,
GKG, CAMEO events) is orchestrated per flood event by
`pipeline/batch.py`; live Flood Hub triggering lives in
`pipeline/flood_trigger.py`.

## Install

```bash
pip install -r requirements-pipeline.txt
```

## Run the UI

```bash
streamlit run app.py
```

## Programmatic use

```python
from datetime import datetime, timedelta, timezone

from pipeline import SearchRequest, run_search
from pipeline.ranker import DMRetrieverRanker

end = datetime.now(timezone.utc)
start = end - timedelta(days=7)

req = SearchRequest(
    query="flood evacuation",
    start=start,
    end=end,
    sourcecountry="US",       # FIPS country code
    sourcelang="eng",
    theme="NATURAL_DISASTER", # GDELT GKG theme
    max_records=100,
)

ranker = DMRetrieverRanker("DMIR01/DMRetriever-33M")
results = run_search(req, ranker=ranker, top_k=25)

for r in results[:5]:
    print(f"{r.score:.3f}  {r.published_at}  {r.title}\n  {r.url}")
```

## Secrets

`pipeline.config.get_secret(name)` reads `st.secrets` first, then the
process environment (which `python-dotenv` populates from a top-level
`.env`). Copy `.streamlit/secrets.toml.example` to
`.streamlit/secrets.toml` and fill in keys for any future sources you
add.

## Adding another source

1. Create `pipeline/sources/<name>.py` with a function that returns
   `List[SourceResult]`.
2. Wire it into `pipeline.pipeline.run_search` and extend
   `SearchRequest` with the new filter fields.
3. Add UI controls in `app.py` and let the existing ranker / table /
   map handle the rest.
