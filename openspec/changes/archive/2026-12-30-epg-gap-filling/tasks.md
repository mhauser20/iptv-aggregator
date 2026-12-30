# Tasks

## 1. Data model and migration

- [x] 1.1 Add `channel_epg` table to the schema and a startup migration that copies existing `channels.epg_source_id/epg_channel_id` into rank 0; verify with a test that seeds an old-style match, runs `db.init()`, and reads it back from `channel_epg`
- [x] 1.2 Keep `channels.epg_source_id/epg_channel_id` in sync with rank 0 whenever the list changes; verify in the same test after a list edit

## 2. Ranked automatic matching

- [x] 2.1 Change `epg.auto_match()` to produce one candidate per guide source and write the ordered list for channels with `epg_manual=0`; verify with a test where the provider guide and an extra guide both match CNN and the provider guide is rank 0
- [x] 2.2 Update the end-to-end test assertions on `epg_channel_id` to read the rank-0 entry and confirm the existing suite passes (`pytest -q`)

## 3. Gap-filling guide build

- [x] 3.1 Rewrite `epg.build()` to buffer candidate programmes per output channel and accept them by rank with the 60-second overlap tolerance, reading each guide file once; verify with a unit test: guide A covers today, guide B covers today+tomorrow, output has A today and B tomorrow with no overlaps
- [x] 3.2 Add tests for an empty first guide (all programmes from guide 2) and a partially overlapping programme (dropped, not trimmed)
- [x] 3.3 Measure build time and peak memory on a generated 1,000-channel, 7-day guide pair; record the numbers in the PR description and the README guide section

## 4. API and UI

- [x] 4.1 API: `GET /api/channels/{id}` returns the ranked guide list with source names; `PUT /api/channels/{id}/epg` accepts a full ordered list, `[]` for no guide, or `{"auto": true}`; verify with API tests for each form
- [x] 4.2 UI: channel detail shows the ranked list with up/down/remove buttons and adds search results to the end of the list; verify by screenshot of the dialog with two guides
- [x] 4.3 "Has guide" filter and dashboard "With guide" count use the new table; verify counts in the end-to-end test

## 5. Specs

- [x] 5.1 Run `openspec validate epg-gap-filling` and confirm it passes
