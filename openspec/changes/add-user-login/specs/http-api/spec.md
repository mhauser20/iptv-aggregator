# Spec Delta

## MODIFIED Requirements

### Requirement: Complete API description
The system SHALL serve a valid OpenAPI 3.1 document at `/openapi.json` that lists every API, health and player-output operation. Each operation SHALL have exactly one group, a summary, a description and a unique operation name. The web UI page itself, the login page and the pages a browser passes through to sign in with an outside provider SHALL NOT be listed.

#### Scenario: All operations listed
- **WHEN** a client reads `/openapi.json`
- **THEN** every `/api/...` operation, `/healthz`, `/playlist.m3u`, `/playlist.m3u8`, `/epg.xml`, `/epg.xml.gz`, `/play/{name}` and `/proxy/{name}` is present with a group, summary, description and unique operation name

#### Scenario: Document is valid
- **WHEN** the document is checked against the OpenAPI 3.1 specification
- **THEN** no errors are reported

### Requirement: Login described
The description SHALL declare HTTP basic login for the admin operations and the `token` query parameter for the player outputs, say that each applies only when it is configured, and mark `/healthz` as open. It SHALL say what programs need while login is on, and which operations only work from the web UI.

#### Scenario: Password set
- **WHEN** `ADMIN_PASSWORD` is set and the user enters it with the Authorize button on `/docs`
- **THEN** requests sent from the page are accepted

#### Scenario: Login on
- **WHEN** login is on and a reader opens `/docs`
- **THEN** the introduction says that programs need an API key or `ADMIN_PASSWORD`, not a user's password

### Requirement: Documentation access
The documentation pages, their files and `/openapi.json` SHALL need the same login as the web UI; while login is on, admins and editors SHALL be able to open them and viewers SHALL NOT. They SHALL NOT contain values from the install, such as tokens, passwords, provider addresses or channel names; examples SHALL use made-up values.

#### Scenario: Password set, no login
- **WHEN** login is off, `ADMIN_PASSWORD` is set and a request without login asks for `/docs`, `/redoc` or `/openapi.json`
- **THEN** the system answers 401

#### Scenario: Login on, not logged in
- **WHEN** login is on and a browser without a login opens `/docs`
- **THEN** it is sent to the login page

#### Scenario: Login on, viewer
- **WHEN** a viewer opens `/docs`
- **THEN** the answer is 403, and the web UI shows them no link to it

#### Scenario: No install data
- **WHEN** an access token and a source with a password are saved
- **THEN** neither value appears in `/openapi.json`
