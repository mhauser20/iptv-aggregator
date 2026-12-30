# http-api Specification

## Purpose

Lets people and programs discover, read and try every HTTP operation of the aggregator, and get understandable answers when a request is wrong.

## Requirements

### Requirement: Complete API description
The system SHALL serve a valid OpenAPI 3.1 document at `/openapi.json` that lists every API, health and player-output operation. Each operation SHALL have exactly one group, a summary, a description and a unique operation name. The web UI page itself SHALL NOT be listed.

#### Scenario: All operations listed
- **WHEN** a client reads `/openapi.json`
- **THEN** every `/api/...` operation, `/healthz`, `/playlist.m3u`, `/playlist.m3u8`, `/epg.xml`, `/epg.xml.gz`, `/play/{name}` and `/proxy/{name}` is present with a group, summary, description and unique operation name

#### Scenario: Document is valid
- **WHEN** the document is checked against the OpenAPI 3.1 specification
- **THEN** no errors are reported

### Requirement: Described requests
The description SHALL name and type every field an operation's request body accepts, say what each field does, list the allowed values where they are limited, and include an example body. Query and path parameters SHALL be described too.

#### Scenario: Adding a source
- **WHEN** a reader opens `POST /api/sources`
- **THEN** they see `name`, `type` (`m3u` or `xtream`) and `url` described as needed, the optional fields with their defaults, and an example body

#### Scenario: Special values explained
- **WHEN** a reader opens `PUT /api/settings`
- **THEN** the description explains that `output_token` set to `generate` creates a new token, and that `ai_api_key` is write-only and `clear` removes it

### Requirement: Described responses
The description SHALL state the fields and types of every JSON answer and the media type of every non-JSON answer, and SHALL list the error statuses each operation can return. Documented shapes SHALL match what the system really sends.

#### Scenario: Player outputs
- **WHEN** a reader opens `GET /play/{name}`
- **THEN** it is described as a 302 redirect to the best stream, with 401 for a bad token and 404 for an unknown channel

#### Scenario: Background work
- **WHEN** a reader opens an operation that queues work, such as `POST /api/jobs/{name}`
- **THEN** the description says that the answer comes before the work is finished and that progress is in `GET /api/status`

### Requirement: Login described
The description SHALL declare HTTP basic login for the admin operations and the `token` query parameter for the player outputs, say that each applies only when it is configured, and mark `/healthz` as open.

#### Scenario: Password set
- **WHEN** `ADMIN_PASSWORD` is set and the user enters it with the Authorize button on `/docs`
- **THEN** requests sent from the page are accepted

### Requirement: Interactive and reference pages
The system SHALL serve an interactive page at `/docs` that can send requests to the running app, and a reading page at `/redoc`. Both SHALL show the same description.

#### Scenario: Try a request
- **WHEN** the user runs `GET /api/status` from `/docs`
- **THEN** the page shows the live answer from this install

#### Scenario: Reach the docs from the web UI
- **WHEN** the user clicks "API docs" in the web UI header
- **THEN** `/docs` opens in a new tab

### Requirement: Documentation works without internet
The documentation pages SHALL load every script, style, font and image from the app itself and SHALL NOT contact any other host.

#### Scenario: Offline network
- **WHEN** `/docs` or `/redoc` is opened in a browser that can reach only the app
- **THEN** the full page renders and no request to another host succeeds or is needed

### Requirement: Documentation access
The documentation pages, their files and `/openapi.json` SHALL need the same login as the web UI. They SHALL NOT contain values from the install, such as tokens, passwords, provider addresses or channel names; examples SHALL use made-up values.

#### Scenario: Password set, no login
- **WHEN** `ADMIN_PASSWORD` is set and a request without login asks for `/docs`, `/redoc` or `/openapi.json`
- **THEN** the system answers 401

#### Scenario: No install data
- **WHEN** an access token and a source with a password are saved
- **THEN** neither value appears in `/openapi.json`

### Requirement: Readable request errors
The system SHALL answer an unusable request body with 400 and an invalid path or query parameter with 422. In both cases `detail` SHALL be a sentence naming the field, and `errors` SHALL list each problem. Submitted values SHALL NOT be repeated in the answer.

#### Scenario: Wrong type in a body
- **WHEN** a client sends `{"ids": ["x"]}` to `POST /api/groups/bulk`
- **THEN** the answer is 400, its `detail` names `ids`, and nothing is changed

#### Scenario: Missing field
- **WHEN** a client sends `{}` to `POST /api/streams/{sid}/move`
- **THEN** the answer is 400 and its `detail` names `channel_id`

#### Scenario: Category rule for an unknown source
- **WHEN** a client adds or replaces a category rule whose `source_id` does not exist
- **THEN** the answer is 400 and no rule is changed

#### Scenario: Invalid path id
- **WHEN** a client requests `/api/channels/abc`
- **THEN** the answer is 422 with a text `detail`

### Requirement: Unknown ids when changing streams
The system SHALL answer 404 with a text `detail`, and change nothing, when a stream detach, stream move or channel merge names a stream or target channel that does not exist.

#### Scenario: Detach an unknown stream
- **WHEN** a client posts to `/api/streams/999/detach` and stream 999 does not exist
- **THEN** the answer is 404

#### Scenario: Move to an unknown channel
- **WHEN** a client moves an existing stream to a channel that does not exist
- **THEN** the answer is 404 and the stream stays where it was

### Requirement: Existing clients keep working
Describing the API SHALL NOT change paths, successful answers, or which working requests are accepted. Unknown body fields SHALL still be ignored, and an update SHALL still change only the fields that were sent.

#### Scenario: Partial update
- **WHEN** a client sends only `{"enabled": false}` to `PUT /api/channels/{cid}`
- **THEN** the channel is switched off and its name, group, logo and number are unchanged

#### Scenario: Form-style values
- **WHEN** the web UI sends a channel number as `"50"`, or as `""` to clear it
- **THEN** the number is saved as 50, or cleared

### Requirement: Written API guide
The project SHALL include an API guide covering login, the access token, background jobs, errors, and working examples for adding a source, finding and hiding channels, testing streams, and reading the playlist. The interactive page SHALL link to it.

#### Scenario: Follow an example
- **WHEN** a user copies the guide's example for hiding a channel, with their own address and channel id
- **THEN** it works as written
