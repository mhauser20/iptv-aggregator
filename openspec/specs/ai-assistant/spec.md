# ai-assistant Specification

## Purpose
Help the user clean up a large channel list with an AI model of their choice, hosted or local, through reviewed suggestions and a chat whose changes can be undone.

## Requirements

### Requirement: AI chat
The system SHALL offer a chat with the configured model that can search channels and groups, enable or disable channels, move channels to a group and rename channels, applying those changes through the same paths as manual edits. Merges requested in chat SHALL become pending suggestions instead of running. The conversation SHALL persist across restarts until the user starts a new chat.

#### Scenario: Hide by request
- **WHEN** the user asks the chat to hide channels and the model calls `set_enabled` for them
- **THEN** those channels are disabled and the reply lists the change

#### Scenario: Merge from chat
- **WHEN** the model calls `suggest_merge`
- **THEN** a pending merge suggestion is added and no channels are merged

#### Scenario: Change limit
- **WHEN** a single reply tries to change more channels than `ai_chat_max_changes`
- **THEN** the extra changes are refused and the model is told why

### Requirement: Undo chat changes
The system SHALL record the previous values of every channel the chat changes and let the user undo the changes of the most recent reply that made changes.

#### Scenario: Undo
- **WHEN** the chat renamed a channel and the user presses Undo
- **THEN** the channel gets its previous name and override state back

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

### Requirement: Fit the model's context window
The system SHALL keep AI requests within the model's context window when it is known, learn the window from a server's "request too long" error when it is not, store it in SQLite, and retry with smaller requests so that every channel is still covered.

#### Scenario: Small local model
- **WHEN** the model server refuses a suggestions request as longer than its 4096-token context
- **THEN** 4096 is saved as the context size, the batch is split and retried, and later batches are sized to fit

#### Scenario: Long chat
- **WHEN** the chat history no longer fits the context window
- **THEN** the oldest whole turns are left out of the request

#### Scenario: Model changed
- **WHEN** the user picks a different model or server
- **THEN** the learned context size is reset to unknown
