# Bangladesh bottom-up citizen disaster channels

Documentation of the four community-information tiers that produce real-time, bottom-up disaster information in Bangladesh on Facebook and Telegram. These are operationally important for the DMRetriever evaluation taxonomy because they're the dominant evidence sources during Bangladesh flood and cyclone events — and structurally different from the institutional / mainstream news content that most disaster-management retrieval datasets focus on.

## The four-tier taxonomy

See [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md) for the full framework. Summary:

1. **Citizen weather and early-warning communities** — crowdsourced rainfall, wind, water-level observations (pre-event tier).
2. **Youth and volunteer-led response networks** — rescue coordination and ground reports during response phase.
3. **Hyper-local "Helpline" groups** (Facebook) / **student-led coordination channels** (Telegram) — community-internal coordination during active events.
4. **Community-funded relief organisations / OSINT-verified citizen-journalism aggregators** — structured field assessments and pre-geolocated citizen content.

## Platform contrast

| Aspect | Facebook | Telegram |
|---|---|---|
| Lifecycle | Persistent communities (years) | Event-driven; spike during crises |
| Discovery | Pre-curation works | Discovery during event itself (often via Facebook cross-reference) |
| File sharing | Compressed, throttled | Superior — large files, fast |
| Group management at scale | Strained beyond ~50k members | Stable into hundreds of thousands |
| Pinned messages | Limited | Pin-content carries the operational payload |
| API access | Pages only since 2018 | Telethon MTProto full access |
| 2024 floods role | Public mobilisation + community awareness | Rescue-coordination backbone |

## Files

### Sources
- [bd-facebook-citizen-channels-curation.md](../sources/bd-facebook-citizen-channels-curation.md) — Facebook expert curation
- [bd-telegram-disaster-channels-curation.md](../sources/bd-telegram-disaster-channels-curation.md) — Telegram expert curation

### Concept docs
- [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md) — the four-tier framework
- [facebook-search-filter-url-encoding.md](./facebook-search-filter-url-encoding.md) — the JSON-in-Base64-in-URL filter mechanism for no-API search

### Tier-specific docs
- [bwot-citizen-weather.md](./bwot-citizen-weather.md) — Facebook citizen weather networks (BWOT, Weather Aranyer, Weather and Climate of Bangladesh)
- [helpline-groups.md](./helpline-groups.md) — Facebook district Helpline groups
- [relief-foundations.md](./relief-foundations.md) — Facebook community-funded relief foundations + youth volunteer networks
- [telegram-citizen-weather.md](./telegram-citizen-weather.md) — Telegram citizen weather and environmental alerts
- [telegram-student-relief.md](./telegram-student-relief.md) — Telegram student and youth volunteer coordination
- [telegram-osint.md](./telegram-osint.md) — Telegram OSINT and citizen-journalism aggregators

## Why this matters for DMRetriever specifically

Bangladesh-flood retrieval evaluation typically draws on news, ReliefWeb sit-reps, and institutional disaster portals. These four tiers represent **a structurally different evidence corpus** — community-internal, bottom-up, often Bangla-native, with verification heuristics specific to community-content.

For DMRetriever's six-intent taxonomy, this content is most relevant to:

- **Situational queries** (Step 1 "Evaluate" — what is happening, where, how bad) — Helpline groups and OSINT aggregators carry the freshest signal.
- **Verification queries** (Step 5 "Share" / Step 6 "Integrate") — OSINT-channel pre-geolocated content is the highest-quality evidence corpus available.
- **Lessons-learned queries** (Step 7 "Reflect") — relief-foundation post-event field reports document what worked.

Treat these tiers as candidate corpora for difficulty-aware progressive instruction fine-tuning prompts that specifically target the disaster-management retrieval intents (QA, QAdoc, TW, FC, NLI, STS) under Bangla-language conditions.
