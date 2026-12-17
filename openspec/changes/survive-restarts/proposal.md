# Proposal

## Why

The app runs in a Proxmox LXC that gets restarted (host reboots, container restarts, updates). Every option the user sets, every source and guide, filters and channel edits must still be there afterwards, and work that was cut off by the restart must pick up again on its own. Today all options are already stored in SQLite under the data directory, but two pieces of scheduled work do not resume:

- A stream test that is running when the container stops is recorded as done before it starts, so the next scheduled test waits a full interval.
- A source whose refresh interval is 0 (uploaded M3U files) and whose first refresh was cut off is never refreshed, so its channels never appear.

Nothing tests restarts either, so a future change could start keeping an option in memory without anyone noticing.

## What Changes

- New `persistence` capability spec stating what must survive a restart and what resumes.
- Stream test schedule: the last-test time is written when a test run finishes (or fails), not when it is queued. A run cut off by a restart is started again by the scheduler after startup.
- Refresh schedule: a source or guide that has never been refreshed is refreshed once after startup, whatever its refresh interval.
- A restart test that sets every option, adds a source, guide, filter, category toggle and channel edit, restarts the app on the same data directory and checks everything is unchanged.
- README: what survives a restart, where the data lives, how to back it up.

## Capabilities

### New Capabilities

- `persistence`: options and user data survive restarts; interrupted scheduled work resumes.

### Modified Capabilities

(none)

## Impact

- `app/jobs.py` (scheduler), `tests/test_restart.py` (new), `README.md`.
- No schema change, no migration.
