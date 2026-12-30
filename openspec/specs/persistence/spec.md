# persistence Specification

## Purpose
Keep everything the user has set up across restarts, and pick up scheduled work that a restart interrupted.

## Requirements

### Requirement: Options survive restarts
The system SHALL store every user option and every piece of user data (settings, access token, sources with credentials, guide sources, category toggles, name filters, channel edits, stream preferences, stream test results) in the data directory, so that stopping and starting the app or its container, including an unclean stop, leaves them unchanged.

#### Scenario: Container restart
- **WHEN** the user saves settings, adds a source and a filter, turns off a category and renames a channel, then the LXC restarts
- **THEN** after startup the settings, source, filter, category state and channel name are the same as before

#### Scenario: Unclean stop
- **WHEN** the app is killed without a clean shutdown right after the user saves a setting
- **THEN** the saved setting is there after the next start

### Requirement: Interrupted work resumes
The system SHALL resume scheduled work that a restart interrupted, without user action.

#### Scenario: Stream test cut off
- **WHEN** a scheduled stream test run is in progress and the app restarts
- **THEN** the scheduler starts a new run after startup instead of waiting a full test interval

#### Scenario: First refresh cut off
- **WHEN** a source or guide was added but its first refresh never finished, and its refresh interval is 0
- **THEN** it is refreshed once after startup
