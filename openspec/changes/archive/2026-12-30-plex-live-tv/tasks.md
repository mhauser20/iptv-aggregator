# Tasks

## 1. Tuner

- [x] 1.1 Add the `plex_` settings and `plex_channels` table, and `app/tuner.py` with channel choice, limit and stable numbers; verify with tests for new, hidden, hand-numbered and over-limit channels
- [x] 1.2 Write `plex.xml` after each rebuild; verify that ids equal lineup numbers and that channels without a guide get placeholders
- [x] 1.3 Add the tuner addresses under the secret path; verify access with password, token, API off, wrong secret and Plex off
- [x] 1.4 Stream with ffmpeg, failover and shared connection limits; verify with a real server process that a dead first stream fails over, a full source gives 503, and closing frees the connection and process

## 2. Plex

- [x] 2.1 Add `app/plex.py`: sign-in, server list, connect, sync and remove; verify against a fake Plex server for every scenario in "Automatic sync"
- [x] 2.2 Run the sync after rebuilds, hourly, and with growing pauses after failures; verify with scheduler tests
- [x] 2.3 Add the API operations with documentation, token write-only; verify that `tests/test_api_docs.py` passes with them included
- [x] 2.4 Add a restart test (`tests/test_plex.py`) covering the connection, options and numbers

## 3. Web UI and docs

- [x] 3.1 Add the "Plex" panel in Settings; verify in a browser by signing in, connecting, syncing, choosing groups and removing against the fake server
- [x] 3.2 Update `README.md` and `docs/api.md`

## 4. Integration check

- [x] 4.1 Run the full test suite and `openspec validate plex-live-tv --strict`
