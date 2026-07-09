# Bangladesh citizen-weather networks (Facebook)

Three Facebook-hosted citizen-science weather communities in Bangladesh whose members post real-time observations of rainfall, wind, water levels, and storm damage. A crowdsourced ground-truth layer complementing official BMD and FFWC forecasts during the early-warning phase (T-72 h to T+0).

## Representative entities

- **Bangladesh Weather Observation Team (BWOT)** — largest. Group + Page. Members from every division post during active weather. Moderators occasionally cross-verify against satellite data. Also operates a [Telegram mirror](./telegram-citizen-weather.md).
- **Weather Aranyer (ওয়েদার অরণ্যের)** — community-driven weather tracking. Local moderators analyse satellite data and verify field reports from members in vulnerable areas.
- **Weather and Climate of Bangladesh (বাংলাদেশ আবহাওয়া ও জলবায়ু)** — public group. Members share localised live videos and photos of weather conditions, flood levels, and cyclone impacts.

## Operational role

Fills tier 1 of the [four-tier taxonomy](./bottom-up-channel-taxonomy.md) — citizen-science early-warning. Distinct from the other three tiers because content predates the event: BWOT members are posting about rising water and intensifying rainfall hours-to-days before commercial media catches up or FFWC publishes a formal warning.

For DMRetriever retrieval-evaluation: useful for **temporal-envelope grounding** — when did first ground reports of unusual rainfall appear, and how did they spread geographically?

## Access

- Web/manual — direct browser access.
- Programmatic — via the [Facebook search filter URL encoding](./facebook-search-filter-url-encoding.md) mechanism.
- Not available via Graph API (Groups restricted since 2018).

## Why high-value for Bangladesh

- Strong penetration. Tens of thousands of BWOT members, sustained by high frequency of monsoon and cyclone events.
- Self-moderates for accuracy — forecasting credibility matters to members.
- Predates institutional warnings by ~12-24 h for sudden-onset events.
- Bangla-language native.

## Caveats

- Forecast quality is uneven post-by-post. Mid-event verification is fine; single-post standalone evidence is not.
- Geographic coverage skews urban — char and remote-haor coverage is sparser than in [Helpline groups](./helpline-groups.md).
- No programmatic API.

## Connects to

- Telegram counterpart: [telegram-citizen-weather.md](./telegram-citizen-weather.md)
- Other tiers: [helpline-groups.md](./helpline-groups.md), [relief-foundations.md](./relief-foundations.md)
- Source: [bd-facebook-citizen-channels-curation.md](../sources/bd-facebook-citizen-channels-curation.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
