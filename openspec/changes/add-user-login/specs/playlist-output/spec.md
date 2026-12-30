# Spec Delta

## MODIFIED Requirements

### Requirement: Access control
When `output_token` is set, playlist, guide, play and proxy endpoints SHALL require `?token=` and the playlist SHALL carry the token in its links. When login is on, the UI SHALL require a user's login. When login is off and `ADMIN_PASSWORD` is set, the UI SHALL require HTTP basic auth, and the API SHALL require HTTP basic auth or a valid API key. Users, login settings, API keys and API settings SHALL NOT affect the playlist, guide, play and proxy endpoints.

#### Scenario: Missing token
- **WHEN** `output_token` is set and a request to `/playlist.m3u` has no token
- **THEN** the server answers 401

#### Scenario: API key on a player link
- **WHEN** `output_token` is set and a request to `/playlist.m3u` has a valid API key but no token
- **THEN** the server answers 401

#### Scenario: Player while login is on
- **WHEN** login is switched on and a player loads the playlist, guide and a channel with its existing links
- **THEN** they work as before, and so does the tuner in Plex
