# Proposal

## Why

Provider guides often miss channels or only cover a day ahead. Free public XMLTV guides (Open-EPG country guides, EPGenius curated guides) fill those gaps, but today the user has to find each guide's URL by hand and paste it into the EPG tab.

## What Changes

- The EPG tab gets a "Public guides" panel that lists ready-made guides from built-in catalogs: Open-EPG (one guide per country) and EPGenius (curated guides per IPTV service).
- The user filters the list, ticks guides, and adds them in one click with a chosen priority and refresh interval. Each becomes a normal guide source that downloads, refreshes, and matches like any other.
- Guides already added are shown as added and cannot be added twice.
- The catalog is fetched live from each site when possible. Open-EPG falls back to a built-in country list when its site cannot be read.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `epg-merging`: guide sources can be added from public catalogs.

## Impact

- New `app/public_epg.py` (catalog fetch, parse, fallback list).
- `app/main.py`: `GET /api/public-epg/{catalog}` and `POST /api/public-epg/{catalog}`.
- `app/static/index.html`, `app/static/app.js`: Public guides panel on the EPG tab.
- No schema change: added guides are rows in `epg_sources`, so they survive restarts. The fetched catalog is a cache only.
- Large country guides (Open-EPG United States is about 38 MB compressed) take longer to download and index; the panel says so.
