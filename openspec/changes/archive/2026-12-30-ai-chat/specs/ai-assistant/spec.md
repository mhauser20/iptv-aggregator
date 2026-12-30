## ADDED Requirements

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
