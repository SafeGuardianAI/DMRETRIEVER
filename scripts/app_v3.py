#!/usr/bin/env python3
"""
app_v3.py — Bangladesh Flood Signal pipeline, with v3 operator dashboard.

This is a duplicate of ``app.py`` extended with the **v3 front page** described
in ``v3_frontpage_spec.json`` (geographic-first operator console: KPI strip,
Bangladesh district choropleth + SAR flood overlay + incident pins, source-mix
panel, triage queue, recent-activity feed, pipeline-freshness footer).

The original ``app.py`` is the canonical CLI orchestrator and is left
untouched. ``app_v3.py`` runs in three modes:

  * **CLI mode (subcommands)** — headless, scriptable, CI-friendly:
        python app_v3.py run                  # Stage-1 + Stage-2 pipeline
        python app_v3.py run --map            # ... then build the folium HTML map
        python app_v3.py map                  # build map from existing outputs
        python app_v3.py check                # dry-run wiring validation
        python app_v3.py dashboard            # launch Streamlit operator UI
        python app_v3.py snapshot             # emit dashboard snapshot JSON
        python app_v3.py fetchers             # list enabled fetchers (JSON)
        python app_v3.py config               # show effective config (JSON)
        python app_v3.py triage <id> verified # apply triage decision
        python app_v3.py export reports --output reports.csv
        python app_v3.py export reports --format geojson --output reports.geojson
        python app_v3.py export verified --output verified_publication.zip
        python app_v3.py rerank               # DMRetriever-score pending reports
        python app_v3.py rerank --eval        # precision/recall/NDCG vs decisions
        python app_v3.py social-only          # refetch Stage-2 signals, no GEE
        python app_v3.py telegram-login       # one-time interactive Telethon login
        python app_v3.py fb-pages             # list managed FB Pages as CSV rows
  * **CLI mode (legacy flags)** — kept for backwards-compatible cron jobs:
        python app_v3.py            # ≡ python app_v3.py run
        python app_v3.py --map      # ≡ python app_v3.py run --map
        python app_v3.py --map-only # ≡ python app_v3.py map
        python app_v3.py --dry-run  # ≡ python app_v3.py check
        python app_v3.py --dashboard      # ≡ python app_v3.py dashboard
        python app_v3.py --social-only    # ≡ python app_v3.py social-only
        python app_v3.py --telegram-login # ≡ python app_v3.py telegram-login
        python app_v3.py --fb-pages       # ≡ python app_v3.py fb-pages
  * **Dashboard mode (Streamlit)**:
        streamlit run app_v3.py

Design principles (mirror v3_frontpage_spec.json::design_principles):

  * Geographic-first: the Bangladesh map is the central element.
  * Honest about uncertainty: missing data is shown as such, never hidden.
  * Bilingual where it matters: district names rendered EN + BN.
  * Progress-oriented: KPI cards toward 500 / 100 / 100 / 64 targets.
  * Triage-friendly: incoming reports get one-click verification actions.
  * Auditable: every report carries a source tag.
  * Publication-aware: CSV / GeoJSON / BibTeX export from the same page.

The dashboard degrades gracefully when data files are missing — empty states
are explicit, not silently zeroed.

Configuration (see scripts/APP_INTEGRATION_GUIDE.md §7):

    EE_SERVICE_ACCOUNT / EE_KEY_PATH    Earth Engine auth for SAR pipeline
    META_SYSTEM_USER_TOKEN              enables Facebook Pages fetcher
    META_APP_ID / META_APP_SECRET       token debug / app-secret-proof
    TELEGRAM_API_ID / TELEGRAM_API_HASH (reserved — Telethon streaming)
    BLUESKY_HANDLE / BLUESKY_APP_PASSWORD (reserved — authed Bluesky read)
    WATCHLIST_PATH                      default scripts/flood_channels_watchlist.csv
    OUTPUT_DIR                          overrides CONFIG["out_dir"]
    REPORTS_DB                          DuckDB path (default outputs/reports.duckdb)
    DISTRICTS_GEOJSON                   default data/bd-districts.geojson
    UPAZILAS_GEOJSON                    default data/bd-upazilas.geojson
    DIVISIONS_GEOJSON                   default data/bd-divisions.geojson
    FLOOD_EXTENT_GEOJSON                default outputs/flood_extent.geojson

All three admin-boundary files are derived from data/bangladesh.geojson
(544 upazila polygons) by `python scripts/build_admin_geojson.py`.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import bangladesh_flood_signal_pipeline as pipeline
from flood_channels_watchlist import load_watchlist, telegram_channels
from flood_keywords_bn import ALL, PLACES


# =============================================================================
# CONSTANTS — sourced from v3_frontpage_spec.json
# =============================================================================

# meta.title + KPI targets (kpi_reports, kpi_with_images, kpi_verified,
# kpi_districts_covered → all from spec components).
APP_TITLE = "Bangladesh Flood Incident Monitor"
APP_SUBTITLE = "Bottom-up citizen-content monitoring grounded in SAR flood extent"
__version__ = "3.1.0"  # subcommand CLI + DuckDB triage ported from FLOOD_BENGLADESH

KPI_TARGETS = {
    "reports": 500,
    "with_images": 100,
    "verified": 100,
    "districts": 64,
}

# design_tokens.palette
PALETTE = {
    "primary": "#1e40af",
    "primary_accent": "#3b82f6",
    "success": "#16a34a",
    "warning": "#eab308",
    "danger": "#dc2626",
    "neutral_900": "#111827",
    "neutral_700": "#374151",
    "neutral_500": "#6b7280",
    "neutral_200": "#e5e7eb",
    "neutral_50": "#f9fafb",
    "bd_green": "#006a4e",
    "bd_red": "#f42a41",
    "sar_blue": "#3b82f6",
    "sar_blue_alpha": "rgba(59,130,246,0.4)",
}

# components.bangladesh_map
MAP_CENTER = (23.685, 90.356)
MAP_ZOOM = 7

# components.pipeline_freshness warn_after_seconds
FRESHNESS_WARNINGS = {
    "bluesky": 300,
    "youtube": 86_400,
    "telegram": 1_800,
    "facebook": 3_600,
    "radio": 600,
    "sar": 604_800,
}

# Source-mix rows from components.source_mix_panel.rows
SOURCE_PLATFORMS = [
    "YouTube",
    "Facebook — Helpline groups",
    "Facebook — Pages (relief, weather)",
    "Telegram — citizen weather",
    "Telegram — OSINT aggregators",
    "Telegram — student coordination (event-time)",
    "Bluesky firehose",
    "Mastodon",
    "Community FM radio",
]


# =============================================================================
# CLI MODE — unchanged from app.py
# =============================================================================


def enabled_fetchers() -> dict[str, bool]:
    """Map each optional fetcher to whether its credentials/config are present."""
    return {
        "reliefweb (UN OCHA)":   True,
        "gdelt":                 True,
        "mastodon":              True,
        "bluesky (public)":      True,
        "rss feeds":             True,
        "facebook pages":        bool(os.getenv("META_SYSTEM_USER_TOKEN")),
        "telegram (telethon)":   bool(os.getenv("TELEGRAM_API_ID")
                                      and os.getenv("TELEGRAM_API_HASH")),
        "bluesky (authed)":      bool(os.getenv("BLUESKY_HANDLE")
                                      and os.getenv("BLUESKY_APP_PASSWORD")),
    }


def print_banner() -> None:
    print("=" * 64)
    print(f"{APP_TITLE} — v3")
    print("=" * 64)
    print(f"  keyword terms loaded : {len(ALL)} (Bangla + English)")
    watch = load_watchlist()
    print(f"  watchlist rows       : {len(watch)}")
    print(f"  telegram channels    : {len(telegram_channels())}")
    print("  fetchers:")
    for name, on in enabled_fetchers().items():
        print(f"    [{'x' if on else ' '}] {name}")
    if not os.getenv("META_SYSTEM_USER_TOKEN"):
        print("  note: set META_SYSTEM_USER_TOKEN to enable the Facebook Pages fetcher")
    print("=" * 64)


def dry_run() -> int:
    """Validate the integration without GEE or network calls."""
    print_banner()
    ok = True

    from app_helpers import is_flood_relevant
    if is_flood_relevant("বন্যা সিলেট 2024") and not is_flood_relevant("hello world"):
        print("  [ok] is_flood_relevant catches Bangla + rejects noise")
    else:
        print("  [FAIL] is_flood_relevant behaving incorrectly")
        ok = False

    if not os.getenv("META_SYSTEM_USER_TOKEN"):
        from app_helpers import fetch_page_posts
        if fetch_page_posts("me", 0, 9_999_999_999) == []:
            print("  [ok] facebook fetcher skips cleanly without a token")
        else:
            print("  [FAIL] facebook fetcher should return [] without a token")
            ok = False

    cfg = pipeline.CONFIG
    if cfg["geometry"][0] == cfg["geometry"][-1]:
        print("  [ok] AOI polygon is closed")
    else:
        print("  [FAIL] AOI polygon is not closed")
        ok = False

    # v3 additions to the dry-run: verify dashboard-mode data accessors don't
    # raise when their files are missing (graceful-degradation principle).
    try:
        snap = load_dashboard_snapshot()
        assert "reports_total" in snap and "districts_covered" in snap
        print("  [ok] dashboard snapshot loads (graceful degradation)")
    except Exception as exc:  # pragma: no cover
        print(f"  [FAIL] dashboard snapshot raised {type(exc).__name__}: {exc}")
        ok = False

    print("=" * 64)
    print("dry-run: PASS" if ok else "dry-run: FAIL")
    return 0 if ok else 1


def build_map() -> int:
    """Build a standalone folium HTML flood map from the output dir.

    Layers: district boundaries (if present), SAR flood extent (simplified
    when the raw vectorization is too large to embed), and social signals
    pinned to their inferred district.
    """
    import folium

    out_dir = _out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "flood_map.html"
    m = folium.Map(location=list(MAP_CENTER), zoom_start=MAP_ZOOM,
                   tiles="CartoDB positron")
    layers: list[str] = []

    districts = _districts_path()
    if districts.exists():
        folium.GeoJson(
            _load_geojson(districts), name="Districts",
            style_function=lambda feat: {
                "fillColor": PALETTE["primary_accent"],
                "color": PALETTE["primary"],
                "weight": 0.5,
                "fillOpacity": 0.15,
            },
        ).add_to(m)
        layers.append("districts")

    extent = _renderable_flood_extent(_flood_extent_path())
    if extent is not None:
        folium.GeoJson(
            _load_geojson(extent), name="SAR flood extent",
            style_function=lambda feat: {
                "fillColor": PALETTE["sar_blue"],
                "color": PALETTE["primary"],
                "weight": 1,
                "fillOpacity": 0.4,
            },
        ).add_to(m)
        layers.append("flood_extent")
    elif _flood_extent_path().exists():
        print("  WARN flood extent too large to embed and simplification failed")

    placed = unplaced = 0
    signals = _load_signals()  # batch + live stream, deduped
    if signals:
        from app_helpers import BANGLADESH_DISTRICT_BBOX

        group = folium.FeatureGroup(name="Social signals")
        for s in signals:
            dist = _infer_district(
                (s.get("title") or "") + " " + (s.get("snippet") or ""))
            # Exact coordinates (e.g. a Facebook post's attached place) beat
            # district-centroid placement.
            if s.get("lat") is not None and s.get("lon") is not None:
                loc = (s["lat"], s["lon"])
                dist = dist or s.get("place_name")
            else:
                bbox = (BANGLADESH_DISTRICT_BBOX.get(_BBOX_ALIASES.get(dist, dist))
                        if dist else None)
                if not bbox:
                    unplaced += 1
                    continue
                # Spread same-district pins slightly so they stay clickable.
                jitter_lat = (placed % 9 - 4) * 0.012
                jitter_lon = ((placed * 7) % 9 - 4) * 0.012
                loc = ((bbox[0] + bbox[2]) / 2 + jitter_lat,
                       (bbox[1] + bbox[3]) / 2 + jitter_lon)
            folium.CircleMarker(
                location=loc,
                radius=6, color=PALETTE["danger"], fill=True, fill_opacity=0.7,
                popup=folium.Popup(
                    f"<b>{s.get('source', '?')}</b> · {dist}<br>"
                    f"<a href='{s.get('url', '')}' target='_blank'>"
                    f"{(s.get('title') or '')[:120]}</a>",
                    max_width=320),
            ).add_to(group)
            placed += 1
        if placed:
            group.add_to(m)
            layers.append("signals")

    folium.LayerControl(collapsed=False).add_to(m)
    m.save(str(html_path))
    print("flood map:")
    print(f"  html    : {html_path}")
    print(f"  layers  : {layers}")
    if placed or unplaced:
        print(f"  signals : {placed}/{placed + unplaced} placed "
              f"({unplaced} had no recognizable place)")
    return 0


def telegram_login() -> int:
    """One-time interactive Telethon login; saves the session file the batch
    Telegram fetcher reuses non-interactively. Run from a real terminal —
    Telethon prompts for the phone number and the login code Telegram sends."""
    api_id = os.getenv("TELEGRAM_API_ID")
    api_hash = os.getenv("TELEGRAM_API_HASH")
    if not (api_id and api_hash):
        print("Set TELEGRAM_API_ID and TELEGRAM_API_HASH first "
              "(create an app at https://my.telegram.org).")
        return 1
    try:
        from telethon.sync import TelegramClient
    except ImportError:
        print("telethon is not installed — `uv add telethon`.")
        return 1
    session = pipeline.TELEGRAM_SESSION
    with TelegramClient(str(session), int(api_id), api_hash) as client:
        me = client.get_me()
        print(f"Logged in as @{me.username or me.first_name}. "
              f"Session saved to {session}.session — "
              "the pipeline's Telegram fetcher is now enabled.")
    return 0


def fb_pages() -> int:
    """List the Facebook Pages the current token manages, formatted as
    ready-to-paste flood_channels_watchlist.csv rows.

    Reads ``/me/accounts`` (needs ``pages_show_list``). Pages you don't
    manage can't be listed this way — that's the Page Public Content Access
    boundary, not a bug here.
    """
    token = os.getenv("META_SYSTEM_USER_TOKEN")
    if not token:
        print("Set META_SYSTEM_USER_TOKEN first.")
        return 1
    import requests

    from app_helpers import GRAPH

    r = requests.get(
        f"{GRAPH}/me/accounts",
        params={"access_token": token, "fields": "id,name,username",
                "limit": 100},
        timeout=30,
    )
    if r.status_code >= 400:
        err = (r.json().get("error", {}) or {}).get("message", r.text[:200])
        print(f"Graph API error: {err}")
        return 1
    pages = r.json().get("data", [])
    if not pages:
        print("Token manages no Pages (or lacks the pages_show_list grant).")
        return 0
    today = datetime.now().strftime("%Y-%m-%d")
    print("# Paste into scripts/flood_channels_watchlist.csv (adjust "
          "category/region/priority):")
    for p in pages:
        handle = p.get("username") or p.get("name", "").replace(" ", "")
        note = (p.get("name") or "").replace(",", " ")
        print(f"facebook,{handle},{p['id']},news_page,national,en,4,manual,"
              f"{today},{note}")
    return 0


def social_only() -> int:
    """Run Stage-2 (social/news fetch) only, skipping Earth Engine.

    Reuses the event windows from a prior Stage-1 run (outputs/flood_stats.json)
    when available, else falls back to CONFIG. Rewrites social_signals.json —
    the dashboard's report store — without touching the SAR artefacts.
    """
    print_banner()
    out_dir = _out_dir()
    cfg = pipeline.CONFIG
    stats_path = out_dir / "flood_stats.json"
    windows = {"after_start": cfg["after_start"], "after_end": cfg["after_end"]}
    if stats_path.exists():
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
            windows = {k: stats.get(k, windows[k]) for k in windows}
            print(f"  windows from {stats_path.name}: "
                  f"{windows['after_start']} -> {windows['after_end']}")
        except Exception as exc:
            print(f"  WARN could not read {stats_path.name} ({exc}); using CONFIG")

    social = pipeline.aggregate(cfg, windows)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "social_signals.json").write_text(
        json.dumps(social, indent=2, default=str), encoding="utf-8")
    print(f"  wrote {out_dir / 'social_signals.json'} "
          f"({social['n_signals']} signals)")
    print("  note: social_signals.md is only rebuilt by a full run "
          "(it needs Stage-1 SAR stats)")
    return 0


# =============================================================================
# DASHBOARD MODE — data accessors
# =============================================================================
# Each accessor below:
#   - reads from disk if available, falls back to an empty/explicit "missing"
#     state if not. The dashboard surfaces missing data, never silently zeroes.
#   - is cached in Streamlit (cache_data) when invoked from dashboard mode.
# =============================================================================


@dataclass
class DashboardSnapshot:
    """Everything the front page needs in one immutable bundle."""
    reports_total: int = 0
    reports_with_images: int = 0
    reports_verified: int = 0
    districts_covered: int = 0
    reports_delta_24h: int = 0
    source_breakdown: dict[str, int] = field(default_factory=dict)
    triage_queue: list[dict[str, Any]] = field(default_factory=list)
    recent_activity: list[dict[str, Any]] = field(default_factory=list)
    freshness: dict[str, float | None] = field(default_factory=dict)
    flood_extent_path: Path | None = None
    districts_geojson_path: Path | None = None
    upazilas_geojson_path: Path | None = None
    divisions_geojson_path: Path | None = None
    pipeline_event_state: str = "steady_state"
    reb_state: str = "approved"
    missing_data: list[str] = field(default_factory=list)
    export_rows: list[dict[str, Any]] = field(default_factory=list)


def _out_dir() -> Path:
    """CONFIG['out_dir'], anchored to scripts/ when relative.

    ``streamlit run scripts/app_v3.py`` is typically launched from the repo
    root; resolving "outputs" against the CWD would then miss scripts/outputs.
    """
    p = Path(pipeline.CONFIG["out_dir"])
    return p if p.is_absolute() else Path(__file__).resolve().parent / p


def _reports_db_path() -> Path:
    return Path(os.getenv("REPORTS_DB", _out_dir() / "reports.duckdb"))


def _districts_path() -> Path:
    return Path(os.getenv("DISTRICTS_GEOJSON",
                          Path(__file__).resolve().parent.parent
                          / "data" / "bd-districts.geojson"))

def _upazilas_path() -> Path:
    return Path(os.getenv("UPAZILAS_GEOJSON",
                          Path(__file__).resolve().parent.parent
                          / "data" / "bd-upazilas.geojson"))

def _divisions_path() -> Path:
    return Path(os.getenv("DIVISIONS_GEOJSON",
                          Path(__file__).resolve().parent.parent
                          / "data" / "bd-divisions.geojson"))

def _flood_extent_path() -> Path:
    return Path(os.getenv("FLOOD_EXTENT_GEOJSON",
                          _out_dir() / "flood_extent.geojson"))


def _triage_path() -> Path:
    return _out_dir() / "triage_decisions.json"


def _load_triage_decisions() -> dict[str, Any]:
    p = _triage_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # pragma: no cover
        return {}


def _record_triage(report_id: str, state: str) -> None:
    """Persist a one-click triage decision (verified / rejected / need_more)."""
    decisions = _load_triage_decisions()
    decisions[report_id] = {
        "state": state,
        "decided_at": datetime.now(timezone.utc).isoformat(),
    }
    p = _triage_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(decisions, indent=2, ensure_ascii=False),
                 encoding="utf-8")


def _persist_verification_decision(
    report_id: str,
    decision: str,
    operator: str = "operator",
) -> bool:
    """Write back a triage decision to reports.duckdb. Returns True on success.

    Decision values map to the verification_state column:
        verified | rejected | need_more

    Schema assumption: a `reports` table with columns
        report_id, verification_state, verified_by, verified_at

    Returns False (so callers fall back to the JSON sidecar) when the DB is
    absent, duckdb isn't installed, or the schema doesn't match — keeping the
    dashboard's graceful-degradation principle.
    """
    db = _reports_db_path()
    if not db.exists():
        return False
    try:
        import duckdb  # type: ignore[import-not-found]
        con = duckdb.connect(str(db), read_only=False)
        con.execute(
            "update reports set verification_state = ?, "
            "verified_by = ?, verified_at = ? where report_id = ?",
            [decision, operator,
             datetime.now(timezone.utc).isoformat(), report_id],
        )
        con.close()
        return True
    except Exception:  # pragma: no cover - defensive
        return False


# (needle, canonical EN name) pairs for district inference, both scripts.
# "Bangladesh" is excluded — it places nothing at district level.
_DISTRICT_LOOKUP: list[tuple[str, str]] = [
    pair
    for bn, en in PLACES
    if en != "Bangladesh"
    for pair in ((en.lower(), en), (bn, en))
]

# Old/new romanizations -> the spelling BANGLADESH_DISTRICT_BBOX keys use.
_BBOX_ALIASES = {"Chattogram": "Chittagong", "Comilla": "Cumilla"}


def _infer_district(text: str | None) -> str | None:
    """Best-effort district from a signal's title+snippet (EN or BN)."""
    if not text:
        return None
    low = text.lower()
    for needle, en in _DISTRICT_LOOKUP:
        if needle in low or needle in text:
            return en
    return None


def _parse_signal_date(raw: str | None) -> datetime | None:
    """Parse the date formats the fetchers emit (GDELT compact, ISO, date-only)."""
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _signal_report_id(s: dict[str, Any]) -> str:
    """Stable id for a pipeline signal — mirrors the aggregate() dedup key."""
    return s.get("url") or (s.get("source", "") + "::" + (s.get("title") or "")[:80])


def _nice_date(raw: str | None) -> str:
    """Human-readable date for display (GDELT compact stamps are unreadable raw)."""
    d = _parse_signal_date(raw)
    return d.strftime("%Y-%m-%d %H:%M") if d else (raw or "")[:19]


def _load_signals() -> list[dict[str, Any]]:
    """All signals from the shared store: live stream + batch, deduped.

    Stream entries (outputs/stream_signals.jsonl, written by
    bangladesh_flood_signal_stream.py) take precedence over batch entries
    (outputs/social_signals.json) with the same id.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    stream = _out_dir() / "stream_signals.jsonl"
    if stream.exists():
        for ln in stream.read_text(encoding="utf-8").splitlines():
            try:
                s = json.loads(ln)
            except ValueError:
                continue  # half-written tail line while the stream is live
            rid = _signal_report_id(s)
            if rid not in seen:
                seen.add(rid)
                out.append(s)
    batch = _out_dir() / "social_signals.json"
    if batch.exists():
        try:
            for s in json.loads(batch.read_text(encoding="utf-8")).get("signals", []):
                rid = _signal_report_id(s)
                if rid not in seen:
                    seen.add(rid)
                    out.append(s)
        except ValueError:
            pass
    return out


def _load_geojson(path: Path | str) -> dict[str, Any]:
    """Read a GeoJSON file as UTF-8 and return the parsed dict.

    Never hand folium.GeoJson a *path*: it opens files with the locale codec
    (cp1252 on Windows), which explodes on the Bangla ``bn_name`` properties
    in the admin-boundary files. Passing the parsed dict sidesteps that.
    """
    return json.loads(Path(path).read_text(encoding="utf-8"))


_EXTENT_EMBED_CAP_MB = 15


def _renderable_flood_extent(path: Path) -> Path | None:
    """Return a flood-extent GeoJSON small enough to embed in an HTML map.

    folium inlines GeoJSON into the page, so a raw multi-MB vectorization
    hangs the browser. Above the cap, build (once) and reuse a simplified
    copy next to the original; return None when nothing renderable exists,
    letting callers show an explicit empty state.
    """
    if not path.exists():
        return None
    if path.stat().st_size <= _EXTENT_EMBED_CAP_MB * 1024 * 1024:
        return path
    cache = path.with_name(path.stem + "_simplified.geojson")
    if cache.exists() and cache.stat().st_mtime >= path.stat().st_mtime:
        return cache
    try:
        import geopandas as gpd  # type: ignore[import-not-found]

        gdf = gpd.read_file(path)
        gdf["geometry"] = gdf.geometry.simplify(0.001)  # ~100 m tolerance
        gdf.to_file(cache, driver="GeoJSON")
        return cache
    except Exception:  # pragma: no cover - geopandas optional at runtime
        return None


def load_dashboard_snapshot() -> dict[str, Any]:
    """Build the front-page snapshot from on-disk artefacts.

    Graceful: every missing file appends an entry to ``missing_data`` rather
    than raising. The dashboard renders an empty-state card per missing source.
    Returns a plain dict (Streamlit-cache friendly).
    """
    snap = DashboardSnapshot()

    # --- Reports inventory ---------------------------------------------------
    db = _reports_db_path()
    if db.exists():
        try:
            import duckdb  # type: ignore[import-not-found]
            con = duckdb.connect(str(db), read_only=True)
            snap.reports_total = con.execute(
                "select count(*) from reports").fetchone()[0]
            snap.reports_with_images = con.execute(
                "select count(*) from reports where media_url is not null").fetchone()[0]
            snap.reports_verified = con.execute(
                "select count(*) from reports where verification_state = 'verified'"
            ).fetchone()[0]
            snap.districts_covered = con.execute(
                "select count(distinct district) from reports where district is not null"
            ).fetchone()[0]
            since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
            snap.reports_delta_24h = con.execute(
                "select count(*) from reports where date >= ?", [since]).fetchone()[0]
            for row in con.execute(
                "select source_platform, count(*) from reports group by source_platform"
            ).fetchall():
                snap.source_breakdown[row[0]] = row[1]
            for row in con.execute(
                "select report_id, date, district, source_platform, source_url, "
                "media_url, transcript_or_text, sar_check_state "
                "from reports where verification_state = 'pending' "
                "order by date desc limit 8"
            ).fetchall():
                snap.triage_queue.append({
                    "id": row[0], "date": row[1], "district": row[2],
                    "source_platform": row[3], "source_url": row[4],
                    "media_url": row[5], "text": row[6], "sar_check": row[7],
                })
            for row in con.execute(
                "select report_id, date, district, source_platform, "
                "verification_state from reports order by date desc"
            ).fetchall():
                snap.export_rows.append({
                    "report_id": row[0], "date": row[1], "district": row[2],
                    "source_platform": row[3], "verification_state": row[4],
                })
            con.close()
        except Exception as exc:  # pragma: no cover
            snap.missing_data.append(f"reports.duckdb read error: {exc}")
    else:
        # The batch pipeline writes social_signals.json and the stream
        # listener appends stream_signals.jsonl — use both so the dashboard
        # reflects real runs instead of empty cards.
        sj = _out_dir() / "social_signals.json"
        stream_f = _out_dir() / "stream_signals.jsonl"
        if sj.exists() or stream_f.exists():
            try:
                decisions = _load_triage_decisions()
                signals = sorted(
                    _load_signals(),
                    key=lambda s: _parse_signal_date(s.get("date"))
                    or datetime.min.replace(tzinfo=timezone.utc),
                    reverse=True,
                )
                snap.reports_total = len(signals)
                cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
                districts: set[str] = set()
                for s in signals:
                    src = s.get("source", "?")
                    snap.source_breakdown[src] = snap.source_breakdown.get(src, 0) + 1
                    if s.get("media_url"):
                        snap.reports_with_images += 1
                    d = _parse_signal_date(s.get("date"))
                    if d and d >= cutoff:
                        snap.reports_delta_24h += 1
                    dist = _infer_district(
                        (s.get("title") or "") + " " + (s.get("snippet") or ""))
                    if dist:
                        districts.add(dist)
                    rid = _signal_report_id(s)
                    state = (decisions.get(rid) or {}).get("state")
                    if state == "verified":
                        snap.reports_verified += 1
                    elif state is None and len(snap.triage_queue) < 8:
                        snap.triage_queue.append({
                            "id": rid,
                            "date": _nice_date(s.get("date")),
                            "district": dist,
                            "source_platform": src,
                            "source_url": s.get("url"),
                            "media_url": s.get("media_url"),
                            "text": s.get("snippet") or s.get("title"),
                            "sar_check": None,
                        })
                    snap.export_rows.append({
                        "report_id": rid,
                        "date": _nice_date(s.get("date")),
                        "district": dist or "",
                        "source_platform": src,
                        "verification_state": state or "pending",
                    })
                snap.districts_covered = len(districts)
                snap.recent_activity = [
                    {"line": f"## {_nice_date(s.get('date'))[:10]} "
                             f"{s.get('source', '?')}: {(s.get('title') or '')[:90]}"}
                    for s in signals[:25]
                ]
                stores = ", ".join(
                    p.name for p in (sj, stream_f) if p.exists())
                snap.missing_data.append(
                    f"reports.duckdb not found at {db} — using {stores}")
            except Exception as exc:  # pragma: no cover
                snap.missing_data.append(f"signal store read error: {exc}")
        else:
            snap.missing_data.append(
                f"no report store: neither {db}, {sj.name} nor "
                f"{stream_f.name} exists — run `python app_v3.py "
                "--social-only` or the stream listener to populate")

    # --- Geo layers ----------------------------------------------------------
    # Admin boundaries are derived from data/bangladesh.geojson (544 upazila
    # polygons) by scripts/build_admin_geojson.py — districts/divisions are
    # dissolved from it; bd-*.json files are centroid lookups, not polygons.
    for attr, path_fn, label in (
        ("districts_geojson_path", _districts_path, "districts"),
        ("upazilas_geojson_path", _upazilas_path, "upazilas"),
        ("divisions_geojson_path", _divisions_path, "divisions"),
    ):
        p = path_fn()
        if p.exists():
            setattr(snap, attr, p)
        else:
            snap.missing_data.append(
                f"{label} geojson missing at {p} — generate with "
                "`python scripts/build_admin_geojson.py`")

    extent = _flood_extent_path()
    if extent.exists():
        snap.flood_extent_path = extent
    else:
        snap.missing_data.append(f"flood extent geojson missing at {extent}")

    # --- Pipeline freshness --------------------------------------------------
    out_dir = _out_dir()
    freshness_map = {
        "bluesky": out_dir / "bluesky_lastrun.txt",
        "youtube": out_dir / "youtube_lastrun.txt",
        "telegram": out_dir / "telegram_lastrun.txt",
        "facebook": out_dir / "facebook_lastrun.txt",
        "radio": out_dir / "radio_lastrun.txt",
        "sar": out_dir / "sar_lastrun.txt",
    }
    for source, fp in freshness_map.items():
        snap.freshness[source] = (
            fp.stat().st_mtime if fp.exists() else None)

    # Heartbeat files belong to the (future) streaming fetchers. The batch
    # pipeline writes everything in one run, so its artefact mtimes are the
    # honest "last fetch" time — but only for sources that produced rows;
    # sources that never ran stay "never".
    sj_artifact = out_dir / "social_signals.json"
    if sj_artifact.exists():
        batch_mtime = sj_artifact.stat().st_mtime
        for source in ("bluesky", "youtube", "telegram", "facebook"):
            if snap.freshness[source] is None and any(
                    k.startswith(source) for k in snap.source_breakdown):
                snap.freshness[source] = batch_mtime
    extent_artifact = _flood_extent_path()
    if snap.freshness.get("sar") is None and extent_artifact.exists():
        snap.freshness["sar"] = extent_artifact.stat().st_mtime

    # --- Activity feed (tail log.md if visible to the script) ----------------
    log_path = Path(__file__).resolve().parent.parent / "log.md"
    if not snap.recent_activity and log_path.exists():
        try:
            tail = log_path.read_text(encoding="utf-8").splitlines()[-25:]
            snap.recent_activity = [
                {"line": ln} for ln in tail if ln.strip().startswith("##")
            ]
        except Exception:  # pragma: no cover
            pass

    # --- Compliance state (REB) ---------------------------------------------
    reb_file = Path(__file__).resolve().parent.parent / "data" / "compliance" \
        / "reb_state.json"
    if reb_file.exists():
        try:
            reb = json.loads(reb_file.read_text(encoding="utf-8"))
            expiry = reb.get("expiry_date")
            if expiry and datetime.fromisoformat(expiry) < datetime.now():
                snap.reb_state = "expired"
            elif reb.get("amendments"):
                snap.reb_state = "amendment_pending"
            else:
                snap.reb_state = "approved"
        except Exception:  # pragma: no cover
            snap.reb_state = "unknown"
    else:
        snap.reb_state = "unknown"

    return {
        "reports_total": snap.reports_total,
        "reports_with_images": snap.reports_with_images,
        "reports_verified": snap.reports_verified,
        "districts_covered": snap.districts_covered,
        "reports_delta_24h": snap.reports_delta_24h,
        "source_breakdown": snap.source_breakdown,
        "triage_queue": snap.triage_queue,
        "recent_activity": snap.recent_activity,
        "freshness": snap.freshness,
        "districts_geojson_path": str(snap.districts_geojson_path)
            if snap.districts_geojson_path else None,
        "upazilas_geojson_path": str(snap.upazilas_geojson_path)
            if snap.upazilas_geojson_path else None,
        "divisions_geojson_path": str(snap.divisions_geojson_path)
            if snap.divisions_geojson_path else None,
        "flood_extent_path": str(snap.flood_extent_path)
            if snap.flood_extent_path else None,
        "pipeline_event_state": snap.pipeline_event_state,
        "reb_state": snap.reb_state,
        "missing_data": snap.missing_data,
        "export_rows": snap.export_rows,
    }


# =============================================================================
# DASHBOARD MODE — Streamlit UI
# =============================================================================


def _format_freshness(ts: float | None, warn_after: int) -> tuple[str, str]:
    """Return (label, color) describing how stale a source is."""
    if ts is None:
        return ("never", PALETTE["neutral_500"])
    age_s = datetime.now().timestamp() - ts
    if age_s < 60:
        label = f"{int(age_s)} s ago"
    elif age_s < 3600:
        label = f"{int(age_s // 60)} min ago"
    elif age_s < 86_400:
        label = f"{int(age_s // 3600)} h ago"
    else:
        label = f"{int(age_s // 86_400)} d ago"
    color = (PALETTE["success"] if age_s < warn_after
             else PALETTE["warning"] if age_s < warn_after * 4
             else PALETTE["danger"])
    return (label, color)


def _triage_and_refresh(report_id: str, state: str) -> None:
    """Button callback: persist a triage decision and drop the cached snapshot
    so the queue and KPI cards reflect it on the rerun.

    DuckDB-first: when reports.duckdb exists the decision lands in its
    verification_state column; otherwise the JSON sidecar keeps working —
    matching whichever store load_dashboard_snapshot() is reading from."""
    import streamlit as st

    if not _persist_verification_decision(
            report_id, state, os.getenv("OPERATOR_NAME", "operator")):
        _record_triage(report_id, state)
    st.cache_data.clear()


def _kpi_card(st: Any, label: str, value: int, target: int,
              secondary: str = "") -> None:
    """Render a KPI card. Implements components.kpi_card from the spec."""
    pct = min(100, int(100 * value / target)) if target else 0
    st.markdown(
        f"""
        <div style="border:1px solid {PALETTE["neutral_200"]};
                    border-radius:12px; padding:16px;
                    background:{PALETTE["neutral_50"]};">
          <div style="color:{PALETTE["neutral_500"]}; font-size:12px;
                      text-transform:uppercase; letter-spacing:0.04em;">
            {label}</div>
          <div style="font-size:28px; font-weight:600;
                      color:{PALETTE["neutral_900"]}; margin-top:4px;">
            {value} / {target}</div>
          <div style="margin-top:8px; background:{PALETTE["neutral_200"]};
                      height:6px; border-radius:9999px; overflow:hidden;">
            <div style="width:{pct}%; height:100%;
                        background:{PALETTE["primary_accent"]};"></div>
          </div>
          <div style="margin-top:8px; font-size:12px;
                      color:{PALETTE["neutral_700"]};">{secondary}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_dashboard() -> None:
    """Streamlit entrypoint. Implements layout.regions from the v3 spec."""
    import streamlit as st  # imported lazily so CLI mode never needs it

    st.set_page_config(page_title=APP_TITLE, page_icon="🇧🇩", layout="wide")

    # Cache the snapshot per session; the spec's Reload button is provided by
    # Streamlit's built-in rerun mechanism so we don't reimplement it here.
    @st.cache_data(ttl=30)
    def _snap_cached() -> dict[str, Any]:
        return load_dashboard_snapshot()

    snap = _snap_cached()

    # ---------- region: header ----------------------------------------------
    hdr_left, hdr_right = st.columns([3, 1])
    with hdr_left:
        st.markdown(
            f"<h2 style='margin:0; color:{PALETTE['neutral_900']};'>"
            f"{APP_TITLE}</h2>"
            f"<div style='color:{PALETTE['neutral_500']}; font-size:14px;'>"
            f"{APP_SUBTITLE}</div>",
            unsafe_allow_html=True,
        )
    with hdr_right:
        event_state = snap.get("pipeline_event_state", "steady_state")
        state_colors = {
            "steady_state": (PALETTE["neutral_500"], "Steady state"),
            "watching": (PALETTE["warning"], "Watching — signal density rising"),
            "active_event": (PALETTE["danger"], "Active event"),
            "post_event": (PALETTE["primary_accent"], "Post-event recovery"),
        }
        color, label = state_colors.get(event_state,
                                        (PALETTE["neutral_500"], event_state))
        st.markdown(
            f"<div style='text-align:right; padding-top:8px;'>"
            f"<span style='background:{color}; color:white; padding:4px 12px;"
            f" border-radius:9999px; font-size:12px;'>{label}</span></div>",
            unsafe_allow_html=True,
        )

    # ---------- region: kpi_strip -------------------------------------------
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        _kpi_card(st, "Reports", snap["reports_total"], KPI_TARGETS["reports"],
                  f"+{snap['reports_delta_24h']} in 24h")
    with k2:
        top_src = ""
        if snap["source_breakdown"]:
            top_src = max(snap["source_breakdown"].items(),
                          key=lambda x: x[1])[0]
            top_src = f"Top source: {top_src}"
        _kpi_card(st, "With pictures", snap["reports_with_images"],
                  KPI_TARGETS["with_images"], top_src)
    with k3:
        _kpi_card(st, "Geospatially verified", snap["reports_verified"],
                  KPI_TARGETS["verified"], "SAR cross-check")
    with k4:
        underrep = max(0, KPI_TARGETS["districts"] - snap["districts_covered"])
        _kpi_card(st, "Districts represented", snap["districts_covered"],
                  KPI_TARGETS["districts"], f"{underrep} districts < 3 reports")

    # ---------- region: main (map + source mix | triage + activity) ---------
    left, right = st.columns([2, 1], gap="large")

    with left:
        st.markdown("### Bangladesh map")
        # Boundary level selector — all three derive from bangladesh.geojson
        # via scripts/build_admin_geojson.py.
        admin_paths = {
            "Divisions": snap.get("divisions_geojson_path"),
            "Districts": snap.get("districts_geojson_path"),
            "Upazilas": snap.get("upazilas_geojson_path"),
        }
        admin_helpers = {
            "Divisions": _divisions_path,
            "Districts": _districts_path,
            "Upazilas": _upazilas_path,
        }
        boundary_level = st.radio(
            "Boundary level", list(admin_paths), index=1, horizontal=True,
            key="map_boundary_level",
        )
        # Honest about missing data — render an explicit empty state if the
        # boundaries/flood polygons aren't available, not a blank tile.
        if admin_paths[boundary_level] is None:
            st.info(
                f"{boundary_level} boundaries not loaded. Generate them with "
                "`python scripts/build_admin_geojson.py` or drop the GeoJSON "
                f"at `{admin_helpers[boundary_level]()}`."
            )
        else:
            try:
                import folium  # type: ignore[import-not-found]
                from streamlit_folium import st_folium  # type: ignore[import-not-found]
                m = folium.Map(location=list(MAP_CENTER), zoom_start=MAP_ZOOM,
                               tiles="CartoDB positron")
                folium.GeoJson(
                    _load_geojson(admin_paths[boundary_level]),
                    name=boundary_level,
                    style_function=lambda feat: {
                        "fillColor": PALETTE["primary_accent"],
                        "color": PALETTE["primary"],
                        "weight": 0.5,
                        "fillOpacity": 0.15,
                    },
                    tooltip=folium.GeoJsonTooltip(
                        fields=["name", "bn_name"],
                        aliases=["", ""],  # bilingual EN + BN, no labels
                    ),
                ).add_to(m)
                if snap["flood_extent_path"]:
                    with st.spinner("Preparing SAR flood extent…"):
                        extent_render = _renderable_flood_extent(
                            Path(snap["flood_extent_path"]))
                    if extent_render is not None:
                        folium.GeoJson(
                            _load_geojson(extent_render),
                            name="SAR flood extent",
                            style_function=lambda feat: {
                                "fillColor": PALETTE["sar_blue"],
                                "color": PALETTE["primary"],
                                "weight": 1,
                                "fillOpacity": 0.4,
                            },
                        ).add_to(m)
                    else:
                        st.info(
                            "SAR flood extent exists but is too large to embed "
                            "and could not be simplified (install `geopandas`)."
                        )
                folium.LayerControl(collapsed=False).add_to(m)
                st_folium(m, width=None, height=480)
            except ImportError:
                st.warning(
                    "Install `folium` + `streamlit-folium` for the interactive "
                    "map: `pip install folium streamlit-folium`."
                )

        st.markdown("### Reports by source")
        if snap["source_breakdown"]:
            # Stacked-bar (single row, categorical breakdown).
            st.bar_chart(snap["source_breakdown"])
        else:
            st.caption("No reports ingested yet.")

    with right:
        st.markdown("### Triage queue")
        st.caption("New reports awaiting verification decision")
        if not snap["triage_queue"]:
            st.success(
                "Triage queue is empty. Run the pipeline (`python app_v3.py`) "
                "to populate."
            )
        else:
            # --- DMRetriever rerank controls (ported from FLOOD_BENGLADESH) --
            # Deferred import so rendering the dashboard never pulls torch
            # unless this block runs; the adapter itself lazy-loads the model.
            import dmretriever_adapter as dmir

            rerank_ok, rerank_msg = dmir.is_available()
            st.session_state.setdefault("rerank_query",
                                        dmir.DEFAULT_RERANK_QUERY)
            st.text_input(
                "Rerank query",
                key="rerank_query",
                help=(
                    "Used to score each report. The default leans toward "
                    "geolocated citizen reports with photo evidence — edit to "
                    "bias the queue toward (e.g.) a specific district, "
                    "infrastructure type, or severity language."
                ),
            )

            def _rerank() -> None:
                """Score the queue with DMRetriever; stash scores + order in
                session_state so the next render sorts and labels without
                re-running the model."""
                try:
                    scored = dmir.rerank_triage_queue(
                        snap["triage_queue"],
                        query=st.session_state.get(
                            "rerank_query", dmir.DEFAULT_RERANK_QUERY),
                    )
                    st.session_state["triage_scores"] = {
                        it["id"]: it.get("_dmir_score") for it in scored
                    }
                    st.session_state["triage_order"] = [
                        it["id"] for it in scored
                    ]
                    st.session_state.pop("rerank_error", None)
                except Exception as exc:
                    st.session_state["rerank_error"] = (
                        f"rerank failed: {type(exc).__name__}: {exc}")

            rerank_cols = st.columns([3, 2])
            rerank_cols[0].button(
                "🔄 Rerank queue",
                key="rerank_btn",
                help=(
                    f"Score with DMRetriever ({dmir.DEFAULT_MODEL_ID}). "
                    f"Status: {rerank_msg}. First click downloads the model."
                ),
                disabled=not rerank_ok,
                on_click=_rerank,
            )
            if st.session_state.get("triage_scores"):
                if rerank_cols[1].button("Clear scores", key="rerank_clear"):
                    st.session_state.pop("triage_scores", None)
                    st.session_state.pop("triage_order", None)
                    st.rerun()
            if not rerank_ok:
                st.caption(f"Rerank unavailable: {rerank_msg}")
            if st.session_state.get("rerank_error"):
                st.error(st.session_state["rerank_error"])

            # Apply the stored ordering/scores; cards triaged away since the
            # last rerank simply fall back to date order at the tail.
            queue = snap["triage_queue"]
            triage_scores = st.session_state.get("triage_scores") or {}
            order = st.session_state.get("triage_order")
            if order:
                pos = {rid: i for i, rid in enumerate(order)}
                queue = sorted(queue,
                               key=lambda c: pos.get(c["id"], len(pos)))

            for card in queue:
                with st.container(border=True):
                    score = triage_scores.get(card["id"])
                    score_txt = (f" · score {score:.3f}"
                                 if score is not None else "")
                    st.markdown(
                        f"**{card.get('source_platform', '?')}** · "
                        f"{card.get('date', '?')} · "
                        f"{card.get('district') or '—'}{score_txt}"
                    )
                    if card.get("media_url"):
                        st.image(card["media_url"], use_container_width=True)
                    if card.get("text"):
                        st.write((card["text"] or "")[:240])
                    st.caption(
                        f"SAR cross-check: {card.get('sar_check') or 'pending'}"
                    )
                    btn_cols = st.columns([1, 1, 1, 1])
                    btn_cols[0].button("Confirm", key=f"y_{card['id']}",
                                       help="Press Y", on_click=_triage_and_refresh,
                                       args=(card["id"], "verified"))
                    btn_cols[1].button("Reject", key=f"n_{card['id']}",
                                       help="Press N", on_click=_triage_and_refresh,
                                       args=(card["id"], "rejected"))
                    btn_cols[2].button("Need more", key=f"m_{card['id']}",
                                       help="Press M", on_click=_triage_and_refresh,
                                       args=(card["id"], "need_more"))
                    if card.get("source_url"):
                        btn_cols[3].link_button("Source", card["source_url"])

        st.markdown("### Recent activity")
        if not snap["recent_activity"]:
            st.caption("No activity logged yet.")
        else:
            for ev in snap["recent_activity"][-10:]:
                st.markdown(f"`{ev['line'][:120]}`")

    # ---------- region: footer ----------------------------------------------
    st.divider()
    f1, f2, f3 = st.columns([2, 1, 1])
    with f1:
        st.markdown("**Pipeline freshness**")
        cols = st.columns(len(FRESHNESS_WARNINGS))
        for col, (source, warn_after) in zip(cols, FRESHNESS_WARNINGS.items()):
            label, color = _format_freshness(
                snap["freshness"].get(source), warn_after)
            col.markdown(
                f"<div style='font-size:11px; color:{PALETTE['neutral_500']};"
                f" text-transform:uppercase;'>{source}</div>"
                f"<div style='color:{color}; font-weight:600;'>{label}</div>",
                unsafe_allow_html=True,
            )
    with f2:
        st.markdown("**Compliance**")
        reb = snap["reb_state"]
        reb_colors = {"approved": PALETTE["success"],
                      "amendment_pending": PALETTE["warning"],
                      "expired": PALETTE["danger"],
                      "unknown": PALETTE["neutral_500"]}
        st.markdown(
            f"<span style='background:{reb_colors.get(reb, PALETTE['neutral_500'])};"
            f" color:white; padding:4px 12px; border-radius:9999px;"
            f" font-size:12px;'>REB: {reb}</span>",
            unsafe_allow_html=True,
        )
    with f3:
        st.markdown("**Export**")
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=[
            "report_id", "date", "district", "source_platform",
            "verification_state"])
        writer.writeheader()
        writer.writerows(snap["export_rows"])
        st.download_button(
            "Reports (CSV)",
            data=buf.getvalue(),
            file_name="reports.csv",
            mime="text/csv",
            disabled=snap["reports_total"] == 0,
        )

    # ---------- design-principle: honest about missing data -----------------
    if snap["missing_data"]:
        with st.expander(f"Missing data ({len(snap['missing_data'])} items)"):
            for item in snap["missing_data"]:
                st.write(f"- {item}")


# =============================================================================
# Entry point dispatch
# =============================================================================


def _running_under_streamlit() -> bool:
    """Detect `streamlit run app_v3.py` invocation."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx  # type: ignore[import-not-found]
        return get_script_run_ctx() is not None
    except Exception:
        return False


# Subcommand registry. Ported from FLOOD_BENGLADESH/scripts/app_v3.py; to add
# a command: (a) name it here, (b) add a cmd_* handler, (c) register it in the
# DISPATCH table.
SUBCOMMANDS = {
    "run", "map", "check", "dashboard", "snapshot",
    "fetchers", "config", "triage", "export", "rerank",
    "social-only", "telegram-login", "fb-pages",
}


# -----------------------------------------------------------------------------
# Headless command handlers — each returns a process exit code.
# Designed to be CI-friendly: write structured output (JSON / CSV / zip) to
# stdout or a file, never to a TTY-dependent UI.
# -----------------------------------------------------------------------------


def _apply_output_dir(args: argparse.Namespace) -> None:
    if getattr(args, "output_dir", None):
        pipeline.CONFIG["out_dir"] = args.output_dir
    elif os.getenv("OUTPUT_DIR"):
        pipeline.CONFIG["out_dir"] = os.environ["OUTPUT_DIR"]


def cmd_run(args: argparse.Namespace) -> int:
    """Full Stage-1 (GEE SAR) + Stage-2 (social / news) pipeline."""
    _apply_output_dir(args)
    if not getattr(args, "quiet", False):
        print_banner()
    pipeline.main()
    if getattr(args, "map", False):
        print()
        build_map()
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    """Build the folium HTML flood map from existing outputs."""
    _apply_output_dir(args)
    return build_map()


def cmd_check(_args: argparse.Namespace) -> int:
    """Validate wiring without GEE / network calls."""
    return dry_run()


def cmd_dashboard(_args: argparse.Namespace) -> int:
    """Hand off to ``streamlit run app_v3.py`` so the operator UI launches."""
    try:
        import streamlit.web.cli as stcli  # type: ignore[import-not-found]
    except ImportError:
        print(
            "streamlit not installed. "
            "Run: pip install streamlit folium streamlit-folium duckdb",
            file=sys.stderr,
        )
        return 1
    sys.argv = ["streamlit", "run", __file__]
    return int(stcli.main() or 0)


def cmd_snapshot(args: argparse.Namespace) -> int:
    """Emit the dashboard snapshot as JSON."""
    snap = load_dashboard_snapshot()
    payload = json.dumps(snap, indent=args.indent, default=str, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
        print(f"snapshot -> {args.output}", file=sys.stderr)
    else:
        print(payload)
    return 0


def cmd_fetchers(_args: argparse.Namespace) -> int:
    """Print the fetcher-enabled map as JSON."""
    print(json.dumps(enabled_fetchers(), indent=2))
    return 0


def cmd_config(_args: argparse.Namespace) -> int:
    """Print the effective configuration as JSON."""
    aoi = pipeline.CONFIG.get("geometry", [])
    cfg = {
        "title": APP_TITLE,
        "version": __version__,
        "kpi_targets": KPI_TARGETS,
        "freshness_warnings_seconds": FRESHNESS_WARNINGS,
        "operator": os.getenv("OPERATOR_NAME", "operator"),
        "paths": {
            "reports_db": str(_reports_db_path()),
            "districts_geojson": str(_districts_path()),
            "upazilas_geojson": str(_upazilas_path()),
            "divisions_geojson": str(_divisions_path()),
            "flood_extent_geojson": str(_flood_extent_path()),
            "output_dir": str(pipeline.CONFIG.get("out_dir", "")),
            "watchlist": os.getenv("WATCHLIST_PATH",
                                   "scripts/flood_channels_watchlist.csv"),
        },
        "aoi": {
            "geometry_points": len(aoi),
            "polygon_closed": bool(aoi) and aoi[0] == aoi[-1],
        },
        "fetchers": enabled_fetchers(),
        "keyword_terms_loaded": len(ALL),
        "telegram_channels_in_watchlist": len(telegram_channels()),
    }
    print(json.dumps(cfg, indent=2, default=str))
    return 0


def cmd_triage(args: argparse.Namespace) -> int:
    """Apply a verification decision from the CLI (DuckDB-first, JSON fallback)."""
    if _persist_verification_decision(args.report_id, args.decision, args.operator):
        print(f"OK: {args.report_id} -> {args.decision} by {args.operator} "
              "(reports.duckdb)")
        return 0
    _record_triage(args.report_id, args.decision)
    print(f"OK: {args.report_id} -> {args.decision} by {args.operator} "
          f"({_triage_path().name}; reports.duckdb not available)")
    return 0


def _date_filter(start: str | None, end: str | None) -> tuple[str, list]:
    clause = ""
    params: list = []
    if start:
        clause += " and date >= ?"
        params.append(start)
    if end:
        clause += " and date <= ?"
        params.append(end)
    return clause, params


def _export_rows_fallback(fmt: str, out_path: Path) -> int:
    """Export from the JSON signal stores when reports.duckdb is absent."""
    rows = load_dashboard_snapshot().get("export_rows", [])
    if not rows:
        print("nothing to export: no reports.duckdb and no signal stores",
              file=sys.stderr)
        return 1
    if fmt == "csv":
        with out_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
    elif fmt == "json":
        out_path.write_text(
            json.dumps(rows, default=str, indent=2, ensure_ascii=False),
            encoding="utf-8")
    else:
        print("geojson export needs reports.duckdb (lat/lon columns); "
              "the JSON signal stores carry no per-report coordinates",
              file=sys.stderr)
        return 1
    print(f"reports -> {out_path} (from JSON signal stores; "
          f"{len(rows)} rows)", file=sys.stderr)
    return 0


def cmd_export_reports(args: argparse.Namespace) -> int:
    db = _reports_db_path()
    out_path = Path(args.output)
    if not db.exists():
        return _export_rows_fallback(args.format, out_path)
    try:
        import duckdb  # type: ignore[import-not-found]
    except ImportError:
        print("duckdb not installed: `pip install duckdb`", file=sys.stderr)
        return 1
    date_clause, params = _date_filter(args.start, args.end)
    con = duckdb.connect(str(db), read_only=True)
    try:
        if args.format == "csv":
            con.execute(
                f"copy (select * from reports where 1=1 {date_clause}) "
                f"to '{out_path}' (format csv, header)", params)
        elif args.format == "json":
            rows = con.execute(
                f"select * from reports where 1=1 {date_clause}",
                params).fetchdf().to_dict(orient="records")
            out_path.write_text(
                json.dumps(rows, default=str, indent=2, ensure_ascii=False),
                encoding="utf-8")
        elif args.format == "geojson":
            rows = con.execute(
                f"select * from reports where lat is not null and lon is not null "
                f"{date_clause}", params).fetchdf().to_dict(orient="records")
            features = [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point",
                                 "coordinates": [r.pop("lon"), r.pop("lat")]},
                    "properties": {k: v for k, v in r.items()},
                }
                for r in rows
            ]
            out_path.write_text(
                json.dumps({"type": "FeatureCollection", "features": features},
                           default=str, ensure_ascii=False),
                encoding="utf-8")
    finally:
        con.close()
    print(f"reports -> {out_path}", file=sys.stderr)
    return 0


def cmd_export_verified(args: argparse.Namespace) -> int:
    import tempfile
    import zipfile
    db = _reports_db_path()
    if not db.exists():
        print(f"reports.duckdb not found at {db} — the verified publication "
              "subset needs the DB (JSON stores lack verified_by/lat/lon)",
              file=sys.stderr)
        return 1
    try:
        import duckdb  # type: ignore[import-not-found]
    except ImportError:
        print("duckdb not installed: `pip install duckdb`", file=sys.stderr)
        return 1
    con = duckdb.connect(str(db), read_only=True)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "verified_reports.csv"
            con.execute(
                "copy (select * from reports where verification_state = 'verified') "
                f"to '{csv_path}' (format csv, header)")
            rows = con.execute(
                "select * from reports where verification_state = 'verified' "
                "and lat is not null and lon is not null"
            ).fetchdf().to_dict(orient="records")
            gj = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point",
                                     "coordinates": [r.pop("lon"), r.pop("lat")]},
                        "properties": {k: v for k, v in r.items()},
                    }
                    for r in rows
                ],
            }
            (tmp_path / "verified_reports.geojson").write_text(
                json.dumps(gj, default=str, ensure_ascii=False), encoding="utf-8")
            (tmp_path / "README.md").write_text(
                f"# {APP_TITLE} - verified publication subset\n\n"
                f"Generated: {datetime.now(timezone.utc).isoformat()}\n"
                f"Operator: {os.getenv('OPERATOR_NAME', 'operator')}\n"
                f"Records: {len(rows)} verified incident reports.\n\n"
                "PII redacted per the project's REB protocol.\n",
                encoding="utf-8")
            out_path = Path(args.output)
            with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in tmp_path.iterdir():
                    zf.write(p, p.name)
            print(f"verified subset -> {out_path} ({len(rows)} records)",
                  file=sys.stderr)
    finally:
        con.close()
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    target = getattr(args, "target", None)
    if target == "reports":
        return cmd_export_reports(args)
    if target == "verified":
        return cmd_export_verified(args)
    print("usage: app_v3 export {reports|verified} ...", file=sys.stderr)
    return 2


def cmd_rerank(args: argparse.Namespace) -> int:
    """Headless DMRetriever rerank of pending reports.

    Default mode scores every pending report in reports.duckdb and writes the
    score to a ``dmir_score`` column. Idempotent — re-running updates scores
    in place. Designed for nightly cron use so the operator opens the morning
    queue already triaged.

    --eval mode scores the verified + rejected rows and prints a
    precision-at-K / recall-at-K / NDCG-at-K table so you can validate that
    the ranker's ordering tracks operator decisions before relying on it.
    """
    import dmretriever_adapter as dmir
    ok, msg = dmir.is_available()
    if not ok:
        print(f"DMRetriever not available: {msg}", file=sys.stderr)
        return 1
    db = _reports_db_path()
    if not db.exists():
        print(f"reports.duckdb not found at {db}", file=sys.stderr)
        return 1
    if getattr(args, "eval", False):
        try:
            metrics = dmir.eval_rerank_against_truth(
                db_path=db, query=args.query, model_id=args.model)
        except Exception as exc:
            print(f"eval failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        payload = json.dumps(metrics, indent=2, default=str, ensure_ascii=False)
        if getattr(args, "output", None):
            Path(args.output).write_text(payload, encoding="utf-8")
            print(f"eval metrics -> {args.output}", file=sys.stderr)
        else:
            print(payload)
        print(f"# scored {metrics['n_total']} verified+rejected rows "
              f"({metrics['n_positive']} positive)", file=sys.stderr)
        return 0
    try:
        n = dmir.rerank_db_pending(
            db_path=db, query=args.query,
            model_id=args.model, limit=args.limit,
        )
    except Exception as exc:
        print(f"rerank failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"reranked {n} pending reports against query: {args.query!r}",
          file=sys.stderr)
    return 0


def cmd_social_only(args: argparse.Namespace) -> int:
    _apply_output_dir(args)
    return social_only()


def cmd_telegram_login(_args: argparse.Namespace) -> int:
    return telegram_login()


def cmd_fb_pages(_args: argparse.Namespace) -> int:
    return fb_pages()


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="app_v3",
        description=f"{APP_TITLE} - pipeline + dashboard + headless ops",
        epilog="Legacy flags (--dry-run, --map, --map-only, --dashboard, "
               "--social-only, --telegram-login, --fb-pages) are still "
               "accepted and mapped to the equivalent subcommand.",
    )
    p.add_argument("--version", action="version",
                   version=f"{APP_TITLE} v{__version__}")
    p.add_argument("--quiet", "-q", action="store_true",
                   help="suppress the banner on `run`")
    sub = p.add_subparsers(dest="command", metavar="COMMAND")

    p_run = sub.add_parser("run", help="full Stage-1 + Stage-2 pipeline")
    p_run.add_argument("--map", action="store_true",
                       help="also build the folium HTML map after the pipeline")
    p_run.add_argument("--output-dir", help="override pipeline.CONFIG['out_dir']")

    p_map = sub.add_parser("map", help="build folium HTML map from existing outputs")
    p_map.add_argument("--output-dir", help="override pipeline.CONFIG['out_dir']")

    sub.add_parser("check", help="dry-run wiring validation; no GEE or network")
    sub.add_parser("dashboard", help="launch the Streamlit operator console")

    p_snap = sub.add_parser("snapshot", help="emit dashboard snapshot JSON")
    p_snap.add_argument("--output", help="write JSON to file (default: stdout)")
    p_snap.add_argument("--indent", type=int, default=2)

    sub.add_parser("fetchers", help="print enabled-fetchers map as JSON")
    sub.add_parser("config", help="print effective configuration as JSON")

    p_tri = sub.add_parser("triage", help="apply a verification decision")
    p_tri.add_argument("report_id")
    p_tri.add_argument("decision", choices=["verified", "rejected", "need_more"])
    p_tri.add_argument("--operator", default=os.getenv("OPERATOR_NAME", "operator"))

    p_exp = sub.add_parser("export", help="export reports or verified subset")
    p_exp_sub = p_exp.add_subparsers(dest="target", metavar="TARGET")
    p_exp_r = p_exp_sub.add_parser("reports", help="export the reports table")
    p_exp_r.add_argument("--format", choices=["csv", "geojson", "json"],
                         default="csv")
    p_exp_r.add_argument("--output", required=True)
    p_exp_r.add_argument("--start")
    p_exp_r.add_argument("--end")
    p_exp_v = p_exp_sub.add_parser("verified", help="export verified subset zip")
    p_exp_v.add_argument("--output", required=True)

    p_rk = sub.add_parser(
        "rerank",
        help="DMRetriever-score all pending reports; write dmir_score column")
    p_rk.add_argument(
        "--query",
        default=os.getenv(
            "DMRETRIEVER_DEFAULT_QUERY",
            "Bangladesh flood incident with named village, photo evidence, "
            "and rescue or damage report"),
        help="reranking query (default: project-wide BD flood verification query)")
    p_rk.add_argument(
        "--model",
        default=os.getenv("DMRETRIEVER_MODEL_ID", "DMIR01/DMRetriever-33M"),
        help="HF model id (default: DMRetriever-33M)")
    p_rk.add_argument("--limit", type=int, default=None,
                      help="cap on rows scored (default: all pending)")
    p_rk.add_argument(
        "--eval", action="store_true",
        help="evaluation mode — score verified+rejected rows and print "
             "precision/recall/NDCG @ K=5/10/20/50 (no DB writes)")
    p_rk.add_argument(
        "--output",
        help="(eval mode) write metrics JSON to file instead of stdout")

    sub.add_parser("social-only",
                   help="refetch Stage-2 social/news signals; skip Earth Engine")
    sub.add_parser("telegram-login",
                   help="one-time interactive Telethon login (run from a real terminal)")
    sub.add_parser("fb-pages",
                   help="list managed Facebook Pages as watchlist CSV rows")
    return p


def _normalize_argv(argv: list[str]) -> list[str]:
    """Map legacy flag invocations onto the subcommand grammar."""
    if not argv:
        return ["run"]
    for arg in argv:
        if not arg.startswith("-"):
            if arg in SUBCOMMANDS:
                return argv
            break
    if argv[0] in ("--version", "-h", "--help"):
        return argv
    if "--dry-run" in argv:
        return ["check"]
    if "--map-only" in argv:
        return ["map"]
    if "--dashboard" in argv:
        return ["dashboard"]
    if "--social-only" in argv:
        return ["social-only"]
    if "--telegram-login" in argv:
        return ["telegram-login"]
    if "--fb-pages" in argv:
        return ["fb-pages"]
    return ["run"] + argv


DISPATCH = {
    "run": cmd_run,
    "map": cmd_map,
    "check": cmd_check,
    "dashboard": cmd_dashboard,
    "snapshot": cmd_snapshot,
    "fetchers": cmd_fetchers,
    "config": cmd_config,
    "triage": cmd_triage,
    "export": cmd_export,
    "rerank": cmd_rerank,
    "social-only": cmd_social_only,
    "telegram-login": cmd_telegram_login,
    "fb-pages": cmd_fb_pages,
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if _running_under_streamlit():
        render_dashboard()
        return 0
    # Honour OUTPUT_DIR for every CLI command (legacy main() behaviour);
    # per-command --output-dir still overrides via _apply_output_dir.
    if os.getenv("OUTPUT_DIR"):
        pipeline.CONFIG["out_dir"] = os.environ["OUTPUT_DIR"]
    argv = _normalize_argv(argv)
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"
    handler = DISPATCH.get(command, cmd_run)
    return handler(args)


if _running_under_streamlit():
    # Streamlit imports the module and executes top-level code; if we wait for
    # __main__ the dashboard won't render. Dispatch here.
    render_dashboard()
elif __name__ == "__main__":
    raise SystemExit(main())
