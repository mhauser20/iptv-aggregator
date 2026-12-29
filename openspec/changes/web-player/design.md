# Design

## Context

- Sources deliver MPEG-TS over HTTP or HLS, with H.264, HEVC or MPEG-2 video and AAC, AC-3 or MP2 audio. Browsers play H.264 + AAC everywhere; the rest barely or not at all. Provider links also lack CORS headers and are plain `http://`, so the browser can't fetch them directly.
- `sources.max_connections` (default 1) is only used by stream tests today.
- The default LXC has 2 cores and 1 GB of memory.
- `/api/...` is protected by the page token, admin password and API keys (`api-access`).

## Goals / Non-Goals

**Goals:** play what the provider sends, never exceed a source's connections knowingly, no leftover ffmpeg processes, clear reasons when something can't play.

**Non-Goals:** low latency (5 to 10 s behind live is fine), per-viewer quality, GPU conversion.

## Decisions

1. **ffmpeg makes short HLS files, hls.js plays them.** *Alternatives:* one endless HTTP response per tile (mpegts.js): browsers allow six connections per server on HTTP/1.1, so a 9-tile view would hang the whole UI; WebSocket avoids that but bypasses the login middleware and some browsers don't send the password on it. HLS uses short ordinary requests, passes the existing login, and lets viewers share a stream.

2. **Copy when possible.** 8-bit 4:2:0 H.264 is copied. Other video becomes H.264 (libx264 veryfast, at most `player_convert_height`, default 720, deinterlaced). Audio always becomes stereo AAC, which costs very little. The choice starts from the codec recorded by the last test; ffmpeg's own output is then checked, and it is restarted once if the record was wrong. This avoids a separate probe connection.

3. **`player_max_conversions` (default 2)** caps conversions, because each can take a whole core. Over the cap, the player tries a stream that needs none.

4. **Stream order**: the user's *Prefer*, then not dead, then no conversion needed, then the normal ranking. A browser tile gains little from a 4K HEVC stream that has to be shrunk on the CPU.

5. **One feed per channel, many viewers.** `POST /api/player/sessions` returns a viewer session; sessions for the same channel (and stream choice) share a feed: one ffmpeg, one connection. Any request with the session id keeps it alive. A session ends by `DELETE` or after 90 s of silence (browsers slow down hidden pages to one timer a minute). A feed stops with its last session.

6. **Shared connection counter** (`app/connections.py`). Player: refused at once if other feeds hold every slot, waits if a running test does. Tests: wait for other tests, step aside for a waiting player, and skip a stream if the player holds every slot. Skipping matters because the job queue is serial and a film would otherwise block refreshes for hours. Not counted, because the app can't see them: players using redirect or direct links. `/proxy` stays uncounted as before.

7. **Failover** in a thread per feed. A drop after playing retries the same stream once, then moves on. It gives up after repeated failures without 60 s of playback. The HLS playlist continues with a discontinuity, so the browser needs no reload. No new segment for 20 s counts as a drop.

8. **Segments in `/dev/shm`** when it has 256 MB free, otherwise in `DATA_DIR/live`. This saves the disk from constant writes. About 8 short segments are kept, 10 to 30 MB per channel. Leftovers are removed at start.

9. **Only network links are opened** (http, https, rtmp, rtsp, rtp, udp, srt), so an imported playlist can't make the server serve local files. Error texts have links removed, since those hold provider logins.

10. **Remembered state** is one row in the settings table (`_player_state`) with its own operation, because it is not an option and must not rebuild the playlist. The two real options are ordinary settings, also without a rebuild.

11. **Leaving the Watch tab stops the tiles** and returning starts them again. Closing the page sends the `DELETE`s.

12. **hls.js (light build) is vendored** like the docs pages, so the player works offline. Safari on iPhone needs iOS 17.1 or later.

## Risks / Trade-offs

- [Default *Max connections* is 1, so multiview on one provider plays one tile] → The message names the source, says its limit, and points to where to change it.
- [A provider may count a closed connection for some seconds] → Retries are spaced out.
- [Conversion too slow on a small LXC] → Low default height, cap of 2, H.264 streams preferred.
- [A long keyframe distance makes long segments and a slow start] → Accepted for copied video.
- [Not testable against a real provider here] → Tested with generated live streams in H.264, HEVC and MPEG-2.

## Migration Plan

Merge, then use the Update button. Defaults apply; no database change. Rolling back leaves two unused settings rows.
