# Spec Delta

## MODIFIED Requirements

### Requirement: Automatic channel attributes
Unless the user overrode them, the system SHALL set a channel's name, group and logo to the most common value among its streams, ties going to the higher-priority source; names are cleaned of prefix and quality tags, and the group is taken from each stream's output group after category rules are applied.

#### Scenario: Clearing an override
- **WHEN** the user clears a name, group or logo
- **THEN** the automatic value returns on the next rebuild

#### Scenario: Group from mapped categories
- **WHEN** a channel's streams are in `SPORTS` and `US Sports` and both map to `Sports`
- **THEN** the channel's automatic group is `Sports`
