"""Quick in-place tests for the two Apify-backed sources.

Usage:
    uv run python scripts/test_apify_sources.py twitter
    uv run python scripts/test_apify_sources.py facebook <group_url> [group_url ...]

Deliberately tiny limits — both actors are pay-per-result.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")  # Bengali text vs cp1252 console

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.sources.facebook_groups import fetch_group_posts  # noqa: E402
from pipeline.sources.twitter import search_twitter  # noqa: E402


def _dump(results):
    print(f"{len(results)} results")
    for r in results[:10]:
        when = r.published_at.isoformat() if r.published_at else "?"
        print(f"- [{when}] {r.title[:90]!r}")
        print(f"    {r.url}")
    return results


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "twitter"
    if mode == "twitter":
        # August 2024 Feni floods — known high-signal window.
        _dump(
            search_twitter(
                "(ফেনী OR Feni) (বন্যা OR flood)",
                since=datetime(2024, 8, 20),
                until=datetime(2024, 8, 27),
                limit=15,
            )
        )
    elif mode == "facebook":
        urls = sys.argv[2:]
        _dump(fetch_group_posts(urls, limit_per_group=10))
    else:
        raise SystemExit(f"unknown mode {mode!r}")


if __name__ == "__main__":
    main()
