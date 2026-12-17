# Design

## Providers

- `anthropic`: official `anthropic` Python SDK, `messages.create` with `output_config.format` (JSON schema) so replies always parse. Default model `claude-opus-5-5` at low effort; the model field is editable (e.g. `claude-haiku-5-5` for a much cheaper run). Server-side refusal fallback is turned on for models that support it.
- `openai`: POST `{base_url}/chat/completions` with `response_format: {"type": "json_object"}`. Covers Ollama (`http://<host>:11434/v1`), LM Studio, llama.cpp server, OpenAI. API key optional. Replies are parsed leniently (first JSON object in the text) because small local models don't always obey.

## What the model sees

Per enabled channel: id, name, group, number of streams, best resolution, and health (ok / dead / untested). The list of existing groups is included so group moves reuse them. No URLs, usernames, passwords or tokens. Channels are sent in batches (`ai_batch_size`, default 300) sorted by group then name, so likely duplicates land in the same batch.

## Suggestions

Table `ai_suggestions(id, action, channel_ids JSON, value, reason, status, created_at)`, `action` in hide | merge | group | rename, `status` in pending | applied | dismissed | stale. A new run replaces pending suggestions only; applied and dismissed stay as history (the last 500).

Every model suggestion is validated: ids must be existing channels from the batch, merge needs two or more, group and rename need a non-empty value, duplicates are dropped. Anything invalid is skipped and counted in the job log.

Applying: hide → `enabled=0`; group → `group_title` with override; rename → `name` with override; merge → `merge.merge_channels(first, rest)`. If a referenced channel no longer exists (e.g. removed by a rebuild) the suggestion is marked stale. One rebuild is queued after a batch is applied.

## Key handling

`ai_api_key` lives in the settings table. `GET /api/settings` returns `ai_api_key` as `""` and `ai_api_key_set: true/false`. `PUT /api/settings` ignores an empty `ai_api_key` (keeps the stored one) and clears it only when sent `"clear"`.
