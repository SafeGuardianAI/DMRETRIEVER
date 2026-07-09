# Bangladesh bottom-up citizen disaster channels — four-tier taxonomy

A taxonomy of the four kinds of community structures (across Facebook and Telegram) that produce real-time, bottom-up disaster information in Bangladesh, separate from commercial news media and government bulletins. Each tier fills a different operational role during a flood or cyclone event.

## Why this matters for DMRetriever evaluation

Bangladesh-flood retrieval evaluation typically draws on news, ReliefWeb sit-reps, and institutional disaster portals. These four tiers represent a structurally different evidence corpus — community-internal, bottom-up, often Bangla-native, with verification heuristics specific to community content. The DMRetriever's six search intents (QA, QAdoc, TW, FC, NLI, STS) under Bangla-language disaster conditions need to be evaluated against this kind of corpus, not just against newswire-style content.

## The four tiers

### Tier 1 — Citizen weather & early warning (crowdsourced)

**Function**: pre-event and during-event ground-truth observation. Rainfall, wind speed, water-logging, localised storm damage — posted by individual members as they observe it.

**Operational role**: feeds the **early-warning phase**. Predates institutional warnings by 12-24 h for sudden-onset events.

**Representative entities**:
- Facebook: BWOT, Weather Aranyer (ওয়েদার অরণ্যের), Weather and Climate of Bangladesh.
- Telegram: BWOT Telegram channel + discussion group, Bangladesh Meteorological & Disaster Info.

**Evidence quality**: high — self-moderates for accuracy, BWOT cross-verifies against satellite data.

### Tier 2 — Youth and volunteer-led response networks

**Function**: rescue coordination and raw unedited ground reports during active response.

**Operational role**: **rescue and immediate-relief phase**. Identifies stranded households, coordinates volunteer transport.

**Representative entities**:
- Facebook: BDRCS Red Crescent Youth district units, Platform medical-volunteer network, university-specific emergency response groups (DU, BUET, SUST).
- Telegram: student-led relief coordination channels (Anti-Discrimination Student Movement-affiliated, university-affiliated), district volunteer chats.

**Evidence quality**: very high — institutionally-affiliated volunteers post with accountability.

### Tier 3 — Hyper-local Helpline groups (FB) / event coordination channels (TG)

**Function**: community-internal coordination during active events. Residents posting to neighbours, not audiences.

**Operational role**: **highest-density char-level signal source**. Direct rescue calls, road-submersion updates, network/electricity status reports.

**Representative entities**:
- Facebook: Feni Helpline (ফেনী হেল্পলাইন), Sylhet Helpline (সিলেট হেল্পলাইন), Noakhali Helpline (নোয়াখালী হেল্পলাইন). Pattern generalises to every flood-prone district.
- Telegram: event-spawned student-led coordination channels (see Telegram tier 2 above).

**Evidence quality**: high recall, medium precision — captures content nothing else does, but requires aggressive verification.

### Tier 4 — Community-funded relief / OSINT-verified citizen-journalism

**Function** (Facebook side): structured organisations posting field-level updates from volunteer deployments. Hub function — aggregating community-input reports.

**Function** (Telegram side): independent OSINT channels aggregating raw, unedited mobile-phone footage with pre-publication geolocation verification.

**Operational role**: **verification-grade evidence** — timestamps, named villages, photos/videos with field context. Pre-geolocated content is highest-quality OSINT evidence corpus.

**Representative entities**:
- Facebook: As-Sunnah Foundation, Bidyanondo Foundation, Mastul Foundation.
- Telegram: BD OSINT channels, Siren and similar citizen-journalism aggregators.

**Evidence quality**: highest of the four tiers — organisational/operator reputation depends on accuracy.

## Cross-tier usage pattern across event lifecycle

| Phase | Time | Dominant tier(s) | Evidence type |
|---|---|---|---|
| Pre-event | T-72 h to T-0 | Tier 1 | Rising water, intensifying rainfall reports |
| Active response | T+0 to T+72 h | Tier 3 (FB Helpline + TG coordination) | Rescue calls, infrastructure status |
| Stabilisation | T+24 h to T+7 d | Tier 4 + Tier 2 | Field assessments, mobilisation reports |
| Recovery | T+7 d onward | Tier 4 | Village-level damage and access reports |

## Platform-specific behaviour

| | Facebook | Telegram |
|---|---|---|
| Lifecycle | Persistent (years) | Event-driven (spike during crises) |
| Discovery | Pre-curation works for all tiers | Tier 2/3 require event-time discovery via FB cross-reference |
| File sharing | Compressed, throttled | Superior — large files, fast |
| Pin convention | Limited | Pin-content carries operational payload |
| API access | Pages only (Graph API) | Telethon MTProto full access |
| Group access | Web/manual or search-filter URL only | Telethon join |

## Verification heuristics (apply to all four tiers)

- **Timestamps + landmarks.** Old photos from prior years are frequently reshared.
- **Comment section often beats the post.** Local residents correct inaccuracies and update conditions.
- **Phone numbers attached to a post** are higher-credibility signal (rumours don't attach phone numbers).
- **Cross-reference with SAR flood extent.** Coordinate-naming claims should be cross-checked against the corresponding-date SAR-detected flood polygon.
- **Cross-reference between Facebook and Telegram.** A rescue call surfacing in both an FB Helpline group and a TG coordination channel is higher-confidence than one in either alone.

## Connects to

- Facebook source: [bd-facebook-citizen-channels-curation.md](../sources/bd-facebook-citizen-channels-curation.md)
- Telegram source: [bd-telegram-disaster-channels-curation.md](../sources/bd-telegram-disaster-channels-curation.md)
- Facebook tier docs: [bwot-citizen-weather.md](./bwot-citizen-weather.md), [helpline-groups.md](./helpline-groups.md), [relief-foundations.md](./relief-foundations.md)
- Telegram tier docs: [telegram-citizen-weather.md](./telegram-citizen-weather.md), [telegram-student-relief.md](./telegram-student-relief.md), [telegram-osint.md](./telegram-osint.md)
- Technique: [facebook-search-filter-url-encoding.md](./facebook-search-filter-url-encoding.md)
