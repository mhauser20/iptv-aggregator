# Proposal

## Why

Each channel currently takes its whole guide from a single XMLTV channel. Provider guides often have holes (a channel with no data tonight, or only 24 hours ahead), even when another guide source covers the same channel well. The original goal was to *merge* EPG data, and today the merge only works across channels, not within one.

## What Changes

- A channel can be matched to several guide channels, one per guide source, ranked by guide priority (provider guide from the same source first, as today).
- The output guide fills each channel's timeline from its first-ranked guide, then fills any gaps from the next-ranked guides, without overlapping programmes.
- A channel whose top guide has no programmes at all still gets a guide from the next source instead of showing empty.
- The channel detail view lists all matched guides in order, and the user can reorder, remove, or add guide channels for that channel.
- The Channels list "Has guide" filter and the dashboard count treat a channel as having a guide if it has at least one matched guide.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `epg-merging`: matching returns a ranked list of guide channels per channel instead of one; the merged guide fills gaps from lower-ranked guides; manual matching edits the list.

## Impact

- `app/epg.py` (matching and build), `app/main.py` (channel guide API), `app/static/app.js` (channel detail guide section).
- Database: new table for per-channel guide matches; existing `channels.epg_source_id` / `epg_channel_id` become the first entry of that list and are migrated.
- Guide build holds one channel's candidate programmes in memory at a time per source pass; output size grows only by programmes that fill real gaps.
