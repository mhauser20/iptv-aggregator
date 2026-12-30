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
Unless the user overrode them, the system SHALL set a channel's name, group and logo to the most common value among its streams, ties going to the higher-priority source; names are cleaned of prefix and quality tags, and the group is taken from each stream's output group after category rules are applied.

#### Scenario: Clearing an override
- **WHEN** the user clears a name, group or logo
- **THEN** the automatic value returns on the next rebuild

#### Scenario: Group from mapped categories
- **WHEN** a channel's streams are in `SPORTS` and `US Sports` and both map to `Sports`
- **THEN** the channel's automatic group is `Sports`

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

### Requirement: Guide-based matching
When `merge_by_epg` is on, the system SHALL merge channels whose guide match is the same guide channel (same guide source and channel id), counting only tvg-id matches, exact display-name matches and manual guide choices. The merge SHALL behave like a manual merge, so it persists across refreshes.

#### Scenario: Different names, same guide channel
- **WHEN** `Fox News` and `FNC` have no tvg-id, the guide channel `FoxNews.us` lists both names, and the setting is on
- **THEN** they become one channel with both channels' streams

#### Scenario: Merge survives refresh
- **WHEN** two channels were merged by guide and sources are refreshed
- **THEN** they remain one channel with the same id

#### Scenario: Setting off
- **WHEN** `merge_by_epg` is off
- **THEN** channels matched to the same guide channel stay separate

#### Scenario: Loose match does not merge
- **WHEN** two channels match the same guide channel only through the loose name match
- **THEN** they stay separate

#### Scenario: Manual guide choice merges
- **WHEN** the user assigns a channel the same guide channel another channel matched by tvg-id
- **THEN** the two channels are merged on the next rebuild

### Requirement: Guide merge keeps feeds apart
The system SHALL NOT merge channels by guide when their names carry different timeshift tags (`+1`, `+2`, …) or different regional feed words (`East`, `West`, `Pacific`, `Mountain`, `Central`).

#### Scenario: Timeshift channel shares a guide
- **WHEN** `Channel 4` and `Channel 4 +1` match the same guide channel
- **THEN** they stay separate

#### Scenario: Regional feed shares a guide
- **WHEN** `ESPN` and `ESPN West` match the same guide channel
- **THEN** they stay separate

### Requirement: Guide merge target
The surviving channel SHALL be the enabled one when only some are enabled, then one with a manual name or guide choice, then the oldest. It keeps its own name, number, group, logo, enable state and guide choice.

#### Scenario: Enabled channel survives
- **WHEN** a disabled channel and an enabled channel match the same guide channel
- **THEN** the enabled channel survives and holds both channels' streams

### Requirement: Hand-built channels are not merged by guide
The system SHALL NOT merge a channel by guide when every one of its streams was placed there by the user (split or moved).

#### Scenario: Split from a guide-merged channel
- **WHEN** the user splits a stream out of a channel that was merged by guide and the rebuild runs
- **THEN** the split stream stays in its own channel
