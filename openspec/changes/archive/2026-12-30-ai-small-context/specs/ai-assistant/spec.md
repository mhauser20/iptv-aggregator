## ADDED Requirements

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
