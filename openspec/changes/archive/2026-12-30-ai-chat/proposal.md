# Proposal

## Why

Second half of mike's "both, suggestions first" choice for the AI assistant: a chat box where he can ask in plain words ("hide all the Spanish sports channels", "move every HBO channel to Movies") and the AI does it, instead of reviewing a list.

## What Changes

- A chat panel on the Channels tab, under AI suggestions, using the model set in Settings → AI assistant (Claude or an OpenAI-compatible local model).
- The AI can look things up (search channels by name, group, health, enabled state; list groups) and act: enable/disable channels, move channels to a group, rename a channel. These run right away.
- Merges are not run from chat because they can't be undone cleanly: the AI adds them as pending AI suggestions for one-click review.
- Every chat reply lists what it changed, and **Undo** reverts the changes of the last reply. A change limit per reply (default 500 channels) stops runaway edits.
- The conversation is kept in SQLite so it survives restarts; **New chat** clears it.

## Capabilities

### Modified Capabilities

- `ai-assistant`: chat with tools, undo.

## Impact

- New `app/ai_chat.py`, new tables `ai_chat` and `ai_changes`, endpoints `/api/ai/chat` (GET, POST, DELETE) and `/api/ai/chat/undo`. UI panel on the Channels tab. Tests with a fake OpenAI-compatible server that calls tools.
