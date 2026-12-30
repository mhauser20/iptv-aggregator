# api-access Specification

## Purpose
Lets the user decide which scripts and programs may use the aggregator's HTTP API, and with how much power, without affecting the web UI or the IPTV player.

## Requirements

### Requirement: Switch the API off
The system SHALL offer a setting that turns the API off for everything except the web UI. While it is off, API requests from other programs and the pages `/docs`, `/redoc` and `/openapi.json` SHALL answer 403 with a text `detail`, even with a valid key or password. The API SHALL be on by default.

#### Scenario: Script while the API is off
- **WHEN** the API is off and a script requests `/api/channels` with a valid key
- **THEN** the answer is 403 and its `detail` says that the API is switched off in Settings

#### Scenario: Web UI while the API is off
- **WHEN** the API is off and the user works in the web UI
- **THEN** every tab works, including Settings, where the API can be switched on again

#### Scenario: Player while the API is off
- **WHEN** the API is off and the player loads the playlist, guide and a channel
- **THEN** they work as before, and `/healthz` answers 200

#### Scenario: Docs link
- **WHEN** the user switches the API off
- **THEN** the "API docs" link disappears from the header until it is switched on

### Requirement: Require a key
The system SHALL offer a setting that makes every API request from outside the web UI need a valid API key. While it is on, the admin password alone SHALL NOT be enough for such requests. It SHALL be off by default.

#### Scenario: No key sent
- **WHEN** a key is required and a script requests `/api/status` without one
- **THEN** the answer is 401 and its `detail` says that an API key is needed

#### Scenario: Default behavior
- **WHEN** neither switch was ever changed
- **THEN** requests without a key are accepted or refused exactly as before this change

#### Scenario: Required without any key
- **WHEN** the user turns on "Require an API key" and no usable key exists
- **THEN** the setting is saved, the panel says that no program can use the API until a key is created, and the web UI keeps working

### Requirement: Use a key
The system SHALL accept an API key in the `X-API-Key` header or as `Authorization: Bearer`, in place of the admin password, for `/api/...` and `/openapi.json`. A key SHALL NOT open the web UI page. A request from outside the web UI with an unknown, switched-off or expired key SHALL answer 401, even when no key is required.

#### Scenario: Key instead of password
- **WHEN** `ADMIN_PASSWORD` is set and a script sends only a valid key
- **THEN** its API request is accepted

#### Scenario: Wrong key on an open API
- **WHEN** no password is set, no key is required and a script sends an unknown key
- **THEN** the answer is 401

#### Scenario: Key and web UI page
- **WHEN** `ADMIN_PASSWORD` is set and a request for `/` carries only a valid key
- **THEN** the answer is 401

### Requirement: Create and remove keys
The user SHALL be able to create a key with a name, an access level and an optional expiry, and to remove it. The full key SHALL be returned only in the answer that creates it. Afterwards the system SHALL show only its first characters, and SHALL NOT store the key in a form from which it can be recovered.

#### Scenario: Create a key
- **WHEN** the user creates a key named "Home Assistant"
- **THEN** the panel shows the full key once with a Copy button and says that it won't be shown again

#### Scenario: Key later
- **WHEN** the list of keys is read, or the database file is inspected
- **THEN** the full key does not appear

#### Scenario: Remove a key
- **WHEN** the user removes a key and confirms
- **THEN** the next request with it answers 401

### Requirement: Change a key
The user SHALL be able to rename a key, change its access level, and switch it off and on again without replacing it.

#### Scenario: Switch off for a while
- **WHEN** the user switches a key off and later on again
- **THEN** requests with it answer 401 in between and work afterwards

### Requirement: Read-only and full access
A read-only key SHALL be able to read and SHALL answer 403 for every request that could change something. A full key SHALL be able to use every operation except those that control API access.

#### Scenario: Read-only key changes something
- **WHEN** a read-only key sends `PUT /api/channels/{cid}`
- **THEN** the answer is 403, its `detail` says that the key is read only, and nothing changes

#### Scenario: What reading includes
- **WHEN** the user picks an access level
- **THEN** the panel says that read-only keys can still see stream links, which may contain provider logins, and the playlist token

### Requirement: Keys can't extend their own power
Requests made with a key SHALL NOT list, create, change or remove keys, and SHALL NOT change the two API switches.

#### Scenario: Full key creates a key
- **WHEN** a full key sends `POST /api/keys`
- **THEN** the answer is 403 and no key is created

#### Scenario: Full key changes a switch
- **WHEN** a full key sends `{"api_key_required": false, "test_workers": 2}` to `PUT /api/settings`
- **THEN** the answer is 403 and neither setting changes

### Requirement: Expiring keys
A key created with a lifetime SHALL stop working when it ends. Expired keys SHALL stay in the list, marked as expired, until removed.

#### Scenario: Expired key
- **WHEN** a key's lifetime has ended and a script uses it
- **THEN** the answer is 401 and its `detail` says that the key has expired

### Requirement: Last use
The system SHALL show for each key when it was last used and from which network address, accurate to about a minute, or that it was never used. Recording this SHALL NOT delay or fail the request.

#### Scenario: Unused key
- **WHEN** a key was created and never used
- **THEN** the list shows "never"

#### Scenario: Used key
- **WHEN** a script used a key five minutes ago
- **THEN** the list shows about that time and the script's address

### Requirement: Open web UI notice
The panel SHALL say when no admin password is set that anyone who can reach the server can open the web UI, and how to set a password.

#### Scenario: No password
- **WHEN** `ADMIN_PASSWORD` is not set and the user opens the panel
- **THEN** the notice is shown

### Requirement: Keys in the API documentation
The API description SHALL list the key as a way to log in, and requests tried from `/docs` SHALL be treated like those of any other program, so that keys and switches can be tested there.

#### Scenario: Try a read-only key
- **WHEN** the user enters a read-only key with the Authorize button on `/docs` and tries a delete
- **THEN** the page shows the 403 answer

### Requirement: API access survives restarts
The switches and keys SHALL be stored in the data directory, and web UI pages that are open during a restart SHALL keep working afterwards.

#### Scenario: Container restart
- **WHEN** the API is set to require a key, two keys exist and the LXC restarts
- **THEN** both switches, the keys, their access, expiry and last use are unchanged, and the same keys still work
