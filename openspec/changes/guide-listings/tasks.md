# Tasks

## 1. Backend

- [x] 1.1 Move the gap-fill rule into `epg.merge_ranked()` and use it in `epg.build()`; verify the existing gap-filling tests still pass
- [x] 1.2 Add `epg.listings()` (raw-text search, in-memory cache) and `epg.compare()`; verify with a test using tiny read chunks, an escaped id, a look-alike id and single quotes
- [x] 1.3 Add `GET /api/channels/{id}/listings` and `GET /api/epg-sources/{id}/listings?xml_id=`; verify with API tests

## 2. UI

- [x] 2.1 Listings table in the channel dialog with merged column, per-guide columns, now highlight and "from #N" marks; verify by screenshot
- [x] 2.2 Compare button in guide search results adds a removable "not added" column; verify by screenshot

## 3. Specs

- [x] 3.1 Run `openspec validate guide-listings` and confirm it passes
