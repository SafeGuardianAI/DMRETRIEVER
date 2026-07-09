#!/usr/bin/env python3
"""
flood_channels_watchlist.py

Channel registry for the discovery -> curation -> streaming workflow, kept out
of code so handles can be added without editing the pipeline. Backed by
``flood_channels_watchlist.csv`` (same directory).

CSV columns:
    platform, handle, page_id, category, region, language, priority,
    discovered_via, added_date, notes

  * platform      — telegram | youtube | facebook | discord | bluesky | mastodon
  * handle        — platform handle (e.g. @some_district_news) or page slug
  * page_id       — numeric Facebook Page ID once resolved (blank otherwise)
  * category      — news_aggregator | news_page | agency | agency_page | ...
  * priority      — 1..5 (5 = highest-trust / always poll)

Comment lines (starting with ``#``) and blank lines are ignored, so the CSV can
carry inline example rows without affecting the loader.

See wiki/concepts/emergency-communication-channels.md for the workflow.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

WATCHLIST_PATH = Path(
    os.getenv("WATCHLIST_PATH", str(Path(__file__).parent / "flood_channels_watchlist.csv"))
)


def load_watchlist(min_priority: int = 1) -> list[dict]:
    """Return channel rows from the watchlist CSV with priority >= *min_priority*."""
    if not WATCHLIST_PATH.exists():
        return []
    with WATCHLIST_PATH.open(encoding="utf-8") as f:
        reader = csv.DictReader(
            line for line in f if line.strip() and not line.lstrip().startswith("#")
        )
        rows: list[dict] = []
        for row in reader:
            try:
                priority = int((row.get("priority") or "0").strip() or 0)
            except ValueError:
                priority = 0
            if priority >= min_priority:
                rows.append(row)
        return rows


def telegram_channels(min_priority: int = 1) -> list[str]:
    """Just the Telegram channel handles.

    Prefers the ``platform`` column; for legacy rows without one, falls back
    to the @-prefix heuristic — excluding ``@user@instance`` Mastodon handles.
    """
    out: list[str] = []
    for r in load_watchlist(min_priority):
        handle = (r.get("handle") or "").strip()
        platform = (r.get("platform") or "").strip().lower()
        if platform == "telegram":
            out.append(handle)
        elif (not platform and handle.startswith("@")
              and "@" not in handle[1:]):
            out.append(handle)
    return out


if __name__ == "__main__":  # smoke test
    wl = load_watchlist()
    print(f"watchlist rows: {len(wl)}  ({WATCHLIST_PATH})")
    print(f"telegram channels: {telegram_channels()}")
