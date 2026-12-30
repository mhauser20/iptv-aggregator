# Proposal

## Why

When a channel has several guides, there is no way to see what each guide actually lists or what the merged guide will contain. To check that a guide match is right, or to choose between guides, the user has to load the playlist in the player and compare by hand.

## What Changes

- The channel dialog shows a Listings table: one column for what the player gets (the merged guide), then one per matched guide, rows lined up by start time, the programme on now highlighted, and merged programmes that came from a lower guide marked "from #N".
- From the guide search in the same dialog, any guide channel can be shown as an extra "not added" column to compare before adding it.
- Two read-only API endpoints return the listings.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `epg-merging`: adds a requirement for viewing and comparing guide listings per channel.

## Impact

- `app/epg.py` (listing reader, gap-fill rule shared with the build), `app/main.py` (two GET endpoints), `app/static/app.js` and `style.css` (Listings table).
- No new settings or tables; listings are read from the cached guide files and kept in a small in-memory cache keyed by file version.
