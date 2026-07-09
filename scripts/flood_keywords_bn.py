"""
flood_keywords_bn.py — compatibility shim over pipeline/keywords.py.

The canonical Bengali/English flood vocabulary now lives in
pipeline/keywords.py (single source of truth for both the batch pipeline and
the live signal pipeline). This module preserves the original scripts-side
API so existing importers keep working unchanged:

    app_helpers.py            from flood_keywords_bn import ALL
    app_v2.py                 from flood_keywords_bn import ALL as BN_KEYWORDS
    api/v3.py                 from flood_keywords_bn import PLACES

Order convention difference, preserved here: this module's PLACES / RIVERS
pairs are (bangla, english); pipeline.keywords stores (english, bangla).

Behaviour change vs the pre-shim copy: bare "চর" (char) was dropped from
FLASH_FLOOD/ALL — as a substring it matched unrelated words (চরিত্র, চরম)
and inflated is_flood_relevant false positives.
"""

from __future__ import annotations

import sys
from pathlib import Path

# scripts/ is imported both as a working directory and via sys.path pokes from
# api/ — make the repo root importable regardless.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from pipeline.keywords import (  # noqa: E402
    ALL,
    CORE,
    CYCLONE,
    ENGLISH,
    FLASH_FLOOD,
    MONSOON,
    RESPONSE,
)
from pipeline.keywords import PLACES as _PLACES_EN_BN  # noqa: E402
from pipeline.keywords import RIVERS as _RIVERS_EN_BN  # noqa: E402

# Original scripts-side order: (bangla, english).
PLACES = [(bn, en) for en, bn in _PLACES_EN_BN]
RIVERS = [(bn, en) for en, bn in _RIVERS_EN_BN]


def bilingual_pairs():
    """Yield (bangla, english) tuples for every place + river pair."""
    for bn, en in PLACES + RIVERS:
        yield bn, en


def telegago_seeds():
    """Yield pre-baked Telegago seed queries (Google CSE over public Telegram).

    Combines a high-signal Bangla term with an English location or English
    qualifier — maximises recall against channels that mix scripts.
    """
    high_signal_bn = ["বন্যা", "পাহাড়ি ঢল", "আকস্মিক বন্যা",
                      "ঘূর্ণিঝড়", "জলোচ্ছ্বাস",
                      "বন্যা পূর্বাভাস", "কালবৈশাখী", "বানভাসি"]
    for term in high_signal_bn:
        yield f'"{term}" বাংলাদেশ'
    for term in ["বন্যা", "পাহাড়ি ঢল", "আকস্মিক বন্যা", "ঘূর্ণিঝড়"]:
        for en in ["Sylhet", "Sunamganj", "Feni", "Noakhali", "Khulna",
                   "Dhaka", "Chittagong"]:
            yield f'"{term}" {en}'
    for term in ["flood Bangladesh", "Sylhet flood", "Feni flood",
                 "cyclone Bangladesh", "monsoon Bangladesh",
                 "flash flood haor"]:
        yield term


if __name__ == "__main__":
    print(f"Total unique keywords: {len(ALL)} (canonical: pipeline/keywords.py)")
    for name, lst in [("CORE", CORE), ("MONSOON", MONSOON), ("CYCLONE", CYCLONE),
                      ("FLASH_FLOOD", FLASH_FLOOD), ("RESPONSE", RESPONSE),
                      ("PLACES", PLACES), ("RIVERS", RIVERS)]:
        print(f"{name:12s} {len(lst)}")
