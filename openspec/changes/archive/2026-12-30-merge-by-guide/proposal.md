# Proposal

## Why

Streams are merged today only when their cleaned-up names match, or when they share a tvg-id. Providers often name the same channel differently and leave the tvg-id empty, so the same channel still shows up two or three times (for example `Fox News` and `FNC`), even though the guide matching already worked out that both are the same guide channel. The user asked to merge channels that match the same guide (EPG) channel.

## What Changes

- After guide matching, channels whose guide match points at the same guide channel are merged into one channel, the same way a manual merge works (streams and match keys move to the surviving channel, so the merge holds across refreshes).
- Only confident guide matches merge channels: a tvg-id match, an exact display-name match, or a guide the user picked by hand. The loose name match (which ignores words like "channel", "tv", "network", "east") never merges channels.
- Channels whose names mark a different feed of the same guide channel are kept apart: timeshift variants (`+1`, `+2`) and regional feeds (`East`, `West`, `Pacific`, `Mountain`, `Central`).
- A channel the user built by hand (every stream in it was moved or split there) is never merged automatically, so splitting a stream out of a guide-merged channel sticks.
- New setting `merge_by_epg` ("Merge channels that match the same guide channel"), on by default, next to "Merge streams that share a tvg-id".
- The rebuild log line reports how many channels were merged by guide.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `channel-merging`: adds guide-based merging as a third way to decide two channels are the same, with its own setting and guards.

## Impact

- `app/merge.py` (new guide-merge step), `app/epg.py` (`auto_match` records how each match was made), `app/jobs.py` (`rebuild_outputs` runs the step after matching), `app/db.py` (new `channels.epg_match` column with a startup migration, new setting), `app/static/index.html` (settings checkbox).
- Database: one new nullable column on `channels`; existing rows are filled on the next rebuild.
- Works with the planned `epg-gap-filling` change by using a channel's first-ranked guide.
