# Proposal

## Why

The user can only watch channels in a separate IPTV player. They asked for a player built into the web UI, with multiview: several channels on screen at once.

## What Changes

- **New "Watch" tab**: a channel list with search and group filter, next to a player.
- **Multiview** with 1, 2, 4, 6 (one big, five small) or 9 tiles. One tile has the sound; click a tile to move it. Tiles can be swapped by dragging, stopped, and shown full screen, one by one or as a whole.
- **Works with ordinary provider streams.** Browsers can't play MPEG-TS, HEVC, MPEG-2 or AC-3 as providers send them. The server repackages each stream for the browser and converts video only when the browser needs it.
- **Provider connection limits are respected.** Each watched channel uses one connection of its source's *Max connections*. When a source is full the player tries the channel's streams from other sources, then says plainly why it can't play. Two tiles or browsers on the same channel share one connection.
- **Failover**: a stream that fails or drops is replaced by the channel's next one.
- **Play buttons** on the Channels tab, for a channel or for one particular stream.
- **What's on now** under each tile, from the merged guide.
- **Remembered** across restarts: layout, channels in the tiles, sound tile and volume. After a page load nothing plays until the user presses Resume, so opening the page never takes connections by itself.
- **Two settings**: picture height for converted video, and how many conversions may run at once.
- Stream tests skip a stream while the player uses all connections of its source.

Not included: hardware (GPU) conversion, sending HEVC untouched to browsers that support it, recording, pause/rewind of live TV, catch-up, subtitles, and casting.

## Capabilities

### New Capabilities

- `web-player`: watching channels in the web UI, multiview, conversion for browsers, and use of provider connections.

### Modified Capabilities

- `stream-testing`: tests share each source's connection limit with the web player.

## Impact

- New `app/player.py` (ffmpeg per watched channel) and `app/connections.py` (connection count shared with `app/probe.py`).
- `app/main.py`, `app/schemas.py`, `app/openapi.py`: player operations and two settings.
- `app/static/`: Watch tab in `player.js`; hls.js added to `vendor/`.
- `ffmpeg` is needed besides `ffprobe`; both install methods already include it (same package).
- Server load: repackaging takes little CPU. Converting takes about one or more CPU cores per HD channel.
