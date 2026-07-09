# Bangladesh district Helpline groups (Facebook)

District-specific Facebook groups that during a disaster transition into emergency bulletin boards. Members are residents of the district; posts during active events are direct rescue pleas, contact details of stranded families, road-submersion updates, and electricity/mobile-network status.

**The highest-density char-level signal source on Facebook for Bangladesh.** Internal community coordination — residents posting to neighbours, not audiences.

## Representative entities

- **Feni Helpline (ফেনী হেল্পলাইন)** — dominant rescue-coordination channel during August 2024 Feni floods.
- **Sylhet Helpline (সিলেট হেল্পলাইন)** — active during 2022 Sylhet/Sunamganj haor floods and 2024-25 monsoon events.
- **Noakhali Helpline (নোয়াখালী হেল্পলাইন)** — active during 2024 Feni-spillover floods.

Pattern generalises. Discovery search:
```
"<district-name> Helpline"  OR  "<district-name> হেল্পলাইন"
"<upazila-name> Union"
```

## Typical post content during active events

- **Direct rescue calls** — "stranded in [village], water at chest level, 5 family members including elderly, please help, contact [phone]". Often with pinned location.
- **Infrastructure status** — "[bridge] submerged as of [time], do not attempt"; "Power out in [union] since [time]".
- **Mobile / network status** — "[area] Grameenphone and Robi down, Banglalink still working".
- **Aid coordination** — "Need dry food for [village], collect at [point], contact [name]".
- **Confirmation / refutation** — comments correcting rumours, updating water levels, confirming rescue completed.

## Operational role for DMRetriever

Closes the char-level recall gap. The Telegram + YouTube + Bluesky combination misses village-level rescue calls because that content surfaces in district groups, not broadcast platforms. Helpline groups carry it.

For Bangladesh flood retrieval evaluation: Helpline groups are likely the single highest-yield source for **char-level incidents** that would otherwise be undersampled. Useful for situational-query (Step 1 Evaluate) and verification-query (Step 5 Share) intents.

## Access

- Web/manual — direct browser access. Most Helpline groups are public; some require join request.
- Programmatic — via the [Facebook search filter URL encoding](./facebook-search-filter-url-encoding.md) (filter by group ID + keyword + date + post type). Each Group ID needs resolution once and caching.
- Not available via Graph API.

## Verification heuristics specific to Helpline content

- **Comment section is primary signal.** Most rescue calls are followed by status comments — "rescue team reached [time]", "family confirmed safe", "water has receded". The comment thread carries more usable evidence than the original post.
- **Phone numbers in posts.** When a rescue call carries a contactable phone number, it's significantly more likely to be a genuine incident — rumours don't usually attach a phone number.
- **Cross-reference with SAR flood extent.** If the post claims flooding at coordinates inside the SAR-detected polygon for the same date, treat as verified. If outside, treat as needs-further-verification.

## Caveats

- Panic-induced rumour rate is high during peak event. Apply verification heuristics aggressively.
- Old content gets reshared. Photos and videos from previous floods posted as current.
- Some groups go dormant between events. Maintain a "last verified active" date in the watchlist.
- Private groups require join approval.
- Personal phone numbers are PII. For any externally-shared output, redact contact numbers unless the post-author has explicitly published them for broad distribution.

## Connects to

- Telegram event-time counterpart: [telegram-student-relief.md](./telegram-student-relief.md)
- Other tiers: [bwot-citizen-weather.md](./bwot-citizen-weather.md), [relief-foundations.md](./relief-foundations.md)
- Source: [bd-facebook-citizen-channels-curation.md](../sources/bd-facebook-citizen-channels-curation.md)
- Technique: [facebook-search-filter-url-encoding.md](./facebook-search-filter-url-encoding.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
