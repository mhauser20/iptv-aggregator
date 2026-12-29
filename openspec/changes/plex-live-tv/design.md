# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- Plex has no plugin for playlists. Apps such as Dispatcharr, dizqueTV and IPTV Tunerr appear as an HDHomeRun tuner and use Plex's own HTTP API for setup.
- Plex's API is partly documented (developer.plex.tv/pms). How the channel map behaves comes from those projects' code and live tests. No Plex server is reachable from the build environment.
- `output_channels()` renumbers automatic channels by group and name each time.
- The job worker runs one job at a time, so nothing in it may wait for long.

## Goals / Non-Goals

**Goals:** after the first connect, no manual step for new, changed or removed channels; never damage other tuners in the same Plex server; no effect on users without Plex.

**Non-Goals:** UDP discovery, transcoding, several servers.

## Decisions

1. **Tuner under a secret path**, `/plex/<secret>/…`: `discover.json`, `lineup.json`, `lineup_status.json`, `lineup.post`, `device.xml`, `guide.xml`, `auto/v<number>`. Plex can't send a password or `?token=`, and the lineup leads to paid streams. The secret is random, stored, and separate from the playlist token, so a new token doesn't break Plex. API switches and keys don't apply. While Plex is off, or with a wrong secret, the answer is 404. *Alternative:* root paths, as real devices use; rejected because everyone on the network could then watch. Dispatcharr's `/hdhr` shows that Plex accepts a base path.

2. **Stable numbers in `plex_channels(channel_id, number)`.** A channel gets its playlist number if that is free, otherwise the next free one, and keeps it, also while it is hidden. A number set by hand wins and moves a channel that got the same one automatically.

3. **Own guide file, `plex.xml`,** derived from the finished `epg.xml` with the number as channel id. Tuner channel and guide channel then have the same id, so the mapping is `n → n` and no name matching is involved. Channels without programmes get four-hour placeholders. The file is replaced in one step, because a half-written guide has been seen to crash Plex.

4. **Sync, run as job `plex_sync`:**
   1. find our tuner among Plex's devices by `DeviceID`, or add it with its address
   2. find the DVR that holds it, or create one with our guide
   3. compare Plex's enabled channels with ours; if they differ, or the guide changed and the last push is over 3 hours old, send the **complete** map, then ask for a guide reload
   4. read the map back. Plex answers 200 to maps it ignores, so only this counts as success

   The complete map is needed because Plex switches off every channel that is left out. An empty lineup is never sent. Only our own device and DVR are touched.

5. **When:** after each rebuild (every change to channels or guides ends in one), every hour as a check, and after a failure in 1, 2, 4… up to 60 minutes. A new DVR may need minutes to read the guide; that is handled by the retry instead of waiting in the job.

6. **Sign-in with Plex's PIN flow** (`plex.tv/api/v2/pins`), then `resources` lists the account's own servers with their addresses. The app tries local addresses first and checks the server's identity. The token is stored like the AI key: write-only. A server address and token can also be entered by hand, for servers without internet.

7. **The app's address is stored at connect time** from the address in the browser, because a background job has no request to take it from, and can be edited. If it changes later, the tuner is added again under the same `DeviceID`.

8. **Streaming:** `ffmpeg -c copy` to MPEG-TS, one process per viewer, which also turns HLS sources into what Plex expects. Streams are tried in the usual order. A source without a free connection is skipped (`app/connections.py`). If ffmpeg gives no data for 15 seconds or ends, the next stream takes over. If every source is busy the answer is 503 with HDHomeRun's "all tuners in use" code. The response object owns the process and connection and frees both however it ends.

9. **Tuner count** is the sum of `max_connections` over enabled sources, or a number set by hand.

10. **Removing** deletes our DVR and device from Plex and asks first, as Plex forgets the recording schedules of that DVR. Switching the sync off leaves Plex as it is, but stops the tuner.

## Risks / Trade-offs

- [Never tried against a real Plex server here] → A fake server that copies the reported behavior, including ignored maps, covers the tests; the panel shows the exact error; first use on the user's server is the real check.
- [Plex changes undocumented behavior] → Read-back catches it and shows it.
- [Channels switched off or remapped in Plex come back] → Intended: this app decides. The panel says so.
- [More than 480 channels] → The limit can be raised up to 700, the longest map that fits in one request.
- [`max_connections` now limits watching in Plex too] → Said next to the option.

## Migration Plan

Merge and use the Update button. Nothing changes until the user connects Plex.
