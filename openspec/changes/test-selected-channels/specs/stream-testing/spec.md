## MODIFIED Requirements

### Requirement: Test scheduling and scopes
The system SHALL test streams of enabled channels every `test_interval_hours` (0 disables) and on demand, with scopes: enabled channels, all streams, untested streams, one channel, selected channels, one stream. Least recently checked streams go first.

#### Scenario: Interval reached
- **WHEN** `test_interval_hours` has passed since the last scheduled run
- **THEN** streams of enabled channels are tested

#### Scenario: Selected channels
- **WHEN** the user selects several channels on the Channels tab and presses "Test selected"
- **THEN** every active stream of those channels, enabled or not, is tested in one background job within the usual connection limits, and the outputs are rebuilt afterwards
