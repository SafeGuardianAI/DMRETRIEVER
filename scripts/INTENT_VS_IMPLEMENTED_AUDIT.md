# Intended vs. Implemented — APP_INTEGRATION_GUIDE.md Audit

Audited: 2026-06-10. Intent source: `scripts/APP_INTEGRATION_GUIDE.md`.
Implementation evidence: `scripts/app_helpers.py`, `scripts/flood_channels_watchlist.py`,
`scripts/flood_keywords_bn.py`, `scripts/bangladesh_flood_signal_pipeline.py`,
`scripts/app.py`, `app_v2.py`.

Verdict: the guide is substantially implemented — every module it names exists
and is wired. The gaps that matter are two Facebook-token findings (one a
credential-exposure path the guide itself prescribes, one a silent no-op), one
silent data-loss path in watchlist→Page-ID resolution, and a partially
enforced "filter at every ingest site" rule. The guide is also stale in
several places where the implementation moved past it.

---

## Findings that matter

### F1 · HIGH — Meta token rendered into URLs and surfaced in error text

- **Documented intent** (guide §3.2): build the request as
  `url = f"{GRAPH}/{page_id}/posts?{urlencode(params)}"` with `access_token`
  in `params`. The guide itself prescribes this pattern.
- **Implemented reality**: `app_helpers.py:145-156` follows it exactly — the
  System User token is embedded in the URL string. `r.raise_for_status()`
  (`app_helpers.py:172`) raises `HTTPError` whose message includes the full
  URL, and `app_v2.py` (Social tab, FB fetch loop) catches and displays it on
  screen: `st.warning(f"{pid}: {e}")`.
- **Attacker / victim**: anyone with access to logs, proxy records, shared
  screens, or screenshots reads a long-lived Business Manager token with
  Page-level grants. Victim: the Meta asset owner.
- **Fix**: send the token via `headers={"Authorization": f"Bearer {token}"}`,
  pass the remaining params with `requests.get(..., params=params)`, and never
  render exception text containing `r.url` in the UI. Fix the guide too — the
  intent doc is the origin of the flaw.

### F2 · HIGH — Call-time token gating is claimed but not implemented

- **Documented intent** (`app_helpers.py:67-68`, the module's own claim):
  "the pipeline gates the fetcher on os.getenv() at call time as well, so a
  token set after import still enables the aggregate() path."
- **Implemented reality**: `META_SYSTEM_USER_TOKEN` is read **once at import**
  (`app_helpers.py:69`) and `fetch_page_posts` checks that frozen module
  constant (`app_helpers.py:143`). The pipeline's gate
  (`bangladesh_flood_signal_pipeline.py:914`) does check `os.getenv()` at call
  time — so when the token appears after import (e.g. promoted from
  `st.secrets` into the environment mid-session), the gate opens but the
  fetcher unconditionally returns `[]`.
- **Attacker / victim**: no attacker — the victim is the operator, who sees
  "Facebook Pages enabled" in the banner while collecting zero Facebook data,
  silently.
- **Fix**: read `os.getenv("META_SYSTEM_USER_TOKEN")` inside
  `fetch_page_posts` (one line); keep the module constant only as a default.

### F3 · MEDIUM — Page-ID resolution documented as required, implemented as silent skip

- **Documented intent** (guide §6): watchlist handles return "numeric Page IDs
  (which **must be resolved once from handles via the Graph API** and
  cached)."
- **Implemented reality**: `app_helpers.py:203-221`
  (`facebook_page_ids_from_watchlist`) returns only rows whose `page_id`
  column is already populated and **silently skips** the rest. No resolver
  exists anywhere in the repo.
- **Victim**: an operator who curates 30 Facebook pages by handle (the
  documented workflow) gets zero fetches and no warning.
- **Fix**: add a one-shot resolver (`GET /{handle}?fields=id`, write back to
  the CSV) or at minimum log the skipped handles at startup so the gap is
  visible.

### F4 · MEDIUM — "Apply at every ingest call site" is enforced at 2 of 8 sites

- **Documented intent** (guide §1): "Apply at every ingest call site — replace
  ad-hoc `'flood' in text.lower()` checks with `is_flood_relevant(text)`."
- **Implemented reality**: enforced for Facebook (`app_helpers.py:176`) and
  Telegram (`bangladesh_flood_signal_pipeline.py:732-753`, with a documented
  ad-hoc fallback at `:735` when the import fails). NOT post-filtered:
  ReliefWeb, GDELT, Mastodon search, Mastodon tag timelines, Bluesky, YouTube
  and RSS (`bangladesh_flood_signal_pipeline.py:400-810`) rely on query-side
  terms only. Tag timelines and RSS term lists can admit non-flood content.
- **Impact**: precision drift, not a security boundary — downstream cleaning
  cost rises (this is the exact noise problem flagged for the 2nd-pass
  cascade).
- **Fix**: one uniform `is_flood_relevant` post-filter in `aggregate()` before
  dedupe (~3 lines), or amend the guide to document the query-side rationale
  per source.

### F5 · LOW — Retry-on-throttle is one fixed retry, and it blocks the UI

- **Documented intent** (guide §3.3): "Wrap the fetcher with
  retry-on-throttle."
- **Implemented reality**: exactly one retry after a fixed
  `time.sleep(300)` (`app_helpers.py:162-170`), ignoring
  `estimated_time_to_regain_access`. Called from the Streamlit thread in
  `app_v2.py`'s Social tab, a throttle stalls the UI for 5 minutes.
- **Fix**: bounded retry loop honouring the header-provided wait; cap
  synchronous sleeps in interactive contexts (return a "throttled, retry
  after X" marker instead).

### F6 · LOW — Overpass QL interpolation is unescaped (hardening)

- **Implemented reality**: `app_helpers.py:244-247` interpolates key/value
  into Overpass QL unquoted. Today the only callers pass trusted
  `BANGLADESH_FEATURE_PRESETS` constants, so there is no current attacker
  path; if a UI ever feeds user text into `feature_tags`, quotes break or
  reshape the query (read-only public API → low impact).
- **Fix**: reject or escape `"` in key/value at function entry.

---

## Stale documentation (implementation moved past the guide)

Undocumented-but-enforced drift. Harmless today, but it weakens the next
audit — the guide should be refreshed:

1. **Graph API version**: guide pins `v21.0`; code defaults to `v25.0`
   (env-overridable) — `app_helpers.py:72`.
2. **Watchlist schema extended**: guide §2.1 header lacks `platform` and
   `page_id`; the implemented schema has both
   (`flood_channels_watchlist.py:9-17`), and `telegram_channels()` is
   platform-aware with a Mastodon-handle exclusion (`:55-70`) instead of the
   guide's bare `@`-prefix heuristic. The implementation is better; the doc
   is stale.
3. **`fetch_page_posts` gained geo support**: `bbox` parameter + `place` →
   `lat`/`lon` extraction (`app_helpers.py:124-199`). Not in the guide.
4. **Guide §9 "What's NOT in this guide" is now false** on three counts:
   a YouTube fetcher exists (`bangladesh_flood_signal_pipeline.py:619`),
   Telegram backfill exists (`:700`), and a streaming script
   (`bangladesh_flood_signal_stream.py`) is referenced by `app_v2.py`'s
   Social tab.
5. **`overpass_search` signature**: the guide's version declares
   `max_distance_m` but never uses it; the implementation dropped the dead
   parameter (`app_helpers.py:233-235`). Correct call — document it.
6. Cosmetic: guide §5 says default tile layer "OpenStreetMap"; the apps use
   CartoDB positron. No boundary crossed; ignore or align.

---

## Verified compliant (intent = implementation)

- §1 keyword module: `KEYWORD_PATTERN` precompiled from `ALL`
  (`app_helpers.py:51-61`); `flood_keywords_bn.py` exports `ALL`,
  `bilingual_pairs()`, `telegago_seeds()` as the guide promises.
- §2 loader: comment/blank-line skipping, `min_priority` filter,
  `WATCHLIST_PATH` env override (`flood_channels_watchlist.py:31-52`).
- §3 gating: fetcher degrades to `[]` without a token
  (`app_helpers.py:143` — but see F2); header-driven back-off implemented
  with guarded JSON parsing, stricter than the guide
  (`app_helpers.py:88-121`); `THROTTLE_CODES` match (`:77-80`).
- §3.4 prohibitions respected: no Facebook scraping anywhere; no global
  keyword search — only watchlist page edges are queried.
- §4 presets and district bboxes identical to the guide
  (`app_helpers.py:316-346`); proximity filter mirrors Bellingcat
  post-filtering (`:282-310`); Overpass User-Agent sent per OSM policy
  (`:230` — an improvement the guide didn't require).
- §6 plumbing: Facebook wired inside `aggregate()` gated on the env var
  (`bangladesh_flood_signal_pipeline.py:912-927`).
- §7: startup banner lists enabled fetchers (`scripts/app.py:37-66`);
  `OUTPUT_DIR` honoured (`scripts/app.py:110-111`).
- §8: `--dry-run` exists and exercises the checklist's key assertions
  (`scripts/app.py:69-101`).

## Recommended order of fixes

F2 (one line) → F1 (small, plus guide edit) → F3 (resolver or warning) →
F4 (post-filter in aggregate) → F5/F6 as hardening → refresh the guide for
the stale items.
