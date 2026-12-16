# channel-filtering Specification

## Purpose
Let the user drop categories and channels they don't want before anything reaches the player.

## Requirements

### Requirement: Category filter per source
The system SHALL list each source's categories with stream counts and let the user enable or disable them, singly or in bulk. Streams in disabled categories SHALL NOT form or join channels.

#### Scenario: New categories
- **WHEN** a refresh finds a category not seen before
- **THEN** it starts enabled or disabled according to the source's `new_groups_enabled`

### Requirement: Name filters
The system SHALL drop streams whose name matches any enabled case-insensitive regular expression in the name filter list, and SHALL reject invalid expressions when they are added.

#### Scenario: Matching stream dropped
- **WHEN** a name filter `24/7` exists and a stream is named `US: ESPN 24/7 Replay`
- **THEN** the stream forms no channel

### Requirement: Channel enable state
The system SHALL let the user enable or disable single channels or selections, and new channels SHALL start enabled or disabled according to `new_channels_enabled`. Disabled channels are left out of the playlist and guide.

#### Scenario: Disabled channel
- **WHEN** the user disables a channel
- **THEN** it is absent from the playlist and the guide
