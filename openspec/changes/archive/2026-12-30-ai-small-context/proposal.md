# Proposal

## Why

mike's local Ollama model has a 4096-token context window. Ask AI sent 300 channels in one request (about 7,500 tokens) and the server refused it: "request (7528 tokens) exceeds the available context size (4096 tokens)". The chat would hit the same wall as its history grows.

## What Changes

- New setting "Model context size (tokens)" (`ai_context_tokens`, 0 = unknown). When a server answers that a request is too long, the size in its error is saved (llama.cpp/Ollama, OpenAI and LM Studio wordings), so it survives restarts and later runs are sized up front.
- AI suggestions: batches are sized to fit the window (channel lines, the groups list and the reply), and a batch that is still refused is split in half and retried, so every channel is still covered.
- AI chat: earlier turns are left out, oldest first, to fit the window; search results are capped to what fits; a refused request is retried with less history.
- Changing the provider, model or server URL resets the learned size.
- The hint tells Ollama users how to give the model a bigger window (`OLLAMA_CONTEXT_LENGTH`).

## Capabilities

### Modified Capabilities

- `ai-assistant`: requests fit the model's context window.

## Impact

- `app/ai.py`, `app/ai_chat.py`, `app/main.py` (reset on model change), settings UI. New tests with a fake small-context server.
