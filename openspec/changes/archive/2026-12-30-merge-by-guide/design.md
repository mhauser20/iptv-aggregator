# Design

## Context

`merge.rebuild_channels()` groups streams by name key and (optionally) tvg-id key, and remembers every key's channel in `channel_keys` so channel ids are stable. `epg.auto_match()` then gives each non-manual channel one guide channel, trying tvg-id, exact normalized display name, then a loose name. Both run in `jobs.rebuild_outputs()`. `merge.merge_channels()` already folds channels together and moves their `channel_keys`, so a merge persists: on the next rebuild every key of the folded channel votes for the survivor.

## Goals / Non-Goals

**Goals:**
- Merge channels that resolve to the same guide channel, reusing the existing merge so the result is stable.
- Keep wrong merges rare: only confident matches, feed variants kept apart, user splits respected.

**Non-Goals:**
- Merging streams *before* channels are built (guide matching needs channels first).
- Undoing a guide merge automatically when the guide match later changes. The user splits it like any manual merge.
- Matching across different guide sources that list the same channel under different ids.

## Decisions

**1. Post-match step, `merge.merge_by_guide()`, run in `rebuild_outputs()` after `auto_match()`.**
Group candidate channels by `(epg_source_id, epg_channel_id, variant)` and call `merge_channels(target, others)` for each group with more than one channel. Alternative: add a `g:<source>:<xml_id>` key inside `rebuild_channels()` from the previous rebuild's match. Rejected: the match is computed from the channel being built, so it lags a rebuild and is circular; reusing `merge_channels` gives stability for free through `channel_keys`.

**2. Record how each match was made in a new `channels.epg_match` column (`tvg`, `name`, `loose`).**
`auto_match()` sets it alongside the match; manual choices are recognised by `epg_manual=1`. Only `tvg`, `name` and manual matches are eligible. Added to `SCHEMA` and, for existing databases, by a startup `ALTER TABLE` in `db.init()` when `PRAGMA table_info(channels)` lacks it. Alternative: re-derive the method during the merge step — rejected, it duplicates matching logic.

**3. Variant key from the channel's normalized name.**
`variant = (timeshift, feed)` where timeshift is the `plusN` token `normalize()` already produces and feed is the set of regional words found in the lowercased name tokens. Channels only merge within the same variant. This keeps the existing spec scenarios (`Channel 4` vs `Channel 4 +1`, `ESPN` vs `ESPN (East)`) true when a provider gives both the same tvg-id-matched guide.

**4. Skip hand-built channels.**
A channel with at least one stream and all of its streams pinned (`pinned_channel_id` set) is excluded. Without this, a split stream's new channel would be auto-matched to the same guide and merged straight back.

**5. Target choice: enabled, then manual (name override or `epg_manual`), then lowest id.**
Lowest id is the oldest channel, which most likely carries the user's numbering. The survivor keeps its own attributes because `merge_channels` deletes the others; this matches the manual merge behaviour.

**6. Setting `merge_by_epg`, default on.**
The user asked for this behaviour, and the guards above keep it conservative. Checkbox placed under "Merge streams that share a tvg-id".

**7. Interaction with `epg-gap-filling`.**
If that change lands, the step uses each channel's rank-0 guide. No other coupling.

## Risks / Trade-offs

- [A guide lists two genuinely different channels under one id] → only tvg-id/exact-name/manual matches merge; the user can split, and the split sticks (decision 4); the setting can be turned off.
- [Merges are permanent until split] → same as manual merges; documented in the README settings section.
- [Rebuild cost] → one pass over channels plus a few `UPDATE`s per merged group; negligible next to guide parsing.

## Migration Plan

`db.init()` adds the column on startup. Existing channels get `epg_match` on the first rebuild, and guide merging happens from that rebuild on. Rollback: turn the setting off; already merged channels stay merged and can be split by hand.
