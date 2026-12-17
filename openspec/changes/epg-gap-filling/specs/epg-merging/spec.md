# Spec Delta

## MODIFIED Requirements

### Requirement: Automatic matching
For channels without manual guide choices, the system SHALL build a ranked list of guide channels, at most one per enabled guide source. Each guide source contributes its best candidate by: exact tvg-id of any of the channel's streams, then normalized display name, then a loose name match that also ignores words like "channel", "tv", "network". The list is ordered by match confidence (tvg-id match in the guide that came with the same provider as the stream, other tvg-id match, display name, loose name) and then by guide priority.

#### Scenario: Name-only match
- **WHEN** a channel `Fox News` has no tvg-id and a guide lists `Fox News Channel HD`
- **THEN** that guide channel is in the channel's list

#### Scenario: Several guides cover a channel
- **WHEN** the provider guide and an extra guide both have a channel matching `CNN`
- **THEN** the channel's list holds both, provider guide first

### Requirement: Manual matching
The system SHALL let the user view a channel's ranked guide list, add a guide channel found by search, remove one, move one up or down, set "no guide", or return to automatic matching. A manually edited list SHALL NOT be changed by automatic matching.

#### Scenario: Manual choice kept
- **WHEN** the user assigns a guide channel and automatic matching runs
- **THEN** the user's choice is kept

#### Scenario: Manual list kept
- **WHEN** the user reorders a channel's guides and automatic matching runs
- **THEN** the user's order is kept

#### Scenario: Back to automatic
- **WHEN** the user chooses automatic matching for a channel
- **THEN** the next rebuild replaces its list with the automatic one

### Requirement: Merged guide output
The system SHALL write `epg.xml` and `epg.xml.gz` containing a `<channel>` for every playlist channel, with ids equal to the playlist's `tvg-id`, and programmes within `epg_days_past` before and `epg_days_future` after now. For each channel, programmes from the first guide in its list are all included; programmes from each later guide are included only where they do not overlap a programme already included for that channel. One guide channel MAY feed several playlist channels.

#### Scenario: Old programmes
- **WHEN** a programme ended before the past window
- **THEN** it is left out

#### Scenario: Gap filled from second guide
- **WHEN** the first guide has programmes for today only and the second guide has today and tomorrow
- **THEN** the output has the first guide's programmes today and the second guide's programmes tomorrow, with no overlapping programmes

#### Scenario: Empty first guide
- **WHEN** the first guide has no programmes in the window for a channel
- **THEN** the channel's programmes come from the next guide in its list

#### Scenario: Partial overlap
- **WHEN** a second-guide programme overlaps the end of a first-guide programme
- **THEN** the second-guide programme is left out rather than trimmed
