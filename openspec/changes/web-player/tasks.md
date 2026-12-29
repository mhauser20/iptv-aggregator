# Tasks

## 1. Server

- [ ] 1.1 Add the shared connection counter and use it in stream tests; verify with tests for skipping, waiting and stepping aside
- [ ] 1.2 Add `app/player.py`: feeds, sessions, stream choice, copy or convert, failover, timeouts, cleanup; verify with real ffmpeg against generated H.264, HEVC and MPEG-2 streams
- [ ] 1.3 Add the player operations, models and two settings; verify that `tests/test_api_docs.py` passes with every new operation used
- [ ] 1.4 Extend `tests/test_restart.py` with the settings and the remembered view; verify they survive

## 2. Web UI

- [ ] 2.1 Vendor hls.js and record it in `VERSIONS.md`; verify the checksum test
- [ ] 2.2 Add the Watch tab: list, layouts, tiles, sound, swap, full screen, resume; verify in a browser that pictures really move
- [ ] 2.3 Add Play buttons to the Channels tab and the two settings; verify in the same browser run

## 3. Finish

- [ ] 3.1 Update `README.md` and `docs/api.md`
- [ ] 3.2 Run the full test suite and `openspec validate web-player --strict`
