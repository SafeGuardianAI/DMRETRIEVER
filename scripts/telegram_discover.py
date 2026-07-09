"""2-step Telegram channel discovery for the flood watchlist.

The Telegram integration is watchlist-driven but the watchlist has no live
rows — discovery is the missing piece (see
docs/community-sources/telegram-student-relief.md). This script uses
Telegram's own global search via MTProto, which is what Telegago proxies
through a Google CSE, but native and programmatic:

Step 1 (discover)
  - contacts.Search       -> channels whose *titles* match seed terms
  - messages.SearchGlobal -> channels *posting* flood content right now

Step 2 (verify + rank)
  - per-candidate history scan over the last --days, counting flood-relevant
    messages (pipeline.keywords.is_flood_relevant)
  - ranked by hits, then subscriber count

Output: ranked CSV + ready-to-paste watchlist rows. Rows are NOT auto-added:
curation stays manual by design (panic-rumour channels, dormant channels and
scam channels all match keywords — see helpline-groups.md caveats).

Session: reuses scripts/bd_flood_telegram.session (shared with the signal
pipeline). First run from a real terminal logs in interactively (phone +
code) and saves it. Non-interactive without a session prints Telegago seed
queries for manual browsing instead.

Usage:
    uv run python scripts/telegram_discover.py
    uv run python scripts/telegram_discover.py --days 30 --max-verify 25
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import re
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for p in (str(_ROOT), str(_HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

# Load API credentials the way sibling scripts do (run_live_week.py).
_SECRETS = _ROOT / ".streamlit" / "secrets.toml"
if _SECRETS.is_file():
    import tomllib

    with open(_SECRETS, "rb") as _fh:
        for _k, _v in tomllib.load(_fh).items():
            if isinstance(_v, str) and _k not in os.environ:
                os.environ[_k] = _v.strip()

from pipeline.keywords import (  # noqa: E402
    CORE,
    CYCLONE,
    FLASH_FLOOD,
    MONSOON,
    RESPONSE,
    is_flood_relevant,
)
from flood_keywords_bn import telegago_seeds  # noqa: E402

# is_flood_relevant counts bare place names as relevant (right for filtering
# posts from curated channels, wrong for *ranking* channels — every BD
# political/viral channel mentions ঢাকা/বাংলাদেশ). Channel ranking uses
# hazard/response terms only.
_HAZARD_TERMS = CORE + MONSOON + CYCLONE + FLASH_FLOOD + RESPONSE + [
    "flood", "flooding", "inundation", "cyclone", "monsoon", "flash flood",
]


def _hazard_hit(text: str) -> bool:
    low = text.lower()
    return any(t in text or t.lower() in low for t in _HAZARD_TERMS)

SESSION = Path(__file__).parent / "bd_flood_telegram"

# Title search casts wider than flood terms: standing channels are named for
# weather/district/news, not for the current disaster.
TITLE_SEEDS = [
    "বন্যা",            # flood
    "আবহাওয়া",         # weather
    "দুর্যোগ",          # disaster
    "ত্রাণ",            # relief
    "Bangladesh weather",
    "Bangladesh flood",
    "সিলেট নিউজ",       # district news pattern
    "ফেনী নিউজ",
    # Known entities from docs/community-sources/ — generic keyword search
    # surfaces spam; named organisations surface their actual channels.
    "BWOT",                                  # BD Weather Observation Team
    "Bangladesh Weather Observation Team",
    "আবহাওয়ার পূর্বাভাস",                   # weather forecast
    "বাংলাদেশ আবহাওয়া",                     # Bangladesh weather
    "FFWC",                                  # Flood Forecasting & Warning Centre
    "বন্যা পূর্বাভাস ও সতর্কীকরণ",           # FFWC Bangla
    "Red Crescent Bangladesh",
    "BDRCS",
]

# Content search targets what channels are posting *now*.
CONTENT_SEEDS = [
    "বন্যা",
    "আকস্মিক বন্যা",
    "পাহাড়ি ঢল",
    "বন্যা পূর্বাভাস",
    "পানিবন্দী",
    "ত্রাণ বিতরণ",      # relief distribution
]


_TME_STOPWORDS = {"share", "addstickers", "addtheme", "proxy", "socks",
                  "iv", "login", "confirm", "giftcode"}


def discover_google(queries: list[str], *, results_per_page: int = 20) -> dict:
    """Telegago's mechanism, programmatic: Google-index search over t.me via
    the Apify SERP scraper (needs Apify auth; see pipeline/sources/_apify.py).

    Telegram's native global search misses Bangla flood channels almost
    entirely (observed: BWOT/FFWC queries returned Russian tourism and
    fantasy channels) — Google's crawl of t.me/s/ preview pages is the
    reliable index for this niche.
    """
    from pipeline.sources._apify import run_actor_sync

    items = run_actor_sync(
        "apify~google-search-scraper",
        {
            "queries": "\n".join(f"site:t.me {q}" for q in queries),
            "resultsPerPage": results_per_page,
            "maxPagesPerQuery": 1,
        },
        timeout=330,
    )
    candidates: dict[str, dict] = {}
    for item in items:
        term = ((item.get("searchQuery") or {}).get("term") or "")
        term = term.replace("site:t.me ", "")
        for r in item.get("organicResults", []) or []:
            m = _TME_RE.search(r.get("url") or "")
            if not m:
                continue
            h = m.group(1)
            if h.startswith(("joinchat/", "+")) or h.lower() in _TME_STOPWORDS:
                continue
            c = candidates.setdefault(h, {
                "username": h,
                "title": (r.get("title") or "").split(" – Telegram")[0][:80],
                "participants": None,
                "via": "google",
                "matched_terms": set(),
                "sample": (r.get("description") or "").replace("\n", " ")[:160],
            })
            c["matched_terms"].add(term)
    return candidates


def _no_session_fallback() -> int:
    print("No Telethon session found (and no terminal to log in from). "
          "Two options:\n")
    print("1. Run this script from a real terminal — it logs in interactively")
    print("   (phone + code, one time) and then discovers:")
    print("     uv run python scripts/telegram_discover.py\n")
    print("2. Manual Telegago browsing — paste these seeds into the Telegago")
    print("   CSE (https://telegago.com or its current mirror):")
    for i, q in enumerate(telegago_seeds()):
        if i >= 15:
            print("   ...")
            break
        print(f"     {q}")
    return 1


def discover(client, *, per_term_limit: int, since: dt.datetime) -> dict:
    """Step 1: global title + content search -> {username: candidate dict}."""
    from telethon import functions, types
    from telethon.errors import FloodWaitError

    candidates: dict[str, dict] = {}

    def _add(chat, via: str, term: str, sample: str = "") -> None:
        username = getattr(chat, "username", None)
        if not username or not getattr(chat, "broadcast", False):
            return  # only public broadcast channels are watchlist material
        c = candidates.setdefault(username, {
            "username": username,
            "title": getattr(chat, "title", "") or "",
            "participants": getattr(chat, "participants_count", None),
            "via": via,
            "matched_terms": set(),
            "sample": "",
        })
        c["matched_terms"].add(term)
        if sample and not c["sample"]:
            c["sample"] = sample.replace("\n", " ")[:160]
        if c["participants"] is None:
            c["participants"] = getattr(chat, "participants_count", None)

    for term in TITLE_SEEDS:
        try:
            res = client(functions.contacts.SearchRequest(
                q=term, limit=per_term_limit))
            for chat in res.chats:
                _add(chat, "title", term)
        except FloodWaitError as e:
            if e.seconds <= 60:
                time.sleep(e.seconds + 1)
            else:
                print(f"  WARN title search {term!r}: FloodWait {e.seconds}s — skipping")
        except Exception as exc:
            print(f"  WARN title search {term!r}: {exc}")
        time.sleep(1.5)  # stay well under MTProto search rate limits

    for term in CONTENT_SEEDS:
        try:
            res = client(functions.messages.SearchGlobalRequest(
                q=term,
                filter=types.InputMessagesFilterEmpty(),
                min_date=since,
                max_date=None,
                offset_rate=0,
                offset_peer=types.InputPeerEmpty(),
                offset_id=0,
                limit=per_term_limit,
            ))
            by_id = {c.id: c for c in res.chats}
            for msg in res.messages:
                peer = getattr(msg, "peer_id", None)
                chan_id = getattr(peer, "channel_id", None)
                chat = by_id.get(chan_id)
                if chat is not None:
                    _add(chat, "content", term, getattr(msg, "message", "") or "")
        except FloodWaitError as e:
            if e.seconds <= 60:
                time.sleep(e.seconds + 1)
            else:
                print(f"  WARN global search {term!r}: FloodWait {e.seconds}s — skipping")
        except Exception as exc:
            print(f"  WARN global search {term!r}: {exc}")
        time.sleep(1.5)

    return candidates


_TME_RE = re.compile(r"(?:https?://)?t\.me/(?:s/)?(joinchat/\S+|\+\S+|[A-Za-z]\w{3,31})")


def verify(client, candidates: dict, *, since: dt.datetime,
           max_verify: int, scan_limit: int = 200) -> list[dict]:
    """Step 2: score candidates by flood-relevant post count in the window.

    Also harvests t.me/<handle> links from flood-relevant posts — per
    docs/community-sources/telegram-student-relief.md, coordination channels
    spread via invite links inside other channels, not via search. Harvested
    handles get one verification hop of their own."""
    # Content-discovered channels first (they're posting now), then by size.
    ordered = sorted(
        candidates.values(),
        key=lambda c: ("content" not in c["via"], -(c["participants"] or 0)),
    )[:max_verify]

    out: list[dict] = []
    seen = {c["username"].lower() for c in ordered}
    harvested: dict[str, str] = {}  # handle -> source channel

    def _scan(c: dict, hop: bool) -> None:
        hits, hazard_hits, total, latest = 0, 0, 0, None
        try:
            for msg in client.iter_messages(c["username"], limit=scan_limit):
                if msg.date < since:
                    break
                total += 1
                text = msg.message or ""
                if not text or not is_flood_relevant(text):
                    continue
                hits += 1
                if _hazard_hit(text):
                    hazard_hits += 1
                    if latest is None:
                        latest = msg.date
                    if not c["sample"]:
                        c["sample"] = text.replace("\n", " ")[:160]
                if not hop:  # one hop only — no transitive crawling
                    for m in _TME_RE.finditer(text):
                        h = m.group(1)
                        if not h.startswith(("joinchat/", "+")) \
                                and h.lower() not in seen:
                            harvested.setdefault(h, c["username"])
        except Exception as exc:
            print(f"  WARN verify @{c['username']}: {exc}")
            return
        if c["participants"] is None:  # Google-discovered: fetch sub count
            try:
                ent = client.get_entity(c["username"])
                c["participants"] = getattr(ent, "participants_count", None)
                if not c["title"]:
                    c["title"] = getattr(ent, "title", "") or ""
            except Exception:
                pass
        out.append({
            **c,
            "matched_terms": ",".join(sorted(c["matched_terms"])),
            "flood_hits": hits,
            "hazard_hits": hazard_hits,
            "posts_in_window": total,
            "latest_hit": latest.isoformat() if latest else None,
        })
        time.sleep(1.0)

    for c in ordered:
        _scan(c, hop=False)

    if harvested:
        print(f"      +{len(harvested)} channel(s) harvested from t.me links")
        for h, src in list(harvested.items())[:max_verify]:
            seen.add(h.lower())
            _scan({
                "username": h,
                "title": "",
                "participants": None,
                "via": f"link@{src}",
                "matched_terms": set(),
                "sample": "",
            }, hop=True)

    out.sort(key=lambda r: (-r["hazard_hits"], -r["flood_hits"],
                            -(r["participants"] or 0)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=14,
                    help="Verification window (default 14).")
    ap.add_argument("--per-term-limit", type=int, default=30)
    ap.add_argument("--max-verify", type=int, default=20,
                    help="Channels to history-scan in step 2.")
    ap.add_argument("--no-google", action="store_true",
                    help="Skip Google-index discovery (Apify SERP scraper).")
    ap.add_argument("--google-queries", type=int, default=15,
                    help="How many Telegago seed queries to run via Google.")
    ap.add_argument("--out", type=Path,
                    default=Path("scripts/outputs"))
    args = ap.parse_args()

    api_id = (os.getenv("TELEGRAM_API_ID") or "").strip()
    api_hash = (os.getenv("TELEGRAM_API_HASH") or "").strip()
    if not (api_id and api_hash):
        raise SystemExit("TELEGRAM_API_ID / TELEGRAM_API_HASH not set.")
    # No session + interactive terminal -> Telethon prompts for phone/code
    # right here and saves the session (shared with the signal pipeline).
    # Non-interactive (cron, CI) -> fall back to printed Telegago seeds.
    if not SESSION.with_suffix(".session").exists():
        if not sys.stdin.isatty():
            return _no_session_fallback()
        print("No session yet — Telegram will prompt for your phone number "
              "and a login code (one time only).")

    from telethon.sync import TelegramClient

    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)
    # Google-index discovery (Telegago mechanism) — primary. Runs before the
    # Telethon session opens; skipped gracefully without an Apify token.
    g_candidates: dict = {}
    if not args.no_google:
        seeds = list(telegago_seeds())[:args.google_queries]
        print(f"[1a/2] Google t.me discovery ({len(seeds)} Telegago seeds via Apify)")
        try:
            g_candidates = discover_google(seeds)
            print(f"      {len(g_candidates)} candidate channel(s) from Google")
        except Exception as exc:
            print(f"  WARN google discovery: {str(exc)[:200]}")

    with TelegramClient(str(SESSION), int(api_id), api_hash) as client:
        print(f"[1b/2] Telegram global discovery ({len(TITLE_SEEDS)} title + "
              f"{len(CONTENT_SEEDS)} content seeds)")
        candidates = discover(client, per_term_limit=args.per_term_limit,
                              since=since)
        for h, c in g_candidates.items():  # MTProto hit wins (has participants)
            candidates.setdefault(h, c)
        print(f"      {len(candidates)} candidate channel(s) total")
        if not candidates:
            return 0
        print(f"[2/2] verifying top {min(args.max_verify, len(candidates))} "
              f"(last {args.days}d history scan)")
        ranked = verify(client, candidates, since=since,
                        max_verify=args.max_verify)

    stamp = dt.date.today().isoformat()
    args.out.mkdir(parents=True, exist_ok=True)
    out_csv = args.out / f"telegram_candidates_{stamp}.csv"
    if ranked:
        with open(out_csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(ranked[0].keys()))
            w.writeheader()
            w.writerows(ranked)
        print(f"\nwrote {out_csv} ({len(ranked)} rows)\n")

    print(f"{'@handle':28s} {'subs':>8s} {'hazard':>6s} {'loose':>5s} "
          f"{'posts':>5s}  title")
    for r in ranked[:15]:
        print(f"@{r['username']:27s} {str(r['participants'] or '?'):>8s} "
              f"{r['hazard_hits']:>6d} {r['flood_hits']:>5d} "
              f"{r['posts_in_window']:>5d}  {r['title'][:40]}")

    active = [r for r in ranked if r["hazard_hits"] >= 3]
    if active:
        print("\nSuggested watchlist rows (curate before pasting into "
              "scripts/flood_channels_watchlist.csv):")
        for r in active[:10]:
            title = r["title"].replace('"', "'")
            print(f'telegram,@{r["username"]},,citizen,national,bn,3,'
                  f'telegram-global-search,{stamp},'
                  f'"{title} — {r["hazard_hits"]} hazard posts/{args.days}d"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
