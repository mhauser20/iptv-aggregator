# playlist-output Specification

## Purpose
Serve one M3U playlist and one guide that IPTV Deck (or any M3U/XMLTV player) can add as a single source.

## Requirements

### Requirement: M3U playlist
The system SHALL serve `/playlist.m3u` (and `.m3u8`) starting with `#EXTM3U url-tvg=… x-tvg-url=…` pointing at the merged guide, and one entry per enabled channel that has active streams, with `tvg-id`, `tvg-name`, `tvg-chno`, `tvg-type="live"`, `tvg-logo` and `group-title`.

#### Scenario: Dead channels hidden
- **WHEN** `hide_dead_channels` is on and every stream of a channel is dead
- **THEN** the channel is left out

#### Scenario: IPTV Deck compatibility
- **WHEN** the playlist URL is built
- **THEN** it contains no `username=`/`password=` parameters, so IPTV Deck treats it as a plain M3U and not as an Xtream account

### Requirement: Channel numbering
The system SHALL keep user-set channel numbers and number the rest from `number_start` in group-then-name order, skipping taken numbers.

#### Scenario: Fixed number
- **WHEN** the user sets channel number 50 on one channel
- **THEN** that channel is 50 and others fill from `number_start` without reusing 50

### Requirement: Stream link modes
The system SHALL support `output_mode`:
- `redirect`: entries point at `/play/<id>`, which answers 302 to the channel's best stream at request time
- `proxy`: entries point at `/proxy/<id>`, which relays the stream and switches to the next stream if the current one fails to open or drops (HLS falls back to redirect)
- `direct`: entries hold the best stream's provider URL, with required headers appended as `|Header=value`

#### Scenario: Redirect to best
- **WHEN** output mode is redirect and the player requests `/play/<id>.ts`
- **THEN** it receives a 302 to the best-ranked stream

### Requirement: Access control
When `output_token` is set, playlist, guide, play and proxy endpoints SHALL require `?token=` and the playlist SHALL carry the token in its links. When `ADMIN_PASSWORD` is set, the UI SHALL require HTTP basic auth, and the API SHALL require HTTP basic auth or a valid API key. API keys and API settings SHALL NOT affect the playlist, guide, play and proxy endpoints.

#### Scenario: Missing token
- **WHEN** `output_token` is set and a request to `/playlist.m3u` has no token
- **THEN** the server answers 401

#### Scenario: API key on a player link
- **WHEN** `output_token` is set and a request to `/playlist.m3u` has a valid API key but no token
- **THEN** the server answers 401

### Requirement: Deployment targets
The system SHALL run as a single process (background jobs in-process) installable in a Debian/Ubuntu Proxmox LXC via `deploy/install-lxc.sh` or `deploy/proxmox-create-lxc.sh`, and as a Docker container with data in a volume.

#### Scenario: LXC install
- **WHEN** `deploy/install-lxc.sh` runs as root in a Debian LXC
- **THEN** a systemd service `iptv-aggregator` serves the UI on port 8080 with data in `/var/lib/iptv-aggregator`
