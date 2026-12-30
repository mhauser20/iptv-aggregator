# Proposal

## Why

The user has a Plex server with a Plex Pass and wants the merged channels in Plex's Live TV. Plex can't read an M3U playlist, only TV tuners, and normally every new channel has to be mapped to the guide by hand in Plex. The user wants this hands-off: new channels and guide data should reach Plex without opening this app or Plex.

## What Changes

- **A TV tuner that Plex understands.** The app answers like an HDHomeRun network tuner. Plex watches and records through it.
- **Sign in with Plex.** A "Plex" panel in Settings signs in on plex.tv, finds the user's server and connects it. No token hunting, no setup wizard in Plex.
- **Automatic sync.** The app adds itself to Plex, maps every channel to its guide, and repeats this whenever channels change. Guide changes are pushed too. Failed syncs are retried.
- **Channel numbers for Plex that never shift.** Automatic playlist numbers move when a channel is added, which would mix up mappings and recordings. In Plex a channel keeps its number.
- **A guide for Plex**, with placeholder programmes for channels that have no guide, so that they still show up.
- **Choose what goes to Plex**: all playlist groups or selected ones, at most 480 channels by default, which is the size Plex setups are known to handle. The panel says when channels were left out.
- **Provider connection limits are respected**, shared with the stream tests, with failover to a channel's next stream.

Off by default. Playlist, guide and existing stream links do not change.

Not included: network auto-discovery (the app connects itself instead), converting video (Plex does that when a device needs it), more than one Plex server, and Jellyfin or Emby.

## Capabilities

### New Capabilities

- `plex-live-tv`: the emulated tuner, its guide and channel numbers, the Plex connection and the automatic sync.

### Modified Capabilities

None. Existing outputs keep their behavior.

## Impact

- New `app/plex.py` (Plex connection and sync) and `app/tuner.py` (lineup, numbers, guide, streaming).
- `app/connections.py`, shared with the `web-player` change, counts connections per source.
- `app/db.py`: `plex_channels` table and `plex_` settings, created automatically on update.
- `app/jobs.py`: a sync after every rebuild and on a schedule.
- `app/main.py`, `app/schemas.py`, `app/openapi.py`, Settings tab, docs, tests.
- Uses `ffmpeg`, which the installer already provides. No new Python dependency.
