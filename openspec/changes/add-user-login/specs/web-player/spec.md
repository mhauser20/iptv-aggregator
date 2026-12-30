# Spec Delta

## MODIFIED Requirements

### Requirement: Remembered view
The layout, the channels in the tiles, the sound tile and the volume SHALL survive page reloads and restarts of the app. While login is on, each user SHALL have their own. Opening the page SHALL NOT start playback by itself.

#### Scenario: Restart
- **WHEN** the user has 4 tiles set up and the app restarts
- **THEN** the Watch tab shows the same 4 channels, and Resume plays them

#### Scenario: Two users
- **WHEN** login is on and one user changes their tiles
- **THEN** another user's Watch tab is unchanged

#### Scenario: First visit of a user
- **WHEN** a user opens the Watch tab for the first time after login was switched on
- **THEN** it starts with the layout that was shared before
