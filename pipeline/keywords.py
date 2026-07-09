"""
keywords.py — Bengali (Bangla) + English flood vocabulary and bilingual query
builders for the DMRetriever spatiotemporal pipeline.

Ported from the Bangladesh flood research wiki
(FLOOD_BENGLADESH/scripts/flood_keywords_bn.py, companion page
wiki/concepts/bengali-flood-keywords.md). The goal is recall: Bangladeshi news
and social posts routinely mix scripts, so an English-only query like "flood
Feni" silently misses Bangla-only coverage ("বন্যা ফেনী").

Two integration points in pipeline/batch.py use this module:
  * fetch_doc     -> gdelt_bilingual_query()
  * fetch_youtube -> youtube_bilingual_query()

Pure-Python, no network, no third-party deps — safe to import anywhere and to
unit-test in isolation.
"""

from __future__ import annotations

from typing import Iterator, Optional

# ---------------------------------------------------------------------------
# Core flood / water terms
# ---------------------------------------------------------------------------
CORE = [
    "বন্যা",        # bonna — flood (highest-signal single term)
    "প্লাবন",       # plabon — inundation
    "প্লাবিত",      # plabito — inundated
    "জলাবদ্ধতা",    # jalabaddhota — waterlogging
    "পানিবন্দী",    # panibondi — water-trapped, marooned
    "বানভাসি",      # banbhasi — flood-affected (people)
    "পানিতে ভাসা",  # panite bhasa — floating in water
    "ডুবে যাওয়া",  # dube jaowa — submerged / drowning
]

MONSOON = [
    "বর্ষা",          # borsha — monsoon
    "বৃষ্টি",         # brishti — rain
    "ভারী বৃষ্টি",    # bhari brishti — heavy rain
    "মৌসুমি বৃষ্টি",  # mousumi brishti — monsoon rain
    "প্রাক-বর্ষা",    # prak-borsha — pre-monsoon
    "কালবৈশাখী",     # kalboishakhi — nor'wester (pre-monsoon storm)
    "নিম্নচাপ",       # nimnochap — low pressure / depression
]

CYCLONE = [
    "ঘূর্ণিঝড়",      # ghurnijhor — cyclone
    "ঝড়",           # jhor — storm
    "সাইক্লোন",      # cyclone — loanword
    "জলোচ্ছ্বাস",    # jaloccchwas — storm tide / surge
    "জোয়ার",        # joar — tide
    "উপকূলীয়",      # upokulio — coastal
    "বাঁধ ভাঙা",     # badh bhanga — embankment breach
]

FLASH_FLOOD = [
    "আকস্মিক বন্যা",  # akashmik bonna — flash flood
    "পাহাড়ি ঢল",     # paharhi dhal — hill torrent (Sylhet / haor / Meghalaya)
    "হাওর বন্যা",     # haor bonna — haor flood
    "নদীভাঙন",        # nadi bhangon — riverbank erosion
    # NOTE: bare "চর" (char — riverine island) is deliberately excluded: as a
    # substring it matches unrelated words (চরিত্র, চরম, …) and wrecks
    # is_flood_relevant precision. Use "চরাঞ্চল" contexts via place terms.
]

RESPONSE = [
    "বন্যা পূর্বাভাস",  # bonna purbabhash — flood forecast
    "বন্যা সংকেত",      # bonna sanket — flood warning signal
    "দুর্যোগ",          # durjog — disaster
    "দুর্যোগ ব্যবস্থাপনা",  # durjog byabasthapana — disaster management
    "উদ্ধার",           # uddhar — rescue
    "ত্রাণ",            # tran — relief
    "আশ্রয়কেন্দ্র",     # ashroykendro — shelter
    "ক্ষয়ক্ষতি",        # khoykhati — damage / loss
    "ফসল ক্ষতি",        # foshal khoti — crop damage
]

# ---------------------------------------------------------------------------
# Places — (English, Bangla) pairs. English first because batch.py's event.name
# (from gpkg NAME_3) is English and is the lookup key.
# ---------------------------------------------------------------------------
PLACES: list[tuple[str, str]] = [
    ("Bangladesh", "বাংলাদেশ"),
    ("Dhaka", "ঢাকা"),
    ("Chittagong", "চট্টগ্রাম"),
    ("Chattogram", "চট্টগ্রাম"),
    # Northeast haor / flash-flood belt
    ("Sylhet", "সিলেট"),
    ("Sunamganj", "সুনামগঞ্জ"),
    ("Moulvibazar", "মৌলভীবাজার"),
    ("Habiganj", "হবিগঞ্জ"),
    ("Netrokona", "নেত্রকোনা"),
    # Southeast — 2024 August flood epicentre
    ("Feni", "ফেনী"),
    ("Noakhali", "নোয়াখালী"),
    ("Cumilla", "কুমিল্লা"),
    ("Comilla", "কুমিল্লা"),
    ("Brahmanbaria", "ব্রাহ্মণবাড়িয়া"),
    ("Lakshmipur", "লক্ষ্মীপুর"),
    # Coastal
    ("Cox's Bazar", "কক্সবাজার"),
    ("Khulna", "খুলনা"),
    ("Barisal", "বরিশাল"),
    ("Bhola", "ভোলা"),
    ("Bagerhat", "বাগেরহাট"),
    ("Satkhira", "সাতক্ষীরা"),
    # Hill tracts
    ("Khagrachari", "খাগড়াছড়ি"),
    ("Bandarban", "বান্দরবান"),
    ("Rangamati", "রাঙামাটি"),
]

RIVERS: list[tuple[str, str]] = [
    ("Brahmaputra", "ব্রহ্মপুত্র"),
    ("Ganga", "গঙ্গা"),
    ("Padma", "পদ্মা"),
    ("Jamuna", "যমুনা"),
    ("Meghna", "মেঘনা"),
    ("Surma", "সুরমা"),
    ("Kushiyara", "কুশিয়ারা"),
    ("Teesta", "তিস্তা"),
    ("Feni River", "ফেনী নদী"),
]

ENGLISH = [
    "flood", "flooding", "inundation", "monsoon", "cyclone",
    "flash flood", "storm surge", "tidal surge", "embankment breach",
    "rainfall", "heavy rain", "evacuation", "relief", "rescue",
    "Bangladesh", "Bengal",
]

# Deduplicated union of every searchable string (Bangla + English).
ALL = sorted(set(
    CORE + MONSOON + CYCLONE + FLASH_FLOOD + RESPONSE + ENGLISH
    + [bn for _en, bn in PLACES] + [en for en, _bn in PLACES]
    + [bn for _en, bn in RIVERS] + [en for en, _bn in RIVERS]
))

# High-signal Bangla flood terms used to widen text queries without bloating
# them (kept short so GDELT DOC query-length limits aren't hit).
_BN_FLOOD_SEED = ["বন্যা", "প্লাবন", "পাহাড়ি ঢল", "আকস্মিক বন্যা"]

# English -> Bangla lookup for place/river names (case-insensitive).
_EN_TO_BN = {en.lower(): bn for en, bn in PLACES + RIVERS}


def bengali_place(english_name: Optional[str]) -> Optional[str]:
    """Return the Bangla spelling for an English place/river name, or None."""
    if not english_name:
        return None
    return _EN_TO_BN.get(english_name.strip().lower())


def bilingual_pairs() -> Iterator[tuple[str, str]]:
    """Yield (english, bangla) tuples for every place + river."""
    yield from PLACES + RIVERS


def is_flood_relevant(text: Optional[str]) -> bool:
    """True if *text* contains any tracked flood/monsoon term (Bangla or English)."""
    if not text:
        return False
    low = text.lower()
    for term in ALL:
        # Bangla has no case; English compared lower. Substring is enough here.
        if term in text or term.lower() in low:
            return True
    return False


def _quote(term: str) -> str:
    """Quote multi-word terms for query languages that treat space as a separator."""
    return f'"{term}"' if " " in term else term


def gdelt_bilingual_query(base_query: str, place_name: Optional[str] = None) -> str:
    """Build a GDELT DOC 2.0 query that covers both English and Bangla.

    GDELT DOC treats space-separated terms as AND and ``(a OR b)`` as an OR
    group. We produce ``(<flood terms>) (<place terms>)`` so an article must be
    flood-related AND mention the place, in either script.

    With no Bangla mapping for *place_name* (or no place at all) the place group
    is dropped and only the flood OR-group is returned, preserving recall.
    """
    seed = [t for t in (base_query or "").split() if t]
    flood_terms: list[str] = []
    for t in seed + _BN_FLOOD_SEED:
        if t not in flood_terms:
            flood_terms.append(t)
    flood_group = "(" + " OR ".join(_quote(t) for t in flood_terms) + ")"

    bn_place = bengali_place(place_name)
    if place_name and bn_place:
        place_group = f"({_quote(place_name)} OR {_quote(bn_place)})"
        return f"{flood_group} {place_group}"
    if place_name:
        # No Bangla spelling known — still scope to the English place name.
        return f"{flood_group} {_quote(place_name)}"
    return flood_group


def youtube_bilingual_query(base_query: str, place_name: Optional[str] = None) -> str:
    """Build a YouTube search query enriched with Bangla place + flood terms.

    YouTube's ``q`` is fuzzy (no strict AND), so we simply append the Bangla
    place spelling and one high-signal Bangla flood term. This surfaces
    Bangla-titled uploads that an English-only query ranks far down or misses.
    """
    parts = [base_query.strip()] if base_query and base_query.strip() else []
    if place_name:
        parts.append(place_name.strip())
        bn_place = bengali_place(place_name)
        if bn_place:
            parts.append(bn_place)
    parts.append("বন্যা")  # bonna — flood
    # De-duplicate while preserving order.
    seen: set[str] = set()
    out = [p for p in parts if p and not (p in seen or seen.add(p))]
    return " ".join(out)


if __name__ == "__main__":  # smoke test
    print(f"ALL terms: {len(ALL)}")
    print("gdelt(flood, Feni)  :", gdelt_bilingual_query("flood", "Feni"))
    print("gdelt(flood, None)  :", gdelt_bilingual_query("flood"))
    print("gdelt(flood, Nowhere):", gdelt_bilingual_query("flood", "Nowhere"))
    print("youtube(flood, Sylhet):", youtube_bilingual_query("flood", "Sylhet"))
    print("is_flood_relevant('বন্যা সিলেট'):", is_flood_relevant("বন্যা সিলেট"))
    print("is_flood_relevant('hello world'):", is_flood_relevant("hello world"))
