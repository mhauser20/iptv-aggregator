# web-player Specification

## Purpose
Let the user watch channels in the browser, one or several at a time, without exceeding the connection limits providers enforce.

## Requirements

### Requirement: Watch channels in the web UI
The web UI SHALL have a Watch tab that lists the playlist's channels with search and group filter and plays a chosen channel in the browser, without other software. Channels and single streams SHALL also be playable from the Channels tab.

#### Scenario: Play a channel
- **WHEN** the user clicks a channel in the list
- **THEN** its best playable stream plays in the active tile, with its name and the current programme if its guide has one

#### Scenario: Play one stream
- **WHEN** the user presses Play on one stream in the channel dialog
- **THEN** exactly that stream plays, with no switch to another one

### Requirement: Multiview
The player SHALL offer 1, 2, 4, 6 and 9 tiles that play different channels at the same time. At most one tile SHALL have sound.

#### Scenario: Move the sound
- **WHEN** two tiles play and the user clicks the silent one
- **THEN** that tile has the sound and the other is silent

#### Scenario: Smaller layout
- **WHEN** the user switches to a layout with fewer tiles
- **THEN** channels that no longer fit are stopped and their connections freed

### Requirement: Browser-compatible video
The server SHALL deliver video that current browsers play. It SHALL copy the video when it is 8-bit 4:2:0 H.264, and otherwise convert it to H.264 no higher than `player_convert_height`. At most `player_max_conversions` conversions SHALL run at once.

#### Scenario: H.264 source
- **WHEN** a channel's stream is H.264 with AC-3 audio
- **THEN** the video is copied and only the audio is converted

#### Scenario: HEVC source
- **WHEN** a channel only has a 4K HEVC stream
- **THEN** it plays as H.264 at the chosen height

#### Scenario: Recorded codec is wrong
- **WHEN** a stream recorded as H.264 now sends HEVC
- **THEN** it is converted anyway

#### Scenario: Conversion limit reached
- **WHEN** the allowed number of conversions is running and a channel has only streams that need one
- **THEN** it doesn't play and the tile says that the limit is reached

### Requirement: Provider connections
Watching SHALL never open more connections to a source than its `max_connections`, counting stream tests. Viewers of the same channel SHALL share one connection.

#### Scenario: Source is full
- **WHEN** a source allows 1 connection, a channel from it is playing, and the user starts a second channel that has a stream from another source
- **THEN** the second channel plays from the other source

#### Scenario: No source has room
- **WHEN** the second channel has no other source
- **THEN** its tile names the source and its limit, and the first channel keeps playing

#### Scenario: Same channel twice
- **WHEN** two browsers play the same channel
- **THEN** one connection to the provider is open

### Requirement: Stop when nobody watches
A channel's provider connection SHALL be closed when its last viewer stops, closes the page, or has not been heard from for 90 seconds, and when the app stops.

#### Scenario: Browser crash
- **WHEN** a browser disappears without a word
- **THEN** its channels are stopped within two minutes

### Requirement: Failover while watching
The player SHALL switch to the channel's next stream when the current one can't be opened, drops, or sends nothing for 20 seconds, and SHALL say why when no stream is left.

#### Scenario: Best stream is down
- **WHEN** the best stream answers with an error
- **THEN** the next stream plays without the user doing anything

#### Scenario: All streams fail
- **WHEN** every stream of a channel fails
- **THEN** the tile shows the reason without any provider link or login

### Requirement: Remembered view
The layout, the channels in the tiles, the sound tile and the volume SHALL survive page reloads and restarts of the app. Opening the page SHALL NOT start playback by itself.

#### Scenario: Restart
- **WHEN** the user has 4 tiles set up and the app restarts
- **THEN** the Watch tab shows the same 4 channels, and Resume plays them

### Requirement: Player access
Player operations SHALL follow the same access rules as the rest of the API, and only network streams SHALL be opened.

#### Scenario: Local file in a playlist
- **WHEN** an imported playlist contains a `file://` link as a channel
- **THEN** the player refuses to open it
