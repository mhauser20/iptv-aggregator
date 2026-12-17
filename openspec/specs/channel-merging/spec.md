# channel-merging Specification

## Purpose
Turn the same channel offered by several providers (or several times by one provider) into one channel with multiple streams, while keeping distinct channels apart and preserving the user's manual corrections.

## Requirements

### Requirement: Name-based matching
The system SHALL treat streams as the same channel when their normalized names are equal. Normalization lowercases, removes accents, removes known country/language/region prefix tags (`US:`, `|US|`, `[UK]`, `USA ▎`, repeatable), removes quality/technical words (HD, FHD, UHD, 4K, HEVC, 1080p, 50fps, backup, raw, …) and punctuation.

#### Scenario: Provider naming variants
- **WHEN** streams are named `US: CNN HD`, `|US| CNN FHD` and `CNN (1080p)`
- **THEN** they belong to one channel

#### Scenario: Distinct variants stay apart
- **WHEN** streams are named `Channel 4` and `Channel 4 +1`, or `ESPN` and `ESPN (East)`
- **THEN** they belong to different channels

#### Scenario: Unknown prefix
- **WHEN** a name starts with a word that is not a known country tag, such as `SKY: Sports`
- **THEN** the word is kept as part of the name

#### Scenario: Country prefix setting off
- **WHEN** `strip_country_prefix` is false
- **THEN** country tags are kept in the match key

### Requirement: tvg-id matching
When `merge_by_tvg_id` is on, the system SHALL also join streams that share a non-placeholder tvg-id (case-insensitive; empty, `none`, `null`, `0` and similar are ignored).

#### Scenario: Different names, same tvg-id
- **WHEN** `CNN` and `Cable News Network` both carry tvg-id `cnn.us` and the setting is on
- **THEN** they belong to one channel

### Requirement: Stable channel identity
The system SHALL keep a channel's id across rebuilds by remembering every match key that resolved to it, so names, numbers, groups, logos, enable state and guide choices persist.

#### Scenario: Rename survives refresh
- **WHEN** the user renames a channel and sources are refreshed
- **THEN** the channel keeps the same id and the user's name

### Requirement: Automatic channel attributes
Unless the user overrode them, the system SHALL set a channel's name, group and logo to the most common value among its streams, ties going to the higher-priority source; names are cleaned of prefix and quality tags.

#### Scenario: Clearing an override
- **WHEN** the user clears a name, group or logo
- **THEN** the automatic value returns on the next rebuild

### Requirement: Manual merge and split
The system SHALL let the user merge channels (streams and match keys move to the target), split a stream into its own channel, and move a stream to another existing channel. A split or moved stream is pinned to its channel and skips automatic matching until unpinned.

#### Scenario: Split stream stays split
- **WHEN** the user splits a stream out and sources are refreshed
- **THEN** the stream remains in its own channel

#### Scenario: Moved stream stays put
- **WHEN** the user moves a stream to another channel and sources are refreshed
- **THEN** the stream remains in the channel it was moved to

#### Scenario: Unpinning returns a stream to automatic matching
- **WHEN** the user unpins a split or moved stream
- **THEN** the next rebuild places it by automatic matching again

### Requirement: Empty channel cleanup
The system SHALL let the user delete, in one action, every channel that no longer has any streams, and report how many were deleted.

#### Scenario: Channel whose streams all disappeared
- **WHEN** a channel's streams have all been removed by source refreshes and the user runs cleanup
- **THEN** that channel is deleted and channels with streams are untouched
