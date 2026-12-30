# plex-live-tv Specification

## Purpose

Makes the merged channels available as Live TV in the user's Plex server and keeps Plex up to date without manual work.

## Requirements

### Requirement: Tuner for Plex
While Plex support is on, the system SHALL answer as an HDHomeRun network tuner under a secret address, with a lineup of the channels chosen for Plex. With a wrong secret, or while Plex support is off, it SHALL answer 404. The admin password, API settings, API keys and playlist token SHALL NOT affect the tuner.

#### Scenario: Lineup
- **WHEN** Plex reads the tuner's lineup
- **THEN** it gets each chosen channel's number, name and stream address

#### Scenario: Protected install
- **WHEN** an admin password and playlist token are set and the API is off
- **THEN** Plex can still use the tuner

#### Scenario: Wrong secret
- **WHEN** a request uses another secret
- **THEN** the answer is 404

### Requirement: Stable channel numbers
A channel SHALL keep its number in Plex when other channels are added, removed, hidden or renamed. A number the user sets by hand SHALL be used.

#### Scenario: New channel sorts first
- **WHEN** a new channel sorts before all others in the playlist
- **THEN** the numbers of the existing channels in Plex don't change

#### Scenario: Hidden for a while
- **WHEN** a channel is switched off and later on again
- **THEN** it has the same number as before

### Requirement: Guide for Plex
The system SHALL serve Plex a guide in which every lineup channel appears under its number, with placeholder programmes when it has no guide data.

#### Scenario: Channel without guide
- **WHEN** a channel in the lineup has no guide data
- **THEN** its programmes carry the channel's name

### Requirement: Connect to Plex
The user SHALL be able to sign in with their Plex account, choose one of their servers and connect it, or enter a server address and token by hand. The token SHALL never be returned by the API.

#### Scenario: First connect
- **WHEN** the user signs in and connects a server
- **THEN** the tuner, its guide and all chosen channels are set up in Plex without steps in Plex

#### Scenario: Server not reachable
- **WHEN** the server doesn't answer or refuses the token
- **THEN** the user is told why and nothing is saved as connected

### Requirement: Automatic sync
After every change to channels or guides the system SHALL bring Plex's channel map in line with the lineup, without the user opening this app or Plex. It SHALL confirm the result by reading the map back.

#### Scenario: New channel
- **WHEN** a source refresh brings a new channel
- **THEN** it is enabled and mapped to its guide in Plex

#### Scenario: Removed channel
- **WHEN** a channel leaves the lineup
- **THEN** it is no longer enabled in Plex and the others stay

#### Scenario: Nothing changed
- **WHEN** neither the lineup nor the guide changed
- **THEN** nothing is written to Plex

#### Scenario: Plex ignores the map
- **WHEN** Plex accepts the request but its map doesn't change
- **THEN** the sync counts as failed, the reason is shown, and it is tried again

#### Scenario: Plex is down
- **WHEN** Plex can't be reached
- **THEN** the sync is retried by itself, at least once an hour, until it works

#### Scenario: Other tuners
- **WHEN** the Plex server has other tuners
- **THEN** they are never changed

#### Scenario: Empty lineup
- **WHEN** the lineup is empty
- **THEN** nothing is sent, and the panel says so

### Requirement: Choose channels for Plex
The user SHALL be able to limit Plex to selected playlist groups and to a number of channels. Channels already in Plex SHALL come before new ones when the limit is reached, and the panel SHALL say how many were left out.

#### Scenario: Limit reached
- **WHEN** 500 channels are chosen and the limit is 480
- **THEN** 480 are sent and the panel says that 20 were left out

### Requirement: Watching through the tuner
The system SHALL send the channel's best stream as MPEG-TS without converting it, take the next stream when one fails or stops, and never use more connections to a source than its limit.

#### Scenario: First stream dead
- **WHEN** a channel's best stream doesn't open
- **THEN** Plex gets the next one

#### Scenario: All connections in use
- **WHEN** every source of the channel is at its limit
- **THEN** the answer is 503 and says that all tuners are in use

#### Scenario: Stop watching
- **WHEN** Plex closes the stream
- **THEN** the connection is free again

### Requirement: Remove from Plex
The user SHALL be able to remove the tuner from Plex after a confirmation that names the loss of its recording schedules.

#### Scenario: Remove
- **WHEN** the user confirms
- **THEN** only this app's tuner and DVR are deleted in Plex and syncing stops

### Requirement: Plex settings survive restarts
The connection, options, channel numbers and tuner identity SHALL be stored in the data directory.

#### Scenario: Container restart
- **WHEN** the LXC restarts
- **THEN** Plex keeps working with the same tuner and numbers, and syncing continues
