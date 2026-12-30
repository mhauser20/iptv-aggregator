# Tasks

## 1. Scheduler

- [x] 1.1 Write `_last_test` when `jobs.test_streams` ends (success or error), not when the scheduler queues it; verify with a test that runs the scheduler check with no last test, then a failing test run, and sees `_last_test` set only after the run
- [x] 1.2 Treat never-refreshed sources and guides as due regardless of interval; verify with a unit test on `_due(None, 0)`

## 2. Restart test

- [x] 2.1 Add `tests/test_restart.py`: change every setting, add source, guide, filter, category toggle and channel edit, restart the app on the same data directory, compare; run `pytest -q`
- [x] 2.2 Manual check against a real `uvicorn` process with `SIGTERM` and `SIGKILL` restarts

## 3. Docs and specs

- [x] 3.1 README: what survives a restart, data location, backup
- [x] 3.2 `openspec validate survive-restarts` passes
