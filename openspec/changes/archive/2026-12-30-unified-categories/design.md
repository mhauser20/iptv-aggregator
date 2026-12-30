# Design

## Context

Groups exist only as provider categories (`groups` table, per source, with an enabled flag) and as `channels.group_title`, chosen in `merge.rebuild_channels()` by majority vote over raw `streams.group_title`. Output ordering in `output.output_channels()` is fixed number → group name → channel name.

## Goals / Non-Goals

**Goals:**
- Deterministic mapping from (source, provider category) to output group, applied at rebuild.
- One-click cleanup through suggestions.

**Non-Goals:**
- Moving individual channels by rule (name-based group rules); per-channel override already covers that.
- Nested groups.

## Decisions

**1. Tables `category_rules(id, position, source_id NULL, match_type exact|regex, pattern, action map|drop, target_group)` and `group_order(name, position)`.**
Rules are resolved once per rebuild into a dict `(source_id, category) → output group | DROP`, since the number of distinct categories is small (hundreds), so regex cost is negligible.

**2. Existing per-source category toggles stay.**
A disabled category in `groups` is still dropped first; drop rules are the cross-source equivalent. Alternative: convert toggles into rules — rejected to avoid migrating user state for no behavior gain.

**3. Suggestion key reuses `normalize()` with an extra pass removing decoration characters (`ᴴᴰ`, `▎`, emoji).**
The display name picks the variant with the most lowercase letters, then title-cases an all-caps one ("SPORTS" → "Sports").

**4. Group order applies inside `output_channels()` sorting and numbering.**
Fixed channel numbers still win; auto numbers fill in group order.

## Risks / Trade-offs

- [A broad regex swallows unrelated categories] → the Categories page shows each category's resulting output group next to it, so mismatches are visible before IPTV Deck refreshes.
- [Suggestions merge categories that differ by country, e.g. US Sports and UK Sports] → suggestions ignore country tags only when the user has `strip_country_prefix` on, and every suggestion is opt-in.
