# Bangladesh Telegram citizen-weather and environmental alert channels

The Telegram-side mirror of the [citizen-science weather network on Facebook](./bwot-citizen-weather.md). Smaller in absolute volume but operationally useful for **push notifications** and **direct chat** — Telegram's notification model delivers a buzz when a weather alert is posted, which Facebook's algorithmic feed doesn't reliably do.

## Representative entities

- **BWOT Telegram (channel + discussion group)** — mirrors critical weather alerts, heavy rainfall warnings, and cyclone path updates from the larger Facebook community. Associated discussion group lets members post local conditions directly.
- **Bangladesh Meteorological & Disaster Info** — typically run by amateur meteorologists or geography students. Aggregates satellite data and local reports, offering simplified breakdowns of complex weather threats.

## Operational role for DMRetriever

Same tier as [Facebook citizen-weather](./bwot-citizen-weather.md) (tier 1 of the [four-tier taxonomy](./bottom-up-channel-taxonomy.md)) with two operational differences:

1. **Push-notification delivery** — for subscribers, Telegram delivers near-real-time alerts; Facebook's feed doesn't.
2. **Always-on category** — unlike the [student-coordination](./telegram-student-relief.md) and [OSINT-aggregator](./telegram-osint.md) tiers, the weather channels are stable across event and peacetime. Pre-curation works here.

For the pipeline: subscribe via Telethon, add to the always-on watchlist. Content overlaps with the Facebook side (BWOT cross-posts), so dedupe at the signal level.

## Access

- Programmatic via Telethon (MTProto client).
- Discovery via Telegago (Google CSE for Telegram). Search bilingual keywords: `BWOT Telegram`, `Bangladesh weather Telegram`, `বাংলাদেশ আবহাওয়া`.
- Public-web fallback — `t.me/<handle>` previews are readable without auth for public channels.

## Why high-value for early warning

- Predates institutional warnings by 12-24 h for sudden-onset events.
- Notification delivery faster than feed-scrolling Facebook for an operator monitoring an active event.
- Cross-platform amplification — when BWOT issues a critical alert, it surfaces on both FB and TG simultaneously, providing a redundancy check.

## Caveats

- Smaller subscriber base than Facebook counterparts.
- Channel rebranding / migration between events is common — re-verify watchlist quarterly.
- Discussion groups vs broadcast channels — Telegram distinguishes these. Both matter — channels carry alerts, groups carry field-condition reports.

## Connects to

- Facebook counterpart: [bwot-citizen-weather.md](./bwot-citizen-weather.md)
- Other Telegram tiers: [telegram-student-relief.md](./telegram-student-relief.md), [telegram-osint.md](./telegram-osint.md)
- Source: [bd-telegram-disaster-channels-curation.md](../sources/bd-telegram-disaster-channels-curation.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
