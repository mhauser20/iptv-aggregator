# Design

## Context

Today `channels` stores one guide match (`epg_source_id`, `epg_channel_id`, `epg_manual`). `epg.auto_match()` picks a single best candidate across all sources; `epg.build()` streams each cached XMLTV file once with `iterparse`, writing matching programmes straight to the output. Guides can be hundreds of MB, so the build must keep streaming each source file once.

## Goals / Non-Goals

**Goals:**
- Ranked list of guide matches per channel, auto or manual.
- Gap filling at programme granularity without reading any guide file more than once per build.

**Non-Goals:**
- Merging programme *details* (e.g. taking a description from guide B for a programme guide A has without one).
- Trimming programmes to fit gaps.
- Time-zone correction of guides with wrong offsets.

## Decisions

**1. New table `channel_epg(channel_id, rank, epg_source_id, xml_id)` plus `channels.epg_manual`.**
Keeps one-to-many cleanly; rank 0 is the primary. `channels.epg_source_id/epg_channel_id` are dropped from use (kept as columns for one release, filled with rank 0 for anything still reading them). Alternative: JSON list on `channels` — rejected because the build needs an index from (source, xml_id) to channels, which a table gives directly.
Migration on startup: copy each channel's existing match into `channel_epg` at rank 0 if the table is empty.

**2. Build in source-rank order, tracking occupied intervals per output channel.**
Process guide sources in priority order. For each source, stream its file once; for every programme of a wanted (source, xml_id), for each output channel mapped to it at rank r, accept it if no already-accepted programme for that channel overlaps `[start, stop)`. Because a channel's rank-0 guide may not be the highest-priority *source* overall (same-provider preference), accepted programmes are buffered per channel as `(start, stop, rank, xml_bytes)` and resolved after all sources are read: sort candidates by rank then start, greedily accept non-overlapping ones, then write channel by channel. Memory: only programmes for playlist channels inside the date window — roughly channels × 7 days × ~25 programmes × ~500 bytes ≈ 90 MB for 1,000 channels per guide; acceptable for an LXC with 1 GB, and bounded by the window setting.
Alternative: write-through with rank-0 sources first — rejected because rank order differs per channel.

**3. Overlap test uses half-open intervals with a 60-second tolerance.**
Guides often disagree by seconds at boundaries; without tolerance a gap-filling programme starting at 20:00:30 next to one ending 20:01:00 would be dropped, which is fine, but one ending 19:59:30 next to one starting 20:00:00 must not block. Tolerance treats overlaps under 60s as non-overlapping.

**4. Auto-match keeps one candidate per source.**
Within a source, the existing preference (tvg-id → name → loose name) picks the candidate; across sources, ordering is same-provider tvg-id match first, then guide priority, then source id.

## Risks / Trade-offs

- [A wrong lower-ranked match fills gaps with another channel's schedule] → loose name matches are only used for a source when that source has no tvg-id or exact-name candidate, and the detail view shows every match so the user can remove one.
- [Larger memory during build] → only playlist channels within the window are buffered; document the estimate in README.
- [Existing manual matches] → migrated to rank 0 with `epg_manual` kept, so nothing the user chose changes.

## Migration Plan

Startup creates `channel_epg` and copies existing matches. Rollback: old code ignores the new table and still reads `channels.epg_*`, which the new code keeps in sync with rank 0.
