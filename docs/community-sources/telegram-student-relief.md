# Bangladesh Telegram student and youth volunteer relief coordination

The class of event-spawned Telegram channels and groups Bangladesh student bodies and youth-volunteer networks use during active disasters for **operational coordination**. Distinct from the [citizen-weather tier](./telegram-citizen-weather.md) (always-on, smaller) and the [OSINT-aggregator tier](./telegram-osint.md) (always-on, observational) — this tier is **transactional**.

During the 2024 floods, Telegram became **the dominant tool** for mobilising rescue teams, tracking available boats, and coordinating medical supplies. Superior file sharing, group management at scale, and pinned-message pattern made it the operational backbone of the volunteer response.

## Representative entities

- **Student-Led Relief Coordination Channels** — affiliated with the Anti-Discrimination Student Movement or regional university representation (Dhaka University, SUST, BUET relief coordinators). Share real-time spreadsheets of stranded people, verified rescue requests, logistics, transport, and medical-supply runs.
- **Red Crescent and Local Volunteer Chats** — district-level volunteer groups. Some private but share public invite links on their Facebook pages during disasters to recruit volunteers and gather ground reports.

## Operational role for DMRetriever

**The highest-throughput rescue-coordination signal** during active Bangladesh flood events — and the hardest to access:

1. **Channels are event-spawned.** Don't exist before the event. Pre-curated watchlist will miss them on first surfacing.
2. **Many are private.** Join links distributed during the event via Facebook or word-of-mouth, not indexed by Telegram search.
3. **Lifecycle is short.** Active for the duration of the event, may go silent or be deleted within weeks afterward.

For verification-target evidence: posts here carry **the most operationally-relevant content** for a flood event — real-time confirmed rescue locations with phone numbers, photos, and named villages.

## Discovery — event-time only

Pre-curation doesn't work. The discovery pattern during a live event:

1. **Monitor Facebook for `t.me/` invite links** — student leaders post invite links on FB pages and in Helpline groups when they spin up a Telegram coordination channel. **Primary entry point.**
2. **Telegram global search** with student-coordination keywords during an active event — "Feni relief coordination", "BUET flood relief", "Anti-Discrimination flood", "[district] উদ্ধার সমন্বয়".
3. **Follow-the-network from initial channels** — once you're in one student-led channel, mentions of and links to sister channels surface within hours.

## Access

- Telethon subscription — once you have a handle or invite link. Read-only is fine; never write back to a coordination channel during an active event.
- Pin-content scraping — pinned messages typically link to live Google Sheets carrying the most operational payload (rescue lists, boat operators, shelter locations). Record pin events specifically.
- **Member-list extraction is off-limits.** Student-led coordination channels include personal phone numbers of volunteers and stranded households.

## Why coordination content beats broadcast content for verification

- Time-pressured and immediate — written during the event, not after.
- Geographically specific — naming village, road, building, often with exact phone contact for verification.
- Author-accountable — volunteer leaders post under real names; volunteer-network reputation is at stake.
- Cross-referencable — a coordination post claiming "5 stranded at [village]" is corroborable against the corresponding Facebook Helpline post, against SAR flood extent, and against relief-foundation field reports.

## Caveats

- **PII is everywhere.** Coordination channels include personal phone numbers. For any externally-shared deliverable, redact systematically. Non-negotiable.
- Information moves fast and not all of it is verified. Cross-reference urgent rescue pleas with multiple sources before treating as confirmed.
- Channels die. Historical access to past-event coordination channels is unreliable.
- Don't pre-curate this tier. Maintain a discovery procedure instead.

## Connects to

- Facebook counterparts: [helpline-groups.md](./helpline-groups.md) (community-internal coordination tier), [relief-foundations.md](./relief-foundations.md) (youth volunteer networks)
- Other Telegram tiers: [telegram-citizen-weather.md](./telegram-citizen-weather.md), [telegram-osint.md](./telegram-osint.md)
- Source: [bd-telegram-disaster-channels-curation.md](../sources/bd-telegram-disaster-channels-curation.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
