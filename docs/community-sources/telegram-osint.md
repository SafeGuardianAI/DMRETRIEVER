# Bangladesh Telegram OSINT and citizen-journalism channels

A class of independent Telegram channels that aggregate raw, unedited mobile-phone footage and text updates sent directly by citizens on the ground in Bangladesh, often with **pre-publication geolocation verification**. Operate outside the institutional news mainstream and outside the volunteer-coordination layer.

For OSINT and retrospective verification: this tier is **the highest-quality citizen-video corpus** for Bangladesh disasters — better than YouTube vlogs (creator framing) and better than raw Helpline-group videos (no verification context).

## Representative entities

- **BD OSINT / Citizen Journalism Channels** — independent OSINT channels in Bangladesh tracking natural disasters, fires, infrastructure failures, political unrest. **Verify geolocations of citizen-submitted videos** before publishing. The geolocation step distinguishes this tier from generic news aggregation.
- **Siren** and similar independent youth-run news aggregators — post raw clips of river erosion, rising water levels, and local protests over relief distribution.

## Operational role for DMRetriever

For verification-target evidence this tier is **disproportionately valuable**:

1. **Pre-geolocated citizen video.** Posts arrive with geolocation already verified by channel operators. Closest thing to ground-truth-labelled training data the pipeline can find for evaluation corpus construction.
2. **Raw, unedited content.** No mainstream-media editorial framing. Captures incidents mainstream press skips (river erosion, char-level damage, relief-distribution complaints).
3. **OSINT-trained operators.** Channel admins apply the same verification heuristics the retrieval system needs to apply — landmark matching, timestamp consistency, cross-reference. Work has already been done.
4. **Bilingual operation.** Most aggregators in Bangla with selective English summaries — accessible to both research audiences.

## Access

- Telethon subscription — once you have channel handles. These are typically public broadcast channels (not groups), so member-list issues don't apply.
- Discovery — easier than the [student-coordination tier](./telegram-student-relief.md) because OSINT channels are stable across events and self-promote on Facebook and X. Telegago search: "Bangladesh OSINT", "BD news aggregator", "বাংলাদেশ OSINT".
- Pre-curation works — OSINT channels are reliable always-on subscriptions.

## Why geolocation-verified citizen video is the killer feature

Verification work breaks into two parts: (a) confirm the incident occurred at a specific location, and (b) confirm the location was flooded. The pipeline handles (b) via SAR flood extent cross-reference. Part (a) is hard for citizen content — most posts don't carry coordinates.

**OSINT-channel posts arrive with (a) already solved.** Operators have matched landmarks against OSM, cross-referenced against other media of the same scene, and confirmed the location. Verification cost collapses — feed the channel's geolocated coordinate into the SAR cross-check and you're done.

## Verification cautions

Even though these channels do verification work, volunteer-operated channels vary in quality:

- Channel reputation varies. Some BD OSINT channels are highly rigorous (Bellingcat-style methodology); others publish weakly-verified content under an OSINT framing. Maintain per-channel quality ratings.
- The geolocation is verified; the *event description* in the caption is the submitter's framing, not the operator's.
- Geopolitical sensitivity. Some channels also cover political unrest. For a flood-focused use case, category-filter the content.

## Caveats

- Smaller volume than student-coordination or Helpline groups. Observational and selective — maybe 5-20 posts/day during active events.
- English-language summaries aren't always present. Downstream NLP needs bilingual handling.
- Some channels go private to protect operator identity during politically-sensitive periods.

## Connects to

- Facebook counterpart: [relief-foundations.md](./relief-foundations.md) (verification-grade evidence tier)
- Other Telegram tiers: [telegram-citizen-weather.md](./telegram-citizen-weather.md), [telegram-student-relief.md](./telegram-student-relief.md)
- Source: [bd-telegram-disaster-channels-curation.md](../sources/bd-telegram-disaster-channels-curation.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
