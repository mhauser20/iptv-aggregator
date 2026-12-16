# Proposal

## Why

Each provider names its categories differently ("SPORTS", "US Sports", "|US| SPORTS HD", "Sports ᴴᴰ"), and a merged channel takes whichever category most of its streams use. The playlist ends up with many near-duplicate groups in IPTV Deck, and fixing them today means setting a group on channels one selection at a time, which doesn't apply to channels that appear later.

## What Changes

- New **category rules**: an ordered list that maps provider categories to output groups. A rule matches a provider category by exact name or regular expression, optionally limited to one source, and names the output group (or drops the streams, which replaces per-source category toggling for cross-source patterns).
- Built-in suggestions: the Categories page proposes groups by normalizing category names (country tags and quality words removed, case folded), so "SPORTS", "US Sports" and "|US| SPORTS HD" suggest one "Sports" group the user can accept in one click.
- A channel's automatic group comes from the mapped output group of its streams, not the raw provider category.
- Output group order: the user can order output groups; the playlist and automatic channel numbering follow that order.
- Per-channel group overrides keep working and win over rules.

## Capabilities

### New Capabilities

- `category-mapping`: rules that map provider categories to output groups, suggestions, and output group ordering.

### Modified Capabilities

- `channel-merging`: the automatic channel group uses mapped output groups.

## Impact

- `app/merge.py` (group selection), `app/output.py` (group order for numbering and playlist), `app/main.py` (rules and group-order API), `app/static/` (Categories page).
- Database: new tables for category rules and output group order.
- No change to how streams are matched into channels.
