# epg-merging Specification

## Purpose
Combine guide data from provider guides and extra XMLTV sources into one guide that covers exactly the channels in the playlist.

## Requirements

### Requirement: Guide sources
The system SHALL download XMLTV guides (plain or gzip, detected by content), index their channels and programme counts, refresh them every `refresh_hours`, and keep the previous copy when a download fails.

#### Scenario: Gzipped guide
- **WHEN** a guide URL returns gzip data without a `.gz` name
- **THEN** it is decompressed and indexed

### Requirement: Automatic matching
For channels without a manual choice, the system SHALL pick a guide channel by: exact tvg-id of any of the channel's streams (preferring the guide from the same provider, then guide priority), then normalized display name, then a loose name match that also ignores words like "channel", "tv", "network".

#### Scenario: Name-only match
- **WHEN** a channel `Fox News` has no tvg-id and a guide lists `Fox News Channel HD`
- **THEN** the channel is matched to that guide channel

### Requirement: Manual matching
The system SHALL let the user search guide channels and assign one, set "no guide", or return to automatic matching.

#### Scenario: Manual choice kept
- **WHEN** the user assigns a guide channel and automatic matching runs
- **THEN** the user's choice is kept

### Requirement: Merged guide output
The system SHALL write `epg.xml` and `epg.xml.gz` containing a `<channel>` for every playlist channel, with ids equal to the playlist's `tvg-id`, and the programmes of each matched guide channel within `epg_days_past` before and `epg_days_future` after now. One guide channel MAY feed several playlist channels.

#### Scenario: Old programmes
- **WHEN** a programme ended before the past window
- **THEN** it is left out
