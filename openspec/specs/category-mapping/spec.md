# category-mapping Specification

## Purpose
Give the playlist one clean set of groups no matter how each provider names its categories, and let the user control the order those groups appear in.

## Requirements

### Requirement: Category rules
The system SHALL keep an ordered list of category rules. A rule has a match (exact category name, or a case-insensitive regular expression), an optional source it applies to, and an action: map to a named output group, or drop. For each stream, the first matching rule applies; a stream that no rule matches keeps its provider category as its output group.

#### Scenario: Several provider names into one group
- **WHEN** rules map `SPORTS` (source B) and `US Sports` (source A) to `Sports`
- **THEN** streams from both categories have the output group `Sports`

#### Scenario: Regex rule
- **WHEN** a rule maps `(?i)^(\|?us\|?\s*)?news` to `News`
- **THEN** categories `US News` and `|US| NEWS` map to `News`

#### Scenario: Drop rule
- **WHEN** a rule with action drop matches `Adult`
- **THEN** streams in that category form no channels

#### Scenario: Rule order
- **WHEN** two rules match the same category
- **THEN** only the earlier rule applies

#### Scenario: Invalid regex
- **WHEN** the user saves a rule with an invalid regular expression
- **THEN** the rule is rejected with the error

### Requirement: Category suggestions
The system SHALL suggest output groups by grouping provider categories whose names normalize to the same key (country tags, quality words, decoration characters and case removed), proposing the most readable name. The user SHALL be able to accept a suggestion, which creates exact-name rules for its categories.

#### Scenario: Suggestion accepted
- **WHEN** categories `SPORTS`, `US Sports` and `|US| SPORTS HD` exist and the user accepts the suggested `Sports` group
- **THEN** exact-name rules map all three to `Sports`

### Requirement: Output group order
The system SHALL let the user order output groups. The playlist lists channels group by group in that order, groups not yet ordered come after ordered ones alphabetically, and automatic channel numbers follow the same order.

#### Scenario: Group moved to top
- **WHEN** the user moves `News` above `Sports`
- **THEN** News channels get lower automatic numbers than Sports channels and appear first in the playlist

### Requirement: Rules apply to future channels
Rule changes SHALL apply on the next rebuild to all existing and future streams, so channels added by later refreshes land in the mapped group without manual edits.

#### Scenario: New channel after refresh
- **WHEN** a provider adds a channel to its `SPORTS` category and a rule maps `SPORTS` to `Sports`
- **THEN** the new channel appears in `Sports` after the refresh
