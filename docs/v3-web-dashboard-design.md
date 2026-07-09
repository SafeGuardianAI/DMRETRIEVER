# v3 Web Dashboard — Design

Web (React + FastAPI) redesign of the `scripts/app_v3.py` Streamlit operator
console. Same data, same features — reorganized around how an operator's
attention actually works and how the pipeline actually flows, instead of a
grid of disconnected cards.

Companion code: `frontend/` (React 18 + Vite + TS, "UAP Intel" design system)
and `api/main.py` (FastAPI). This design extends that stack rather than adding
a third front-end.

---

## 1. Cognitive load processes that constrain this design

### Attention

| Process | What it means here |
|---|---|
| **Selective attention** | The operator can deeply process ~1 thing at a time. The dashboard must make the *right* thing pop — the one report that needs a decision — not 9 equally-loud panels. |
| **Attentional capture (bottom-up)** | Motion, color onset, and flashing grab attention involuntarily. These are a *budget*: spend them only on state changes that demand action (new high-priority report, source gone stale, event-state escalation). Anything that animates constantly trains the operator to ignore animation. |
| **Goal-driven attention (top-down)** | Operators arrive with a task ("triage the queue", "is Feni flooding?"). Layout must match task order, so attention flows down the page in the same order the work happens. |
| **Divided attention / task switching** | Every panel-to-panel hop that requires re-finding context (which district was I looking at?) is a switch cost. Cure: one shared selection (event window + district + source + state) that every panel obeys — context travels with the operator. |
| **Sustained attention / vigilance decrement** | Monitoring duty degrades after ~20–30 min; rare signals get missed. The dashboard must not rely on the operator *noticing* — staleness and escalations must change state visibly and persist until acknowledged. |
| **Change blindness** | Changes that happen during a refresh/rerun are invisible (the Streamlit full-rerun model is a change-blindness machine). The web app must animate deltas in place (count tickers, new rows sliding in) so change itself is the signal. |
| **Inattentional blindness** | A pin sitting *outside* the SAR flood polygon is the most diagnostic fact on the map, but invisible if the operator is looking at the queue. Surface it as a computed flag ("outside SAR extent") on the triage card instead of hoping it gets seen. |

### Perception

| Process | What it means here |
|---|---|
| **Pre-attentive processing** | Color hue, size, and orientation are read in <250 ms without scanning. Reserve **hue for exactly one variable** — verification state (pending / verified / rejected / need-more) — everywhere: map pins, queue cards, KPI fills, export rows. One encoding, learned once. |
| **Gestalt: proximity & common region** | Things that are about the same report must sit together. The current app separates "SAR cross-check" (a caption), the map (another panel), and the verify buttons (a third place). Group them in one card region. |
| **Gestalt: connectedness & continuity** | The pipeline is a flow (sources → store → triage → verified → export). Drawing it *as* a flow — one connected lane with counts moving left to right — makes the architecture perceivable instead of inferable. |
| **Visual hierarchy / figure-ground** | Dark console background (already the frontend's design language) makes saturated data figures pop; chrome stays low-contrast. Size = importance: map largest, then queue, then everything else. |
| **Working-memory limit (~4 chunks)** | The header must answer the standing question ("how bad is it right now?") in ≤4 chunks: event state, reports today, % verified, freshest-source status. Everything else is on-demand. |
| **Recognition over recall** | District names rendered EN + বাংলা (recognition for bilingual operators); source names with platform icons; relative timestamps ("4 min ago") not raw ISO. |
| **Proximity-compatibility principle** | Information that must be *compared* must be *adjacent*: report photo next to SAR extent at that location, not in separate panels. |

### Resulting load rules

- **Intrinsic load** (the actual judgment: "is this report a real flood?") gets all the operator's capacity.
- **Extraneous load** (finding things, re-orienting, decoding) is engineered out: one selection model, one color code, task-ordered layout.
- **Germane load** (building a mental model of the pipeline) is supported once, by the signal-flow strip, then stays out of the way.

---

## 2. The disconnection problem in `app_v3.py`

Today's dashboard is honest but *atomized*: KPI strip, map, source bar-chart,
triage queue, activity feed, freshness footer — six islands that don't talk.
Concretely:

- Clicking a map pin doesn't open its triage card; triaging a card doesn't
  move its pin.
- The source-mix chart, freshness footer, and watchlist are three views of the
  same thing (the ingest lanes) shown in three unrelated places.
- "SAR cross-check: pending" is a static caption; the SAR extent that would
  answer it is on screen, in a different panel, unlinked.
- KPIs are dead ends — "Districts represented 12/64" can't be clicked to see
  *which 52 are missing*.
- Setup state (no watchlist rows, no Telegram session, no Meta token) appears
  as prose notices disconnected from the lanes they disable.

The fix is not more panels — it's **one report store, one selection, three
task zones**.

---

## 3. Information architecture: organize by pipeline, navigate by task

### The pipeline is the page

```
INGEST ───────────► STORE ───────► LOCATE ─────► TRIAGE ──────► VERIFY ─────► PUBLISH
sources & watchlist  dedup          district      human pass     SAR cross-    CSV/GeoJSON/
freshness, auth      counts         inference     queue          check         BibTeX export
```

Every UI region maps to a pipeline stage, and counts flow visibly between
them. An operator who has never read the code can reconstruct the
architecture from the page — that's germane load done once, by the layout.

### One shared selection (the connective tissue)

A single client-side store (URL-synced):

```ts
selection = {
  window:   { from, to },          // time window (default: last 7 d)
  district: string | null,         // null = all Bangladesh
  source:   string | null,         // platform filter
  state:    'pending'|'verified'|'rejected'|'need_more'|null,
}
```

**Every** panel is a pure view over `reports.filter(selection)`. Clicking
anything that names a district/source/state *sets the selection* rather than
opening something new: click the Sylhet polygon → queue, KPIs, flow strip,
activity feed all re-filter to Sylhet. Click the "verified" KPI → map shows
only green pins. Breadcrumb chips under the header show active filters with
one-click clear — selection state stays visible, never memorized
(recognition over recall; kills the divided-attention switch cost).

---

## 4. Layout (desktop-first, single scrollable page like the existing frontend)

```
┌─────────────────────────────────────────────────────────────────────────┐
│ TOP BAR   BD Flood Incident Monitor   [● ACTIVE EVENT]  window ▾  ⟳ live │  zone 0
├─────────────────────────────────────────────────────────────────────────┤
│ SIGNAL FLOW STRIP                                                        │  zone 1
│  YouTube 41 ─┐                                                           │
│  Bluesky 120 ─┤→ store 312 → located 247 → pending 38 → verified 71 → ⬇ │
│  Telegram ⚠ ──┤   (dedup -9%)   (79%)        ▂▃▅ live     export        │
│  Facebook ✗ ──┘                                                          │
├──────────────────────────────────────────────┬──────────────────────────┤
│ MAP  (largest element, the hub)              │ TRIAGE QUEUE             │  zone 2
│  · boundary level: division/district/upazila │  ┌ card ───────────────┐ │
│  · SAR flood extent (blue fill)              │  │ photo │ mini-map    │ │
│  · report pins colored by state              │  │       │ SAR overlay │ │
│  · district choropleth = report density      │  │ text (BN/EN) · src  │ │
│  · click polygon → filter; click pin → card  │  │ ⚑ outside SAR extent│ │
│                                              │  │ [✓ Y] [✗ N] [? M]   │ │
│  KPI chips overlaid on map corner:           │  └─────────────────────┘ │
│  Reports 312/500 · Img 64/100 ·              │  keyboard: Y/N/M, J/K    │
│  Verified 71/100 · Districts 12/64           │  to move — eyes never    │
│  (each chip clickable = filter)              │  leave the card          │
├──────────────────────────────────────────────┴──────────────────────────┤
│ ACTIVITY & EVIDENCE  (tabs: Recent activity · By source · Run history)   │  zone 3
├─────────────────────────────────────────────────────────────────────────┤
│ FOOTER   REB: approved · Export CSV/GeoJSON/BibTeX · missing-data (3)    │  zone 4
└─────────────────────────────────────────────────────────────────────────┘
```

### Zone 0 — Top bar (the ≤4-chunk answer)

Event-state badge (steady / watching / active / post-event — the only
saturated element when steady), time-window picker, live-stream indicator
(SSE connected/disconnected). Answers "how bad, how fresh" pre-attentively.

### Zone 1 — Signal flow strip (replaces source-mix chart + freshness footer + setup notices)

One horizontal flow: each ingest lane shows platform icon, count in window,
freshness dot (green/amber/red by the existing `FRESHNESS_WARNINGS`
thresholds), and **setup state in place**:

- Telegram lane with creds but no session → `⚠ login required` chip,
  click = copy `python scripts/app_v3.py --telegram-login`.
- Facebook lane without token → `✗ not configured`, click = the exact
  env-var instruction.
- Empty watchlist → the lane itself says `0 channels watched — add rows`,
  linking the CSV path.

This merges three of app_v3's islands into one Gestalt-connected figure and
puts the fix *where the gap is perceived*. Lane click filters the page to
that source.

### Zone 2 — Map + Triage (the working zone, side by side because they're one task)

**Map is the hub.** Pins = reports, hue = verification state (the one
pre-attentive code), halo pulse *once* on arrival (attentional-capture
budget). District choropleth shades by report density so coverage gaps
(KPI 4) are visible as pale polygons, not just a number. SAR extent under
everything. Bilingual tooltips (EN + BN). Boundary-level radio kept from
app_v3 (divisions/districts/upazilas from `build_admin_geojson.py`).

**Triage queue obeys the selection** and the proximity-compatibility rule:
each card co-locates everything one judgment needs —

- media thumbnail **next to** a 150 px mini-map of the report location over
  the SAR extent (the comparison that was impossible in app_v3),
- a *computed* SAR flag: `inside extent` / `outside extent` / `no extent
  data` — inattentional-blindness insurance; the geometry test runs in the
  API, not in the operator's head,
- snippet (original script + transliteration toggle), source chip, age,
- Y/N/M actions, keyboard-driven (Y/N/M decide, J/K navigate) so triage is a
  sustained-attention flow with zero mouse re-acquisition.

Pin click ⇄ card: clicking a pin scrolls/highlights its card; deciding a card
recolors its pin *in place* (no full refresh — change blindness countermeasure).
Decisions persist via the existing `triage_decisions.json` contract and
optimistically update the store.

KPI chips (the 500/100/100/64 targets) live as overlay chips on the map
corner instead of a separate strip — each is a clickable filter, e.g.
"Districts 12/64" filters the choropleth to highlight the 52 empty districts.
KPIs become *entry points into work*, not dead-end gauges.

### Zone 3 — Activity & evidence (progressive disclosure)

Tabbed, below the fold by design — sustained-attention material, not
first-glance material: recent-activity feed (live-appending), per-source
tables (reusing `DataTable.tsx`), pipeline run history. New rows slide in
rather than appearing on refresh.

### Zone 4 — Footer

REB compliance badge (same state machine: approved / amendment_pending /
expired / unknown), export buttons (CSV now; GeoJSON and BibTeX per the v3
spec's publication-aware principle — export respects the current selection,
so "export verified Feni reports" is just filter + click), and the
missing-data expander (honesty principle kept verbatim: every absent file is
named, never silently zeroed).

---

## 5. Feature parity checklist (everything in `app_v3.py` mapped)

| app_v3.py feature | Web v3 home |
|---|---|
| KPI strip w/ targets 500/100/100/64 + 24h delta | Map-corner KPI chips, clickable filters |
| Bangladesh map, 3 boundary levels, bilingual tooltips | Zone 2 map (MapLibre), same GeoJSONs |
| SAR flood extent overlay (+ simplification cap) | Map layer; API serves pre-simplified topo/geojson |
| Incident pins w/ district inference + jitter | Pins from API-side `_infer_district` port; clustering at low zoom instead of jitter |
| Source-mix panel | Signal-flow strip lanes |
| Triage queue, 8 cards, Y/N/M, `triage_decisions.json` | Zone 2 queue (virtualized, not capped at 8), same persistence file |
| SAR cross-check caption | Computed inside/outside-extent flag + mini-map per card |
| Recent activity feed | Zone 3 tab, live SSE appends |
| Pipeline freshness + warn thresholds | Freshness dots on flow-strip lanes (same `FRESHNESS_WARNINGS`) |
| Event-state badge | Top bar |
| REB compliance badge | Footer |
| CSV export | Footer, selection-aware; + GeoJSON/BibTeX |
| Missing-data expander | Footer expander, same wording |
| Graceful degradation (no duckdb → JSON stores) | API replicates `load_dashboard_snapshot()` fallback chain |
| Setup notices (fb-pages, telegram-login, watchlist) | In-lane setup chips on the flow strip |
| CLI modes (`--map`, `--social-only`, `--dry-run`, …) | Stay in `app_v3.py` — the web app is a reader/triager, the CLI remains the orchestrator |

---

## 6. Pipeline-perspective architecture (no new datastore)

```
scripts/ pipeline (unchanged writers)            api/ (FastAPI, extend main.py)         frontend/
  social_signals.json  ─┐                          GET  /api/v3/snapshot                   React store
  stream_signals.jsonl ─┼─► ReportStore (one        GET  /api/v3/reports?<selection>       (URL-synced
  triage_decisions.json ┘   read-merge-dedup        POST /api/v3/triage {id,state}          selection)
  flood_extent.geojson      module, ports           GET  /api/v3/geo/{layer}                │
  bd-*.geojson              _load_signals +         GET  /api/v3/flow      (lane counts     ▼
  *_lastrun.txt             _infer_district +            + freshness + setup state)     all panels =
  reports.duckdb (opt.)     _signal_report_id)      GET  /api/v3/stream    (SSE)        f(reports, selection)
```

- **One ReportStore module** in `api/` is the single place that merges
  stream + batch + duckdb and applies triage decisions — the same precedence
  rules `app_v3.py` already implements (`_load_signals`,
  `load_dashboard_snapshot`). Both front-ends stay consistent because the
  Streamlit app already reads these exact files.
- **SAR containment** (`inside/outside extent`) computed server-side with
  shapely against the simplified extent; cached per report id.
- **SSE** (`/api/v3/stream`) tails `stream_signals.jsonl` so new reports
  arrive as events — this is what makes the change-blindness countermeasures
  (in-place pin onset, ticking counts) possible at all.
- Triage POST writes `triage_decisions.json` via the same schema, so
  decisions made on the web are visible in Streamlit and vice versa.

---

## 7. Interaction rules (the cognitive contract, enforceable in review)

1. **Hue means verification state. Nothing else gets a state hue.**
   Freshness uses dot saturation, density uses lightness.
2. **Motion budget:** exactly three animated events — new report onset
   (single pulse), source going stale (dot transition), event-state change
   (badge swap). Nothing loops.
3. **Every count is a filter.** If a number names a subset, clicking it
   selects that subset.
4. **No comparison across panels.** If two facts must be compared to decide
   (photo ↔ SAR, pin ↔ extent), they are rendered adjacent in one card.
5. **Nothing important changes silently.** Deltas animate in place;
   full-page refreshes are never the update mechanism.
6. **Missing ≠ zero.** Absent files/lanes render as explicit "missing /
   not configured / never ran" states with the fix attached.
7. **Selection is in the URL.** Reload, share, or open in Streamlit-parallel
   without losing context.

---

## 8. Build order (each step ships something usable)

1. **API:** ReportStore module + `/snapshot`, `/reports`, `/geo`, `/triage`
   (ports of the four `app_v3.py` accessors). Verify parity with
   `--dry-run`'s snapshot expectations.
2. **Zone 2:** map + selection store + pin/queue linkage + keyboard triage.
   (This alone beats the whole Streamlit page for the core task.)
3. **Zone 1:** flow strip with freshness + setup chips.
4. SSE live stream + motion-budget animations.
5. Zone 3 tabs (reuse `DataTable.tsx`), footer exports (GeoJSON/BibTeX),
   SAR containment flag.
