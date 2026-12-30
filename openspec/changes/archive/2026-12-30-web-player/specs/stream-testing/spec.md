# Spec Delta

## ADDED Requirements

### Requirement: Tests give way to the web player
Stream tests SHALL count the web player's connections towards each source's `max_connections`. When the player holds all of them, the test SHALL skip the stream and leave its recorded status unchanged.

#### Scenario: Watching during a scheduled test
- **WHEN** a source allows 1 connection, one of its channels is being watched, and a test run starts
- **THEN** that source's streams are skipped, other sources are tested, and the channel keeps playing
