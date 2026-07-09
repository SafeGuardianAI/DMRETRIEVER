#!/usr/bin/env python3
"""
dmretriever_adapter.py — bridge between the triage queue / reports DB and
``pipeline.ranker.DMRetrieverRanker``.

Ported from FLOOD_BENGLADESH/scripts/dmretriever_adapter.py; here the ranker
lives in the same repo, so "discovery" is just adding the repo root to
``sys.path`` when scripts/ modules run standalone.

The triage queue (``app_v3.py``) carries dicts shaped like:

    {"id", "date", "district", "source_platform", "source_url",
     "media_url", "text", "sar_check"}

The ranker consumes ``SourceResult`` dataclasses with ``.title / .snippet /
.url / .score``. This adapter:

  1. **Lazily** loads ``torch`` + ``transformers`` + ``DMRetrieverRanker`` —
     ``app_v3.py snapshot`` / ``config`` / ``fetchers`` must not drag in a
     500MB+ ML stack just because the module is imported.
  2. Converts triage queue dicts to / from ``SourceResult`` so callers don't
     need to know about DMRetriever's internals.
  3. Caches the loaded ranker in module-level state — repeated rerank calls
     in a long-running process reuse the already-loaded model.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Iterable

# Repo root (parent of scripts/) — where the `pipeline` package lives.
REPO_ROOT = Path(__file__).resolve().parent.parent

# Smallest model in the family — fits on a laptop CPU, ~33M params.
# Override with DMRETRIEVER_MODEL_ID to use the larger family members.
DEFAULT_MODEL_ID = os.getenv("DMRETRIEVER_MODEL_ID", "DMIR01/DMRetriever-33M")

# A defensible default query for the BD flood deliverable. Phrased to lean the
# ranker toward citizen-reported, geographically-specific, photo-attached
# incident reports — the kind the deliverable wants for verification.
DEFAULT_RERANK_QUERY = os.getenv(
    "DMRETRIEVER_DEFAULT_QUERY",
    "Bangladesh flood incident with named village, photo evidence, "
    "and rescue or damage report",
)


# Module-level cache: load once, reuse forever (in a long-running Streamlit
# process the model survives across button clicks).
_RANKER_CACHE: dict[str, Any] = {}


def _ensure_path() -> None:
    """Make the repo-root `pipeline` package importable from scripts/."""
    root = str(REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _get_ranker(model_id: str = DEFAULT_MODEL_ID) -> Any:
    """Lazy-load and cache the DMRetrieverRanker. Heavy: pulls torch + tx."""
    if model_id in _RANKER_CACHE:
        return _RANKER_CACHE[model_id]
    _ensure_path()
    # Local import — keeps torch out of the import graph when the adapter is
    # merely imported (e.g. for type hints in app_v3.py).
    from pipeline.ranker import DMRetrieverRanker
    ranker = DMRetrieverRanker(model_id=model_id)
    _RANKER_CACHE[model_id] = ranker
    return ranker


def _triage_item_to_source_result(item: dict[str, Any]) -> Any:
    """Convert a triage queue dict to a SourceResult.

    Title: best signal we have — district + source_platform.
    Snippet: the report text (transcript or post body).
    URL: source_url so the ranker keeps something stable to fall back on.
    """
    _ensure_path()
    from pipeline.sources.base import SourceResult
    title = " · ".join(
        s for s in (item.get("district"), item.get("source_platform"))
        if s
    ) or item.get("id", "")
    return SourceResult(
        source=str(item.get("source_platform", "")),
        title=title,
        url=str(item.get("source_url") or ""),
        snippet=str(item.get("text") or ""),
        raw={"triage_id": item.get("id")},
    )


def rerank_triage_queue(
    items: Iterable[dict[str, Any]],
    query: str = DEFAULT_RERANK_QUERY,
    top_k: int | None = None,
    model_id: str = DEFAULT_MODEL_ID,
) -> list[dict[str, Any]]:
    """Score and sort triage queue items by DMRetriever similarity to ``query``.

    Returns a list of the original dicts, augmented with a ``_dmir_score``
    key, sorted by descending score. Original dict identity is preserved
    (no copy) so callers can re-bind their lists in place if desired.
    """
    items = list(items)
    if not items:
        return items
    ranker = _get_ranker(model_id=model_id)
    source_results = [_triage_item_to_source_result(it) for it in items]
    ranker.rerank(query=query, results=source_results, top_k=None)
    # Project scores back onto the original dicts by triage_id
    by_id = {sr.raw.get("triage_id"): sr.score for sr in source_results}
    for it in items:
        it["_dmir_score"] = by_id.get(it.get("id"))
    items.sort(
        key=lambda d: d.get("_dmir_score") if d.get("_dmir_score") is not None
        else float("-inf"),
        reverse=True,
    )
    if top_k is not None:
        items = items[:top_k]
    return items


def rerank_db_pending(
    db_path: Path,
    query: str = DEFAULT_RERANK_QUERY,
    model_id: str = DEFAULT_MODEL_ID,
    limit: int | None = None,
) -> int:
    """Headless: score every pending report in reports.duckdb in place.

    Writes the score to a ``dmir_score`` column (added if absent). Returns
    the number of rows scored. Idempotent — re-running updates existing
    scores rather than appending.
    """
    import duckdb  # type: ignore[import-not-found]
    con = duckdb.connect(str(db_path), read_only=False)
    try:
        con.execute(
            "alter table reports add column if not exists dmir_score double"
        )
        rows = con.execute(
            "select report_id, district, source_platform, source_url, "
            "transcript_or_text from reports "
            "where verification_state = 'pending' "
            "order by date desc"
            + (f" limit {int(limit)}" if limit else "")
        ).fetchall()
        if not rows:
            return 0
        items = [
            {
                "id": r[0], "district": r[1], "source_platform": r[2],
                "source_url": r[3], "text": r[4],
            }
            for r in rows
        ]
        scored = rerank_triage_queue(items, query=query, model_id=model_id)
        for it in scored:
            con.execute(
                "update reports set dmir_score = ? where report_id = ?",
                [it.get("_dmir_score"), it.get("id")],
            )
        return len(scored)
    finally:
        con.close()


def eval_rerank_against_truth(
    db_path: Path,
    query: str = DEFAULT_RERANK_QUERY,
    model_id: str = DEFAULT_MODEL_ID,
    k_values: tuple[int, ...] = (5, 10, 20, 50),
) -> dict[str, Any]:
    """Score every verified + rejected report and compute precision@K."""
    import math
    import duckdb  # type: ignore[import-not-found]
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        rows = con.execute(
            "select report_id, district, source_platform, source_url, "
            "transcript_or_text, verification_state "
            "from reports "
            "where verification_state in ('verified', 'rejected')"
        ).fetchall()
    finally:
        con.close()
    if not rows:
        return {"n_total": 0, "n_positive": 0, "n_negative": 0,
                "precision_at_k": {}, "recall_at_k": {}, "ndcg_at_k": {},
                "query": query, "model_id": model_id}
    items = [
        {"id": r[0], "district": r[1], "source_platform": r[2],
         "source_url": r[3], "text": r[4], "_truth": r[5]}
        for r in rows
    ]
    scored = rerank_triage_queue(items, query=query, model_id=model_id)
    truth = [it["_truth"] == "verified" for it in scored]
    n_total = len(scored)
    n_positive = sum(truth)
    n_negative = n_total - n_positive

    def _ndcg_at(k: int) -> float:
        dcg = sum((1.0 if rel else 0.0) / math.log2(i + 2)
                  for i, rel in enumerate(truth[:k]))
        ideal_n = min(k, n_positive)
        idcg = sum(1.0 / math.log2(i + 2) for i in range(ideal_n))
        return (dcg / idcg) if idcg else 0.0

    precision, recall, ndcg = {}, {}, {}
    for k in k_values:
        cap = min(k, n_total)
        hits = sum(truth[:cap])
        precision[k] = hits / cap if cap else 0.0
        recall[k] = hits / n_positive if n_positive else 0.0
        ndcg[k] = _ndcg_at(k)
    return {"n_total": n_total, "n_positive": n_positive,
            "n_negative": n_negative, "precision_at_k": precision,
            "recall_at_k": recall, "ndcg_at_k": ndcg,
            "query": query, "model_id": model_id}


def is_available() -> tuple[bool, str]:
    """Cheap availability check. Returns (ok, message)."""
    try:
        import torch  # noqa: F401
    except ImportError:
        return False, "torch not installed: `pip install torch transformers`"
    try:
        import transformers  # noqa: F401
    except ImportError:
        return False, "transformers not installed: `pip install transformers`"
    return True, "ready"
