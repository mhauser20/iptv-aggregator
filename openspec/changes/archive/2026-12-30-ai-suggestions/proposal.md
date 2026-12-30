# Proposal

## Why

Mike has thousands of channels from several providers. Sorting them by hand (hiding junk, merging duplicates the automatic rules missed, fixing names and groups) is slow. He wants an AI model, either Claude or a local LLM, to help. He chose "both, suggestions first": this change adds reviewable suggestions; a chat box that can act comes in a later change.

## What Changes

- New "AI assistant" settings: provider (off, Claude, or any OpenAI-compatible server such as Ollama, LM Studio or OpenAI), server URL, model and API key. The key is stored in SQLite, never returned by the API in full, and never logged.
- A "Test connection" button that sends a tiny request and reports the reply or the error.
- An "AI suggestions" panel on the Channels tab. "Ask AI" sends channel names, groups, stream counts and health (never stream URLs or credentials) to the model in batches, with an optional instruction such as "hide non-English channels". The model proposes four kinds of change: hide a channel, merge channels, move a channel to a group, rename a channel. Each comes with a short reason.
- Nothing changes until Mike accepts a suggestion (one, or all checked). Accepting uses the same code paths as doing it by hand, so the results survive rebuilds and restarts. Suggestions can be dismissed.
- Suggestions and their status are stored in SQLite and survive restarts.

## Capabilities

### New Capabilities

- `ai-assistant`: model settings, suggestion generation, review and apply.

## Impact

- New `app/ai.py`, new `ai_suggestions` table, new settings keys, new job `ai_suggest`, new endpoints under `/api/ai/`.
- `requirements.txt` gains `anthropic` (official SDK for the Claude provider). Local LLMs use the existing `httpx`.
- UI: Settings panel and a Channels tab panel. Tests use a fake OpenAI-compatible server, so no real model or key is needed.
