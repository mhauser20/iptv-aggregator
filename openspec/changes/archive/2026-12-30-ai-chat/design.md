# Design

## Loop

`POST /api/ai/chat {"message"}` appends the user message and runs a tool loop (at most 12 model calls) against the configured provider:

- Claude: `messages.create` with `tools`, the assistant `content` is stored as returned (thinking blocks included) and tool results go back as `tool_result` blocks. Low effort, default model as in Settings.
- OpenAI-compatible: `/chat/completions` with `tools` in function format; `tool_calls` are answered with `role: tool` messages. Ollama models without tool support just answer in text.

The provider's message list is stored in `ai_chat` (one row, JSON) with the provider name; switching provider starts a new chat. The UI shows only user and assistant text plus a change summary per reply.

## Tools

| tool | effect |
|---|---|
| `search_channels(query?, group?, health?, enabled?, limit≤200)` | read |
| `list_groups()` | read |
| `set_enabled(channel_ids, enabled)` | write |
| `set_group(channel_ids, group)` | write |
| `rename_channel(channel_id, name)` | write |
| `suggest_merge(channel_ids, reason)` | adds a pending `merge` suggestion |

Writes use the same columns and override flags as manual edits. Before each write the old values (`enabled`, `name`/`name_override`, `group_title`/`group_override`) are stored in `ai_changes(turn, channel_id, field, old_value, old_override)`. A reply stops writing once it has changed `ai_chat_max_changes` channels and tells the model so.

## Undo

`POST /api/ai/chat/undo` restores the stored values of the newest turn that has changes (skipping channels that no longer exist), deletes those rows and queues a rebuild.
