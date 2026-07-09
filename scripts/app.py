#!/usr/bin/env python3
"""
app.py — entrypoint for the Bangladesh Flood Signal pipeline.

Thin orchestrator over ``bangladesh_flood_signal_pipeline.py`` that:

  * reports which fetchers are enabled based on environment variables, and
  * supports ``--dry-run`` to validate wiring (imports, config, watchlist,
    keyword module) without touching Earth Engine or any network source.

Run
---
    python app.py            # full Stage-1 (GEE SAR) + Stage-2 (social/news)
    python app.py --dry-run  # validate integration without GEE / network

Configuration (see scripts/APP_INTEGRATION_GUIDE.md §7):

    EE_SERVICE_ACCOUNT / EE_KEY_PATH   Earth Engine auth for the SAR pipeline
    META_SYSTEM_USER_TOKEN             enables the Facebook Pages fetcher
    META_APP_ID / META_APP_SECRET      token debug / app-secret-proof
    TELEGRAM_API_ID / TELEGRAM_API_HASH  (reserved — Telethon streaming)
    BLUESKY_HANDLE / BLUESKY_APP_PASSWORD (reserved — authed Bluesky read)
    WATCHLIST_PATH                     default scripts/flood_channels_watchlist.csv
    OUTPUT_DIR                         overrides CONFIG["out_dir"]
"""

from __future__ import annotations

import os
import sys

import bangladesh_flood_signal_pipeline as pipeline
from flood_channels_watchlist import load_watchlist, telegram_channels
from flood_keywords_bn import ALL


def enabled_fetchers() -> dict[str, bool]:
    """Map each optional fetcher to whether its credentials/config are present."""
    return {
        "reliefweb (UN OCHA)":   True,   # always on — no auth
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
    print("Bangladesh Flood Signal Pipeline")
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
    """Validate the integration without GEE or network calls. Returns exit code."""
    print_banner()
    ok = True

    # Keyword filter must catch Bangla content.
    from app_helpers import is_flood_relevant
    if is_flood_relevant("বন্যা সিলেট 2024") and not is_flood_relevant("hello world"):
        print("  [ok] is_flood_relevant catches Bangla + rejects noise")
    else:
        print("  [FAIL] is_flood_relevant behaving incorrectly")
        ok = False

    # Facebook fetcher must skip gracefully when no token is set.
    if not os.getenv("META_SYSTEM_USER_TOKEN"):
        from app_helpers import fetch_page_posts
        if fetch_page_posts("me", 0, 9_999_999_999) == []:
            print("  [ok] facebook fetcher skips cleanly without a token")
        else:
            print("  [FAIL] facebook fetcher should return [] without a token")
            ok = False

    # CONFIG sanity.
    cfg = pipeline.CONFIG
    if cfg["geometry"][0] == cfg["geometry"][-1]:
        print("  [ok] AOI polygon is closed")
    else:
        print("  [FAIL] AOI polygon is not closed")
        ok = False

    print("=" * 64)
    print("dry-run: PASS" if ok else "dry-run: FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--dry-run" in argv:
        return dry_run()

    # Allow OUTPUT_DIR to override the pipeline's default without editing CONFIG.
    if os.getenv("OUTPUT_DIR"):
        pipeline.CONFIG["out_dir"] = os.environ["OUTPUT_DIR"]

    print_banner()
    pipeline.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
