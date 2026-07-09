# Bangladesh community-funded relief foundations + youth volunteer networks (Facebook)

Structured community-funded relief organisations and youth volunteer networks whose Facebook pages function as hubs for community-input field reports. The verification-grade evidence tier of the [four-tier taxonomy](./bottom-up-channel-taxonomy.md) — posts carry timestamps, named villages, and field photos/videos.

## Representative entities

### Community-funded relief foundations
- **As-Sunnah Foundation** — highly organised field assessments. Updates during disasters provide granular detail about which remote villages received aid and which remain inaccessible.
- **Bidyanondo Foundation** — community-funded; runs orphanages alongside disaster relief. Posts community-need updates (dry food, baby food, clean water).
- **Mastul Foundation** — posts unfiltered video updates from volunteers during rescue operations.

### Youth volunteer networks
- **BDRCS Red Crescent Youth (RCY) district units** — RCY Sylhet, RCY Feni, RCY Cox's Bazar. The local-volunteer arm of BDRCS, much more active than the national page during events.
- **Platform** — medical-volunteer network (medical students and doctors). Coordinates medical camps, posts updates on waterborne disease and medical needs.
- **University-specific emergency response groups** — DU, BUET, SUST student bodies spin up temporary "Flood Relief" pages during disasters. Discovery: `"Flood Relief" + <university name>` during active events.

## Operational role for DMRetriever

Two complementary functions:

1. **During-event volunteer mobilisation** (T+12 h to T+7 d) — youth networks post rapid-mobilisation content and confirmed-needs reports. Field photos make these posts strong candidates for the "with picture" verification target.
2. **Recovery-phase structured field assessments** (T+24 h to T+30 d) — relief foundations post village-level damage and access reports. **Highest-quality evidence corpus** for documenting *what happened where* — supports lessons-learned queries (Step 7 Reflect).

A typical relief-foundation update naming a village + posting field photos + giving a timestamp is one verifiable incident, ready for geospatial cross-reference with SAR flood extent.

## Access

- Web/manual — most are Facebook Pages (not groups), direct browser access works.
- Graph API — Pages accessible via System User token. Page IDs need resolution and caching. Posts include attached photos and videos.
- Web search filter URL — for searching across pages or finding specific dated content, the [filter encoding](./facebook-search-filter-url-encoding.md) complements Graph API.

## Why high-value for verification specifically

These organisations post in a verification-friendly pattern:
- Named villages with district context — translates to clean district + upazila geocode.
- Posted close to the field event (minutes to hours) — timestamps credible.
- Photos/videos with field context — landmarks, water lines, infrastructure visible.
- Organisational reputation stake — donor trust depends on post integrity.

For Bangladesh-flood evaluation specifically: relief-foundation and RCY posts are likely the highest-yield source of verifiable incidents.

## Caveats

- Geographic bias toward where each foundation operates. Coverage isn't uniform across all 64 districts.
- Donor-facing framing. Posts are partly fundraising — keep that in mind when reading severity claims.
- RCY district pages vary in activity level. Some very active, others nearly dormant.
- University emergency-response groups are ephemeral — can't pre-list; must discover during the event.

## Connects to

- Telegram event-time counterpart: [telegram-student-relief.md](./telegram-student-relief.md)
- Other tiers: [bwot-citizen-weather.md](./bwot-citizen-weather.md), [helpline-groups.md](./helpline-groups.md)
- Source: [bd-facebook-citizen-channels-curation.md](../sources/bd-facebook-citizen-channels-curation.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
