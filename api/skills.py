"""Per-event skill runs, triggered from the dashboard.

POST /api/skill/run {event_id, skill} spawns the SAME code path as the CLI —
`python -m pipeline.batch --event-id <id> --skills <skill>` — in a background
thread, so the dashboard button and a terminal run are indistinguishable in
their effects (tables + floods_run_meta in the GeoPackage).

    POST /api/skill/run        {event_id, skill} -> {job}
    GET  /api/skill/jobs?event_id=               -> {jobs: [...]}

Design notes:
  * One job per (skill, event_id) at a time; re-POST while running is a 409.
  * Existing rows for that (event, table) are deleted first so a re-run
    replaces rather than appends duplicates (batch.py appends by design).
  * Job outcome is read back from floods_run_meta — the same audit row a CLI
    run writes — so ok/rows/error always match what Run History shows.
  * The `doc` skill runs with --rerank, keeping the "DMRetriever-ranked"
    subtitle truthful (scores come from DMRetriever-33M, cached locally).
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GPKG = os.getenv(
    "DASHBOARD_GPKG", r"C:\Users\sinan\Documents\Bangladesh_Floods.gpkg"
)
EVENTS_LAYER = os.getenv("DASHBOARD_EVENTS_LAYER", "bangladesh_groundsource")

router = APIRouter(prefix="/api/skill", tags=["skills"])

# skill -> (output table, extra batch.py args)
RUNNABLE: dict[str, tuple[str, list[str]]] = {
    "doc": ("floods_gdelt_doc", ["--rerank"]),
    "youtube": ("floods_youtube", []),
    "osm": ("floods_osm", []),
    "omflood": ("floods_hydrology", []),
    "omhist": ("floods_weather", []),
}

SKILL_TIMEOUT_S = 900

_jobs: dict[str, dict[str, Any]] = {}  # "skill:event_id" -> job dict
_jobs_lock = threading.Lock()


def _key(skill: str, event_id: str) -> str:
    return f"{skill}:{event_id}"


def _delete_event_rows(table: str, event_id: str) -> int:
    """Make a re-run replace instead of append (batch.py always appends)."""
    try:
        with sqlite3.connect(DEFAULT_GPKG) as con:
            row = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if row is None:
                return 0
            cur = con.execute(
                f'DELETE FROM "{table}" WHERE event_id = ?', (event_id,))
            con.commit()
            return cur.rowcount
    except sqlite3.Error:
        return 0


def _run_meta_outcome(event_id: str, skill: str) -> Optional[dict[str, Any]]:
    """Latest floods_run_meta row for (event, skill) — the CLI-identical audit."""
    try:
        with sqlite3.connect(DEFAULT_GPKG) as con:
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT ok, rows, error, ran_at FROM floods_run_meta "
                "WHERE event_id = ? AND skill = ? ORDER BY ran_at DESC LIMIT 1",
                (event_id, skill),
            ).fetchone()
            return dict(row) if row else None
    except sqlite3.Error:
        return None


def _invalidate_event_caches() -> None:
    """New rows change which events are 'data-bearing' — drop the lru caches."""
    try:
        from api import main as _main

        _main._event_data_counts.cache_clear()
        _main._load_events.cache_clear()
    except Exception:
        pass


def _worker(job: dict[str, Any]) -> None:
    skill, event_id = job["skill"], job["event_id"]
    table, extra = RUNNABLE[skill]
    job["deleted_rows"] = _delete_event_rows(table, event_id)
    cmd = [
        sys.executable, "-m", "pipeline.batch",
        "--gpkg", DEFAULT_GPKG,
        "--layer", EVENTS_LAYER,
        "--event-id", event_id,
        "--skills", skill,
        *extra,
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=SKILL_TIMEOUT_S,
        )
        job["stderr_tail"] = (proc.stderr or "")[-1500:]
        meta = _run_meta_outcome(event_id, skill)
        if proc.returncode != 0:
            job["state"] = "error"
            job["error"] = f"batch exit {proc.returncode}: {job['stderr_tail'][-300:]}"
        elif meta and not meta["ok"]:
            # batch.py exits 0 but records per-skill failures in run meta.
            job["state"] = "error"
            job["error"] = meta["error"] or "skill failed (see Run History)"
        else:
            job["state"] = "done"
            job["rows"] = meta["rows"] if meta else None
    except subprocess.TimeoutExpired:
        job["state"] = "error"
        job["error"] = f"timed out after {SKILL_TIMEOUT_S}s"
    except Exception as exc:  # pragma: no cover - defensive
        job["state"] = "error"
        job["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        job["finished_at"] = datetime.now(timezone.utc).isoformat()
        _invalidate_event_caches()


class RunBody(BaseModel):
    event_id: str
    skill: str


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {k: job.get(k) for k in (
        "skill", "event_id", "state", "started_at", "finished_at",
        "rows", "deleted_rows", "error",
    )}


@router.post("/run")
def run_skill(body: RunBody):
    if body.skill not in RUNNABLE:
        raise HTTPException(422, f"skill must be one of {sorted(RUNNABLE)}")
    if not Path(DEFAULT_GPKG).exists():
        raise HTTPException(503, f"GeoPackage not found: {DEFAULT_GPKG}")
    key = _key(body.skill, body.event_id)
    with _jobs_lock:
        existing = _jobs.get(key)
        if existing and existing["state"] == "running":
            raise HTTPException(409, f"{body.skill} already running for event "
                                     f"{body.event_id}")
        job: dict[str, Any] = {
            "skill": body.skill,
            "event_id": body.event_id,
            "state": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "rows": None,
            "error": None,
        }
        _jobs[key] = job
    threading.Thread(target=_worker, args=(job,), daemon=True,
                     name=f"skill-{key}").start()
    return {"job": _public(job)}


@router.get("/jobs")
def jobs(event_id: Optional[str] = None):
    with _jobs_lock:
        out = [
            _public(j) for j in _jobs.values()
            if event_id is None or j["event_id"] == event_id
        ]
    out.sort(key=lambda j: j["started_at"], reverse=True)
    return {"jobs": out}
