# Tasks

## 1. Catalogs

- [x] 1.1 Add `app/public_epg.py` with Open-EPG (scrape + built-in fallback) and EPGenius (JSON API) fetchers, a 6-hour cache, and URL overrides for tests; verify with unit tests against the local test server, including the fallback when the page is unreachable

## 2. API

- [x] 2.1 `GET /api/public-epg/{catalog}` returns entries with an `added` flag; `POST /api/public-epg/{catalog}` adds selected ids, skips added ones, queues refreshes; verify with API tests (add, add again, unknown catalog)

## 3. UI

- [x] 3.1 EPG tab "Public guides" panel: catalog picker, filter box, tick list with added pills, priority and refresh inputs, Add selected button; verify by screenshot

## 4. Specs and docs

- [x] 4.1 README guide section mentions public guides
- [x] 4.2 `openspec validate public-epg-catalog` passes
