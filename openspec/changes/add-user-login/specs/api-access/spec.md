# Spec Delta

## ADDED Requirements

### Requirement: Programs while login is on
While login is on, an API request from a program SHALL need a valid API key or, unless a key is required, `ADMIN_PASSWORD`. A user's name and password, or their login in the browser, SHALL NOT be accepted from programs. The API access panel SHALL say so.

#### Scenario: Open API closes
- **WHEN** login is on, `ADMIN_PASSWORD` is not set, and a script requests `/api/status` without a key
- **THEN** the answer is 401 and its `detail` says that an API key is needed

#### Scenario: Script with a key
- **WHEN** login is switched on and a script uses a valid key
- **THEN** it works as before

#### Scenario: Script with the admin password
- **WHEN** login is on, no key is required and a script sends the right `ADMIN_PASSWORD`
- **THEN** its API request is accepted, but the same login does not open the web UI page

## MODIFIED Requirements

### Requirement: Require a key
The system SHALL offer a setting that makes every API request from outside the web UI need a valid API key. While it is on, the admin password alone SHALL NOT be enough for such requests. It SHALL be off by default.

#### Scenario: No key sent
- **WHEN** a key is required and a script requests `/api/status` without one
- **THEN** the answer is 401 and its `detail` says that an API key is needed

#### Scenario: Default behavior
- **WHEN** neither switch was ever changed and login is off
- **THEN** requests without a key are accepted, or refused when `ADMIN_PASSWORD` is set and missing from the request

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
- **WHEN** `ADMIN_PASSWORD` is set, login is off, and a request for `/` carries only a valid key
- **THEN** the answer is 401

#### Scenario: Key and web UI page while login is on
- **WHEN** login is on and a request for `/` carries only a valid key
- **THEN** it is sent to the login page

### Requirement: Keys can't extend their own power
Requests made with a key SHALL NOT list, create, change or remove keys, and SHALL NOT change the two API switches. They SHALL NOT read or change users, logins or the login and provider settings.

#### Scenario: Full key creates a key
- **WHEN** a full key sends `POST /api/keys`
- **THEN** the answer is 403 and no key is created

#### Scenario: Full key changes a switch
- **WHEN** a full key sends `{"api_key_required": false, "test_workers": 2}` to `PUT /api/settings`
- **THEN** the answer is 403 and neither setting changes

#### Scenario: Full key creates a user
- **WHEN** a full key sends a request to create a user or to switch login off
- **THEN** the answer is 403 and nothing changes

### Requirement: Open web UI notice
The panel SHALL say when login is off and no admin password is set that anyone who can reach the server can open the web UI, and SHALL point to the login switch in Settings.

#### Scenario: No password
- **WHEN** login is off, `ADMIN_PASSWORD` is not set and the user opens the panel
- **THEN** the notice is shown

#### Scenario: Login on
- **WHEN** login is on
- **THEN** the notice is not shown
