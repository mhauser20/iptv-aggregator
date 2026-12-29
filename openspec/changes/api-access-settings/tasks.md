# Tasks

## 1. Keys and access rules

- [ ] 1.1 Add the `api_keys` table and `app/api_keys.py` (create, check, change, remove, last use); verify with unit tests that the full key is not in the database file and that unknown, switched-off and expired keys are refused
- [ ] 1.2 Add `api_enabled` and `api_key_required` to the settings, with no rebuild and blank values ignored, and `admin_password_set` to the answer; verify with settings tests
- [ ] 1.3 Add the page token to `/` and send it on every request in `app/static/app.js`; verify with a test that no `fetch("/api` call in `app.js` bypasses it
- [ ] 1.4 Apply the order of checks from design decision 2 in the middleware; verify with a test covering every row, with and without `ADMIN_PASSWORD`, plus the player outputs and `/healthz`
- [ ] 1.5 Record last use after the answer, at most once a minute; verify with tests that it is stored, throttled, and that a locked database neither delays nor fails the request
- [ ] 1.6 Extend `tests/test_restart.py` with both switches and two keys; verify that they and the page token survive

## 2. Key operations and documentation

- [ ] 2.1 Add the four key operations with models and descriptions, refused for requests made with a key; verify with tests for each scenario in "Create and remove keys", "Change a key" and "Keys can't extend their own power"
- [ ] 2.2 Add the key login scheme and the 401/403 answers to the API description; verify that `tests/test_api_docs.py` passes with the new operations included in its real-answer check
- [ ] 2.3 Update `docs/api.md` and `README.md` (keys, switches, read-only limits, no-password notice); verify by running each new example against a local instance

## 3. Web UI

- [ ] 3.1 Add the "API access" panel: switches, notices, key table, create form, one-time key with Copy; verify in a browser by creating, using, renaming, switching off and removing a key
- [ ] 3.2 Hide the "API docs" link while the API is off, both on load and when switched; verify in the same browser run

## 4. Integration check

- [ ] 4.1 With the API off, open every web UI tab in Chromium, then switch it on again; verify that there are no failed requests or console errors
- [ ] 4.2 Try a read-only key from `/docs` with a read and a delete; verify 200 and 403
- [ ] 4.3 Run the full test suite and `openspec validate api-access-settings --strict`; verify both pass
