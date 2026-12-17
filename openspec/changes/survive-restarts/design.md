# Design

## Context

All user options already live in SQLite (`settings`, `sources`, `groups`, `name_filters`, `channels`, `epg_sources`) in `DATA_DIR` (`/var/lib/iptv-aggregator` in the LXC, `/data` in Docker). SQLite runs in WAL mode with the default `synchronous=FULL`, so each committed write survives a crash or `SIGKILL`. A manual check (set options, `SIGTERM` and `SIGKILL` the server, start it again) returned identical settings, sources, filters and guides. The in-memory state is the job queue and progress counters.

## Goals / Non-Goals

**Goals:**
- Keep every saved option across restarts, and test that.
- Resume scheduled refreshes and stream tests that a restart interrupted.

**Non-Goals:**
- Persisting the job queue. A manual "Refresh all" or "Test all" clicked just before a restart is not replayed; scheduled work covers it.
- Backup/restore from the UI.

## Decisions

**1. Write `_last_test` when the run ends.** `jobs.test_streams` writes it in a `finally`, and the scheduler no longer writes it on enqueue. The queue already de-duplicates `("test_streams", "enabled")`, so the scheduler can't pile up runs while one is going. Writing it on failure too keeps a crashing test from being retried every minute.

**2. Never-refreshed means due.** `_due()` returns true when `last_refresh` is empty, even if the interval is 0. Failed refreshes already set `last_refresh`, so this fires at most once per source.

**3. Restart test with the real app object.** Start `TestClient(app)` (runs startup), make changes through the API, close it, drop the thread's SQLite connection, start it again on the same `DATA_DIR`, and compare API output.

## Risks / Trade-offs

- A test run interrupted near its end is repeated in full after restart. Acceptable: tests are rate-limited by `max_connections`.
