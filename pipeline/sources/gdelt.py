"""GDELT 2.0 DOC API client.

DOC API:  free-text article search with time-window and per-article metadata
          (publication date, source country, language, domain).

Free, no API key required.
Docs: https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/

The former GEO 2.0 helper was removed: the public `/api/v2/geo/geo` endpoint
returns 404 for every query as of 2026-05. Geocoded mentions are now sourced
from `skills/gdelt-gkg-fetch` (V2Locations) via `pipeline/batch.py`.
"""

import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import List, Optional

import requests

from ._http import shared_session
from .base import SourceResult

DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"

_USER_AGENT = "DMRetriever-spatiotemporal/0.1 (+https://github.com/safeguardianai/dmretriever)"
# GDELT free tier enforces ~1 req per 5s; a 429 means "back off and try later"
_RATE_LIMIT_BACKOFFS = (10, 30, 60)

# In-process memo of DOC searches. Thousands of upazila-level events share the
# same district name + overlapping windows, producing identical queries; each
# cache hit saves an API call AND a throttle slot in the batch loop.
_DOC_CACHE: dict[tuple, List[SourceResult]] = {}
_DOC_CACHE_LOCK = threading.Lock()
_DOC_CACHE_MAX = 4096


def _cache_get(key: tuple) -> Optional[List[SourceResult]]:
    with _DOC_CACHE_LOCK:
        hit = _DOC_CACHE.get(key)
        if hit is None:
            return None
        # Fresh copies: the reranker mutates .score and reorders lists.
        return [replace(r) for r in hit]


def _cache_put(key: tuple, results: List[SourceResult]) -> None:
    with _DOC_CACHE_LOCK:
        if len(_DOC_CACHE) >= _DOC_CACHE_MAX:
            _DOC_CACHE.pop(next(iter(_DOC_CACHE)))
        _DOC_CACHE[key] = [replace(r) for r in results]


def _fmt_dt(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")


def _parse_seendate(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _build_query(
    query: str,
    sourcecountry: Optional[str],
    sourcelang: Optional[str],
    theme: Optional[str],
) -> str:
    parts: List[str] = []
    q = (query or "").strip()
    if q:
        parts.append(q)
    if sourcecountry:
        parts.append(f"sourcecountry:{sourcecountry.strip()}")
    if sourcelang:
        parts.append(f"sourcelang:{sourcelang.strip()}")
    if theme:
        parts.append(f"theme:{theme.strip()}")
    return " ".join(parts).strip()


def search_doc(
    query: str,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    sourcecountry: Optional[str] = None,
    sourcelang: Optional[str] = None,
    theme: Optional[str] = None,
    max_records: int = 75,
    sort: str = "datedesc",
    timeout: int = 30,
    use_cache: bool = True,
) -> List[SourceResult]:
    """Query the GDELT DOC 2.0 API and return normalized SourceResults.

    Identical (query, window, filters) calls within the same process are
    served from an in-memory cache unless ``use_cache=False``.
    """
    q = _build_query(query, sourcecountry, sourcelang, theme)
    if not q:
        raise ValueError("GDELT requires at least one query term or filter.")

    params = {
        "query": q,
        "mode": "artlist",
        "format": "json",
        "maxrecords": str(max(1, min(250, int(max_records)))),
        "sort": sort,
    }
    if start:
        params["startdatetime"] = _fmt_dt(start)
    if end:
        params["enddatetime"] = _fmt_dt(end)

    cache_key = (
        q, params.get("startdatetime"), params.get("enddatetime"),
        params["maxrecords"], sort,
    )
    if use_cache:
        hit = _cache_get(cache_key)
        if hit is not None:
            return hit

    last_resp: Optional[requests.Response] = None
    for attempt, backoff in enumerate((*_RATE_LIMIT_BACKOFFS, None), start=1):
        last_resp = shared_session().get(
            DOC_API,
            params=params,
            headers={"User-Agent": _USER_AGENT},
            timeout=timeout,
        )
        if last_resp.status_code != 429:
            break
        if backoff is None:
            break  # exhausted retries
        time.sleep(backoff)
    resp = last_resp
    resp.raise_for_status()

    try:
        data = resp.json() if resp.text.strip() else {}
    except ValueError as e:
        raise RuntimeError(f"GDELT returned non-JSON response: {resp.text[:200]!r}") from e

    out: List[SourceResult] = []
    for art in data.get("articles", []):
        out.append(
            SourceResult(
                source="gdelt",
                title=art.get("title", "") or "",
                url=art.get("url", "") or "",
                snippet=art.get("title", "") or "",
                published_at=_parse_seendate(art.get("seendate")),
                country=art.get("sourcecountry"),
                language=art.get("language"),
                domain=art.get("domain"),
                raw=art,
            )
        )
    return out


