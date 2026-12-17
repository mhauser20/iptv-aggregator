# source-ingest Specification

## Purpose
Pull live channels from every IPTV provider the user has (Xtream Codes accounts, M3U links, uploaded M3U files) into one store, keeping each source's categories and refreshing on a schedule.

## Requirements

### Requirement: Xtream Codes sources
The system SHALL read live channels from an Xtream Codes account using `player_api.php` (`get_live_categories`, `get_live_streams`) and build stream URLs as `<server>/live/<user>/<pass>/<stream_id>.<ts|m3u8>`.

#### Scenario: Valid account
- **WHEN** a source with a reachable server and valid credentials is refreshed
- **THEN** every live stream is stored with its name, tvg-id (`epg_channel_id`), logo and category name

#### Scenario: Rejected login
- **WHEN** the provider answers with `auth=0` or a non-active account status
- **THEN** the refresh fails with that reason recorded on the source and existing streams are kept

#### Scenario: Pasted get.php link
- **WHEN** the server field contains a path such as `/get.php?...`
- **THEN** only scheme, host and port are used

### Requirement: M3U sources
The system SHALL parse M3U playlists from a URL or an uploaded file, reading `tvg-id`, `tvg-name`, `tvg-logo`, `group-title`, `#EXTGRP`, `catchup`, `#EXTVLCOPT` request headers and `|Header=value` URL suffixes.

#### Scenario: Not an M3U
- **WHEN** the body does not start with `#EXTM3U`
- **THEN** the refresh fails with an error and existing streams are kept

#### Scenario: VOD entries
- **WHEN** an entry has `tvg-type` movie/series, a `/movie/` or `/series/` path, or a video-file extension without `tvg-chno`
- **THEN** it is skipped

### Requirement: Provider guide discovery
The system SHALL register each source's own guide as an EPG source: Xtream `xmltv.php` with the account credentials, or the M3U header's `url-tvg`/`x-tvg-url`.

#### Scenario: Guide URL changes
- **WHEN** a refresh finds a different guide URL for the same source
- **THEN** the linked EPG source's URL is updated rather than a second one added

### Requirement: Stream lifecycle across refreshes
The system SHALL upsert streams by (source, provider id), mark streams missing from the latest refresh inactive, and keep per-stream test results and manual pins across refreshes.

#### Scenario: Stream disappears
- **WHEN** a stream is absent from the latest refresh
- **THEN** it is marked inactive and left out of channels and outputs

### Requirement: Scheduled refresh
The system SHALL refresh each enabled source every `refresh_hours` (0 disables automatic refresh) and on demand.

#### Scenario: Due source
- **WHEN** a source's last refresh is older than its `refresh_hours`
- **THEN** a refresh is queued, followed by a channel and guide rebuild

### Requirement: Credential privacy
The API SHALL never return source passwords or credentials inside guide URLs in clear text.

#### Scenario: Listing sources
- **WHEN** the UI lists sources and guide sources
- **THEN** passwords and `password=` values show as `********`
