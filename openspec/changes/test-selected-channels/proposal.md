# Proposal

## Why

Mike wants to test several channels at once from the Channels tab. Today streams can be tested one channel at a time (from the channel dialog) or by scope from the Dashboard (enabled, all, untested), but not for a hand-picked set of channels.

## What Changes

- A "Test selected" button on the Channels tab tests every active stream of the checked channels in one background job, using the same connection limits as other tests.
- New endpoint `POST /api/channels/test` with `{"ids": [...]}`; queues a `test_channels` job and answers how many streams were queued.
- After the job the outputs are rebuilt so the best stream reflects the new results, like the scheduled test.

## Capabilities

### Modified Capabilities

- `stream-testing`: a new "selected channels" test scope.

## Impact

- `app/jobs.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, one new test. No new settings or tables.
