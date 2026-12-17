# Spec Delta

## ADDED Requirements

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
