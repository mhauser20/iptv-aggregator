# Design

## Reading listings fast

Provider guides can be hundreds of MB uncompressed. Parsing every element to show one channel would take many seconds per click. Instead the reader searches the raw (decompressed) text in 4 MB chunks for `channel="<id>"` (and the single-quoted form), cuts out the enclosing `<programme>` element, and parses only those. Chunks are split after the last `</programme>` so no element straddles a boundary. On a generated 172 MB, 8,000-channel guide a lookup takes about 0.2 s; repeat lookups hit an in-memory cache keyed by guide file mtime and the hour.

## One merge rule

The gap-fill rule from `epg.build()` moves into `merge_ranked()`, used by both the build and the Listings view, so the "Your player gets" column is exactly what `epg.xml` contains for that window.

## Window

Default window is 2 hours back to 24 hours ahead (query params allow up to 48 h back and 14 days ahead). Times are shown in the browser's time zone.
