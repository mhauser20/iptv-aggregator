# Proposal

## Why

The app has 70 HTTP operations, but nobody can use them from the documentation. FastAPI already generates `/docs`, `/redoc` and `/openapi.json`, yet all 26 JSON request bodies are described only as "an object", no response has a described shape, nothing is grouped, and login is not mentioned. The two pages also load their scripts from public CDNs, so they are blank in a browser without internet access.

## What Changes

- **Complete OpenAPI description**: every operation gets a group, a one-line summary, a description, typed request fields, a typed response with an example, its error answers, and the login it needs.
- **Swagger UI at `/docs`** for trying requests, and **ReDoc at `/redoc`** for reading. Both are served entirely by the app, with no outside requests.
- **`/openapi.json`** stays the machine-readable source for Postman, Home Assistant, scripts or client generators, with short, stable operation names.
- **Written API guide** (`docs/api.md`): login, access token, background jobs, errors, and copy-paste recipes for common tasks.
- **"API docs" link** in the web UI header.
- **Clear errors for bad requests**: malformed JSON bodies and unknown ids that today crash with a 500 answer 400 or 404 with a readable message. Validation errors that today return a list in `detail` return a sentence there, which also fixes the web UI showing `[object Object]`.
- **Automated checks** that fail the tests when an endpoint is added without documentation, or when a real answer stops matching its documented shape.

No endpoint is added to or removed from the API, no path changes, and successful answers stay the same. Requests that work today, including everything the web UI sends, keep working.

## Capabilities

### New Capabilities

- `http-api`: the API's self-description, its documentation pages, who may see them, and how it reports bad requests.

### Modified Capabilities

(none; `playlist-output` → Access control already covers the UI and API login, and is unchanged)

## Impact

- `app/main.py`: metadata on every route, typed request bodies, docs routes, one validation error handler.
- New `app/schemas.py` (request and response models) and `app/openapi.py` (groups, login schemes, intro text).
- New vendored files in `app/static/vendor/`: Swagger UI 5.x (about 2 MB, Apache-2.0) and ReDoc 2.5.4 (about 1.1 MB, MIT), with their licenses.
- New `docs/api.md`; README links to it. New header link in `app/static/index.html`.
- Tests and CI: new `tests/test_api_docs.py`; `openapi-spec-validator` is installed for tests only.
- No new runtime dependency, database change or setting. The existing Update button delivers it.
