# Bangladesh Facebook citizen-disaster channels — expert curation (June 2026)

Expert practitioner curation. Catalogues four operational tiers of Facebook-based bottom-up disaster information sources in Bangladesh.

## Why this matters

Closes the **char-level recall gap** in disaster-management retrieval. Bangladesh's bottom-up disaster information lives primarily in **community groups** (Helpline pages, citizen-weather networks), which the Graph API has not exposed since the 2018 Groups API deprecation. This source documents which specific groups/pages carry the highest-density bottom-up flood reporting, the operational role of each tier during an event, and how to filter and verify content under panic-rumour conditions typical during active disasters.

## Four categories — summary

1. **Citizen weather & early-warning** (crowdsourced) — Bangladesh Weather Observation Team (BWOT), Weather Aranyer, Weather and Climate of Bangladesh. Pre-event and during-event ground-truth observations. See [bwot-citizen-weather.md](../community-sources/bwot-citizen-weather.md).

2. **Youth and volunteer-led response networks** — BDRCS Red Crescent Youth district units (Sylhet, Feni, Cox's Bazar), Platform medical-volunteer network, university-specific emergency response groups (DU, BUET, SUST). See [relief-foundations.md](../community-sources/relief-foundations.md).

3. **Hyper-local Helpline groups** — Feni Helpline (ফেনী হেল্পলাইন), Sylhet Helpline (সিলেট হেল্পলাইন), Noakhali Helpline (নোয়াখালী হেল্পলাইন). The **highest-density char-level signal source on Facebook**. See [helpline-groups.md](../community-sources/helpline-groups.md).

4. **Community-funded relief organisations** — As-Sunnah Foundation, Bidyanondo Foundation, Mastul Foundation. Verification-grade field evidence. See [relief-foundations.md](../community-sources/relief-foundations.md).

## Verification heuristics

- **Check timestamps and landmarks.** Old photos and videos from previous years are frequently reshared during disasters.
- **Mine the comment section.** Local residents correct inaccuracies, update water levels in real time, and confirm whether rescue teams have reached the location. Comments often carry more usable signal than original posts.
- **Use Facebook's web search filters** via the [facebook-search-filter-url-encoding.md](../community-sources/facebook-search-filter-url-encoding.md) mechanism to bypass engagement-based ranking.

## Caveats

- Group access is read-only via web/manual or via the search filter URL encoding mechanism — Graph API does not expose group content.
- Panic-induced rumour rates are high during active events. Verification heuristics are not optional.
- Group lifecycles are unstable — some Helpline groups go dormant between events.
- Bangla-script handles (ফেনী হেল্পলাইন etc.) are the natural search keys.

## Connects to

- Taxonomy: [bottom-up-channel-taxonomy.md](../community-sources/bottom-up-channel-taxonomy.md)
- Telegram counterpart: [bd-telegram-disaster-channels-curation.md](./bd-telegram-disaster-channels-curation.md)
- Tier docs: [bwot-citizen-weather.md](../community-sources/bwot-citizen-weather.md), [helpline-groups.md](../community-sources/helpline-groups.md), [relief-foundations.md](../community-sources/relief-foundations.md)
- Technique: [facebook-search-filter-url-encoding.md](../community-sources/facebook-search-filter-url-encoding.md)
