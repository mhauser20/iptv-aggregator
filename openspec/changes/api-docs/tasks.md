# Tasks

## 1. Request handling

- [x] 1.1 Add request models for all JSON bodies in `app/schemas.py` with descriptions, allowed values and made-up examples; verify with unit tests for loose values (`"50"`, `""`, `0/1`, `null`), unknown fields, and only-sent-fields output
- [x] 1.2 Switch the handlers in `app/main.py` to the models without changing their logic; verify with the existing test suite and a new test that replays every body `app/static/app.js` sends
- [x] 1.3 Add the validation error handler (400 for bodies, 422 for path and query, text `detail`, `errors` list, no submitted values); verify with tests for the three "Readable request errors" scenarios and that a rejected password is not echoed
- [x] 1.4 Answer 404 for unknown streams and target channels in detach, move and merge; verify with tests that also confirm nothing changed

## 2. API description

- [x] 2.1 Add `app/openapi.py` with title, intro, groups, login schemes by path and operation naming, and leave `/` out; verify with tests for unique names and the login shown on `/healthz`, an admin operation and `/play/{name}`
- [x] 2.2 Document Status and jobs, Sources, Categories and Settings operations: summary, description, parameters, response models, errors; verify with accuracy tests of real answers for each operation
- [x] 2.3 Document Channels, Streams and Guide operations the same way; verify with accuracy tests of real answers for each operation
- [x] 2.4 Document AI assistant, Updates and Player outputs, including media types and redirects; verify with accuracy tests using the existing AI and update fakes
- [x] 2.5 Add the coverage and validity tests in `tests/test_api_docs.py`, install `openapi-spec-validator` in `.github/workflows/test.yml` and add it to the README's development commands; verify that the tests pass and that a temporary undocumented route makes the coverage test fail
- [x] 2.6 Test that a saved access token, source password and AI key never appear in `/openapi.json`; verify the test passes

## 3. Documentation pages

- [x] 3.1 Vendor Swagger UI 5.x and ReDoc 2.5.4 under `app/static/vendor/` with licenses and `VERSIONS.md`; verify file checksums against the npm packages
- [x] 3.2 Serve `/docs` and `/redoc` from those files with the Content-Security-Policy; verify with tests that the pages name no outside host and answer 401 without login when a password is set
- [x] 3.3 Add the "API docs" link to the web UI header; verify by screenshot at desktop and phone widths
- [x] 3.4 Open both pages in Chromium with outside hosts blocked; verify that they render, that no request leaves the app, and that `GET /api/status` runs from `/docs` with and without `ADMIN_PASSWORD`

## 4. Written guide

- [x] 4.1 Write `docs/api.md` (login, access token, jobs, errors, recipes), link it from the README and the `/docs` intro; verify by running every example against a local instance

## 5. Integration check

- [x] 5.1 Run the full test suite and click through each web UI tab against a local instance; verify that there are no failures, console errors or changed behavior
- [x] 5.2 Run `openspec validate api-docs --strict`; verify it passes
