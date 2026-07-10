#!/usr/bin/env python3
"""Deliverables compliance check against the Monsoon 2026 package spec.

The client spec (Rubiklab, Monsoon 2026) defines three delivery packages:

    A  Pilot        250 reports (news/Telegram/YouTube), 30 SAR+optical
                    verified cases, triage interface, exposed-population
                    estimates, database + maps + final report.
    B  Standard     500 reports, >=100 with pictures, 100 verified cases,
                    adds curated Facebook pages/groups, dashboard access,
                    mid-season + final reports.  (Matches the client spec.)
    C  Full season  Everything in B, plus VIIRS nighttime-lights outage
                    detection, near-real-time alerting, multimodal search,
                    weighted report counts per flash-flood prediction,
                    custom structured-data extraction, radio-stream
                    transcription, full documentation and handover.

This script reads the same dashboard snapshot the operator console uses
(reports.duckdb / signal stores via app_v3.load_dashboard_snapshot) and
reports progress against the selected package, including a "natural
distribution" sanity check: report volume should follow the flood signal,
not a per-source or per-district quota, so we flag a single source
dominating the corpus or coverage collapsing into a handful of districts.

Usage:
    python scripts/spec_compliance.py --package B
    python scripts/spec_compliance.py --package A --json
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from app_v3 import load_dashboard_snapshot

# Requirement targets per package. `None` means the package does not set a
# numeric target for that metric. `capabilities` are delivery features that
# cannot be counted from the report store; they are listed for the operator
# to confirm manually (each maps to the component that provides it).
PACKAGES: dict[str, dict[str, Any]] = {
    "A": {
        "label": "Pilot (USD 3,500)",
        "reports": 250,
        "with_images": None,
        "verified": 30,
        "sources": ["gdelt", "reliefweb", "rss", "telegram", "youtube"],
        "capabilities": [
            ("Triage interface", "scripts/app_v3.py dashboard / frontend v3"),
            ("SAR + optical verification", "SAR extent containment + Sentinel-2"),
            ("Exposed-population estimates", "GHSL overlay in Stage-1 pipeline"),
            ("Database + maps + final report", "export reports / map subcommands"),
        ],
    },
    "B": {
        "label": "Standard (USD 5,500) — matches client spec",
        "reports": 500,
        "with_images": 100,
        "verified": 100,
        "sources": ["gdelt", "reliefweb", "rss", "telegram", "youtube",
                    "facebook", "bluesky", "mastodon"],
        "capabilities": [
            ("Everything in A", "see package A"),
            ("Curated Facebook pages/groups", "flood_channels_watchlist.csv"),
            ("Dashboard access", "frontend/ v3 console + api/v3.py"),
            ("Mid-season and final reports", "operator deliverable"),
        ],
    },
    "C": {
        "label": "Full season (USD 10,000)",
        "reports": 500,
        "with_images": 100,
        "verified": 100,
        "sources": ["gdelt", "reliefweb", "rss", "telegram", "youtube",
                    "facebook", "bluesky", "mastodon"],
        "capabilities": [
            ("Everything in B", "see package B"),
            ("VIIRS nighttime-lights outage detection", "not yet implemented"),
            ("Near-real-time alerting", "bangladesh_flood_signal_stream.py"),
            ("Multimodal image/video search", "not yet implemented"),
            ("Weighted report counts per flash-flood prediction",
             "pipeline/flood_trigger.py events x report join"),
            ("Custom structured-data extraction", "operator deliverable"),
            ("Radio-stream transcription", "not yet implemented"),
            ("Documentation and handover", "README + docs/"),
        ],
    },
}

# Natural-distribution guards: a single source contributing more than this
# share of the corpus, or fewer than this many districts covered, suggests
# collection is skewed rather than following the flood signal.
MAX_SOURCE_SHARE = 0.60
MIN_DISTRICTS = 10


def evaluate(package: str) -> dict[str, Any]:
    spec = PACKAGES[package]
    snap = load_dashboard_snapshot()

    total = snap.get("reports_total", 0) or 0
    breakdown = snap.get("source_breakdown", {}) or {}
    checks: list[dict[str, Any]] = []

    def add(name: str, current: Any, target: Any, ok: bool | None) -> None:
        checks.append({"requirement": name, "current": current,
                       "target": target, "ok": ok})

    for key, name in (("reports", "Total reports"),
                      ("with_images", "Reports with pictures"),
                      ("verified", "Verified cases")):
        target = spec[key]
        current = snap.get(
            {"reports": "reports_total",
             "with_images": "reports_with_images",
             "verified": "reports_verified"}[key], 0) or 0
        if target is None:
            add(name, current, "—", None)
        else:
            add(name, current, target, current >= target)

    # Natural distribution: dominant-source share.
    if total:
        top_source, top_n = max(breakdown.items(), key=lambda kv: kv[1],
                                default=("n/a", 0))
        share = top_n / total
        add(f"Dominant source share ({top_source})",
            f"{share:.0%}", f"<= {MAX_SOURCE_SHARE:.0%}",
            share <= MAX_SOURCE_SHARE)
    else:
        add("Dominant source share", "no reports", f"<= {MAX_SOURCE_SHARE:.0%}",
            False)

    districts = snap.get("districts_covered", 0) or 0
    add("Districts covered", districts, f">= {MIN_DISTRICTS}",
        districts >= MIN_DISTRICTS)

    # Source coverage: every contracted source lane has ingested something.
    active = {k for k, v in breakdown.items() if v}
    missing = [s for s in spec["sources"] if s not in active]
    add("Contracted sources active",
        f"{len(spec['sources']) - len(missing)}/{len(spec['sources'])}"
        + (f" (missing: {', '.join(missing)})" if missing else ""),
        "all", not missing)

    countable = [c for c in checks if c["ok"] is not None]
    return {
        "package": package,
        "label": spec["label"],
        "checks": checks,
        "capabilities": spec["capabilities"],
        "passed": sum(1 for c in countable if c["ok"]),
        "evaluated": len(countable),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--package", default="B", choices=sorted(PACKAGES),
                    help="delivery package to evaluate against (default B)")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args(argv)

    result = evaluate(args.package)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    print(f"Package {result['package']} — {result['label']}")
    print(f"{result['passed']}/{result['evaluated']} countable checks passing\n")
    width = max(len(c["requirement"]) for c in result["checks"]) + 2
    for c in result["checks"]:
        mark = "·" if c["ok"] is None else ("PASS" if c["ok"] else "FAIL")
        print(f"  {c['requirement']:<{width}} {c['current']!s:>24}"
              f"  target {c['target']!s:<12} {mark}")
    print("\nCapabilities to confirm manually:")
    for name, where in result["capabilities"]:
        print(f"  - {name}  [{where}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
