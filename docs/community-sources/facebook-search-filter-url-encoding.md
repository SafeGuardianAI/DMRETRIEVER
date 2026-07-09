# Facebook web-search filter URL encoding

A URL-encoding scheme Facebook uses internally to express search-filter state. By constructing such URLs directly, an analyst can run **filtered Facebook searches without using the Graph API** — covering filter dimensions (date range, group authorship, tagged location, post type) that the Graph API does not expose for personal-profile or group content. Originally surfaced by Henk van Ess (2019).

## Why it matters

The Facebook Graph API only exposes Page content. Group and personal-profile content has been off-limits since the 2018 Groups API deprecation — which means the entire [helpline-groups.md](./helpline-groups.md) tier and most of the bottom-up disaster ecosystem is API-inaccessible. The filter-URL approach is the only available no-API path for that content surface.

It runs against Facebook's *web* search and is subject to the same login-required, anti-bot-detected constraints as any browser automation against Facebook. Treat as a manual or supervised-automation OSINT primitive, not a high-throughput pipeline source.

## URL structure

```
https://www.facebook.com/search/<type>/?q=<keyword>&epa=FILTERS&filters=<BASE64-JSON>
```

- `<type>` — `top` (general), `posts`, `photos`, `videos`, `pages`, `people`, `places`.
- `<keyword>` — *required*. Cannot be empty.
- `<BASE64-JSON>` — filter payload, JSON-encoded then Base64-encoded (trailing `=` padding can be dropped).

## Filter payload format

JSON object whose values are themselves JSON strings (escaped-quote pattern):

```json
{
  "rp_author": "{\"name\":\"author\",\"args\":\"119375054750638\"}",
  "interacted_posts": "{\"name\":\"interacted_posts\",\"args\":\"\"}"
}
```

## Filter taxonomy

### Sort By
- Most Recent — `rp_chrono_sort`: `chronosort`.

### Posts From (authorship)
- From you — `rp_author`: `author_me`.
- From friends — `rp_author`: `author_friends_feed`.
- From your groups and pages — `rp_author`: `my_groups_and_pages_posts`.
- From public — `rp_author`: `merged_public_posts`.
- From a specific page — `rp_author`: `author` with `args` = numeric Page ID.

### Posted In Group
- Your groups — `rp_group`: `my_groups_posts`.
- From a specific group — `rp_group`: `group_posts` with `args` = numeric Group ID.

### Tagged Location
- `rp_location`: `location` with `args` = numeric Place ID.

### Date Posted (start/end year/month/day, nested JSON-string)

```
{"rp_creation_time":"{\"name\":\"creation_time\",\"args\":\"{\\\"start_year\\\":\\\"2024\\\",\\\"start_month\\\":\\\"2024-8\\\",\\\"end_year\\\":\\\"2024\\\",\\\"end_month\\\":\\\"2024-8\\\",\\\"start_day\\\":\\\"2024-8-15\\\",\\\"end_day\\\":\\\"2024-8-30\\\"}\"}"}
```

### Search-type-specific filters

- People search: `city` (location ID), `school` (school ID), `employer` (employer ID), `friends` (mutual-friends mode).
- Page search: `verified` (verified-only), `category` (page category code).
- Video search: `videos_source` (`videos_live` / `videos_episode` / `videos_feed`).

## Worked example — Bangladesh-flood retrieval

Target: photo posts from Feni Helpline group during the August 2024 floods.

1. Locate the numeric Group ID for "Feni Helpline / ফেনী হেল্পলাইন" via group URL inspection.
2. Compose filter JSON combining group + date range + chronological sort:

```json
{
  "rp_group": "{\"name\":\"group_posts\",\"args\":\"<feni-helpline-group-id>\"}",
  "rp_creation_time": "{\"name\":\"creation_time\",\"args\":\"{\\\"start_year\\\":\\\"2024\\\",\\\"start_month\\\":\\\"2024-8\\\",\\\"end_year\\\":\\\"2024\\\",\\\"end_month\\\":\\\"2024-9\\\",\\\"start_day\\\":\\\"2024-8-15\\\",\\\"end_day\\\":\\\"2024-9-15\\\"}\"}",
  "rp_chrono_sort": "{\"name\":\"chronosort\",\"args\":\"\"}"
}
```

3. Compact (strip whitespace), Base64-encode (strip `=` padding), append to:

```
https://www.facebook.com/search/photos/?q=বন্যা&epa=FILTERS&filters=<encoded>
```

This returns chronological-order photos in the Feni Helpline group during Aug 15 – Sep 15, 2024 matching "বন্যা" (flood). Equivalent queries against `/search/videos/` and `/search/posts/` cover the other media types.

## Operational caveats

- **Login required.** Facebook's web search requires an authenticated session. Risks account suspension at scale — use a dedicated research account.
- **Numeric IDs aren't trivially obtainable.** Group, Page, and Place IDs need to be discovered first (via `?id=` URL parameter or Graph API for Pages).
- **Encoding subtleties.** Internal JSON strings escape with `\"`; preserve those backslashes during Base64 encoding.
- **`/search/places/`** uses a different scheme (a `ref=` parameter encoding a session ID). Not yet reverse-engineered here.
- **Facebook breaks this periodically.** Stable across multiple FB UI iterations but undocumented; treat as best-effort.

## Connects to

- Sources: [bd-facebook-citizen-channels-curation.md](../sources/bd-facebook-citizen-channels-curation.md)
- Tier docs (best targets for this technique): [helpline-groups.md](./helpline-groups.md), [relief-foundations.md](./relief-foundations.md), [bwot-citizen-weather.md](./bwot-citizen-weather.md)
- Taxonomy: [bottom-up-channel-taxonomy.md](./bottom-up-channel-taxonomy.md)
