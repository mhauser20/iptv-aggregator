# Design

## Decisions

1. **Order becomes priority numbers.** For n guides in the dropped order, priority = n - index (top = n, bottom = 1). Matching and the table already sort by `priority DESC, id`, so nothing else changes. Alternative (a separate `position` column) rejected: two orderings to keep in sync.
2. **Server takes the full list.** `PUT /api/epg-sources/order {"ids": [...]}`; ids not in the list keep their priority, unknown ids are ignored. One transaction, one rebuild.
3. **HTML5 drag and drop on table rows**, started from a handle so inputs and buttons stay clickable. No library.

## Non-Goals

Changing how matching weighs priority against match confidence (a tvg-id match still beats a name match from a higher guide).
