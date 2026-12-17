## ADDED Requirements

### Requirement: AI model settings
The system SHALL let the user choose an AI provider (off, Claude, or an OpenAI-compatible server), server URL, model and API key, store them in SQLite so they survive restarts, and SHALL NOT return the stored API key through the API.

#### Scenario: Key hidden
- **WHEN** an API key is saved and the settings are read back
- **THEN** the response says a key is set but does not contain it

#### Scenario: Key kept on save
- **WHEN** settings are saved with an empty API key field
- **THEN** the stored key is kept

### Requirement: AI suggestions
The system SHALL send channel names, groups, stream counts and health (and no stream URLs or credentials) to the configured model in batches, with an optional user instruction, and store the model's valid suggestions to hide, merge, regroup or rename channels as pending, each with a reason.

#### Scenario: Invalid suggestion skipped
- **WHEN** the model suggests a channel id that is not in the batch, or a merge with one channel
- **THEN** that suggestion is not stored

#### Scenario: AI off
- **WHEN** no provider is configured and the user asks for suggestions
- **THEN** the request is refused with a message pointing to Settings

### Requirement: Review before apply
The system SHALL change nothing until the user accepts a suggestion, and SHALL apply accepted suggestions through the same paths as manual edits so they persist across rebuilds and restarts. The user SHALL be able to dismiss suggestions.

#### Scenario: Accept a merge
- **WHEN** the user accepts a merge suggestion for channels A and B
- **THEN** B's streams move into A, B is removed, and the suggestion is marked applied

#### Scenario: Referenced channel gone
- **WHEN** the user accepts a suggestion whose channel no longer exists
- **THEN** nothing is changed and the suggestion is marked stale
