# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- All 70 operations sit in `app/main.py`. Handlers take `data: dict = Body(...)` and depend on which keys are **present** (`if "enabled" in data`), so an update touches only what was sent.
- Handlers return SQLite rows, where flags are `0`/`1`, not booleans. The web UI and possibly user scripts read them as they are.
- `auth` middleware protects everything except `/healthz` and the token-protected `OUTPUT_PATHS`, so `/docs`, `/redoc`, `/openapi.json` and `/static/` already need the admin login.
- Checked on the current code: `POST /api/groups/bulk {"ids":["x"]}`, `POST /api/streams/1/move {}` and `POST /api/streams/999/detach` each answer 500. Validation errors return `detail` as a list, which the UI shows as `[object Object]`. Missing required source fields answer 400.
- Checked in a browser with outside hosts blocked: Swagger UI 5.36.0 makes no outside request. ReDoc 2.5.4 renders fully and tries only one, its footer logo. ReDoc 3.4.2 failed to load as a plain script and its bundle contains a telemetry address.

## Goals / Non-Goals

**Goals:** documentation generated from the code that runs, with tests that stop the two drifting apart.

**Non-Goals:**

- API keys or per-user access. Basic login stays the only admin login.
- A versioned `/api/v1`, renamed paths, or splitting `main.py` into routers.
- Generated client libraries, or docs hosted outside the app.
- Changing updates and deletes of unknown ids that answer `{"ok": true}` today. The docs state this behavior.

## Decisions

1. **Typed request models, passed on as "only what was sent".** `app/schemas.py` holds one Pydantic model per body. Handlers call `body.model_dump(exclude_unset=True)` and keep their logic. Models ignore unknown fields and accept the loose values accepted today (`"50"`, `""` for a cleared number, `0/1` for flags, `null` where a handler falls back). Fields checked by a handler today, such as a source's `name`, stay optional in the model so the current 400 message is kept; their descriptions say they are needed. *Alternative:* keep `dict` and hand-write schemas. Rejected because nothing would enforce them.

2. **Response models document but do not filter.** Routes use `responses={200: {"model": ...}}`, not `response_model`. FastAPI then publishes the shape but sends the handler's result untouched, so flags stay `0/1`, no field can vanish, and large channel lists cost nothing extra. Accuracy comes from tests (decision 7). *Alternative:* `response_model`. Rejected because a mistake in a model would drop fields or cause a 500 on a live install.

3. **One place for groups, login and intro: `app/openapi.py`.** Groups: Status and jobs, Sources, Categories, Channels, Streams, Guide, Settings, AI assistant, Updates, Player outputs. A custom `app.openapi` adds the `basic` and `token` schemes and assigns them by path using the same `OUTPUT_PATHS` the middleware uses, so docs and enforcement cannot disagree. Both are marked optional because they apply only when configured. *Alternative:* FastAPI security dependencies. Rejected because they would reject some headers that are accepted today.

4. **Stable operation names.** `generate_unique_id_function` uses the handler name (`list_sources`). `/playlist.m3u8` gets its own explicit name because it shares a handler. `/` is left out of the schema.

5. **Swagger UI and ReDoc, both vendored and pinned.** Files go to `app/static/vendor/swagger-ui/` and `app/static/vendor/redoc/` with license files and a `VERSIONS.md` giving version, source and update steps. FastAPI's built-in pages are turned off and replaced at the same paths. Pin ReDoc 2.5.4, not 3.x, for the reasons in Context. Swagger's Authorize entry is not persisted, so the password is not written to browser storage. *Alternatives:* CDN (blank offline, tells a third party when docs are opened); Swagger only (saves 1.1 MB, but long reference reading is poor).

6. **Content-Security-Policy on the two pages** limits scripts, connections, fonts and images to the app itself (plus `data:`/`blob:` where the libraries need them, and inline styles). This blocks the ReDoc logo request and anything a later version might add. Page start-up code lives in small `.js` files next to the vendored ones so inline scripts are not needed.

7. **Tests keep it honest** (`tests/test_api_docs.py`):
   - coverage: walk the app's routes; each needs a group, summary, description, typed body and typed 200/302 answer
   - validity: `openapi-spec-validator`
   - accuracy: call the operations against the existing test server and validate real answers with models in strict "no extra fields" mode; operations that need an AI server or a real update reuse the existing fakes, and any not exercised must be on a short named list with a reason
   - safety: saved secrets never appear in `/openapi.json`; docs need login when a password is set
   
   No generated `openapi.json` is committed: FastAPI is not pinned, so a snapshot would fail on unrelated releases.

8. **One validation handler.** For `RequestValidationError`: any problem in the body gives 400 (matching the handlers' own checks), otherwise 422. Answer: `{"detail": "ids.0: must be a whole number", "errors": [{"field", "message"}]}`. The submitted `input` is left out, since it may hold a password.

9. **404 for unknown ids that crash today.** `detach`, `move` and `merge` check that the stream and target channel exist first. A category rule for an unknown source, which also crashed, answers 400 like an unknown guide source does today. Unknown ids in the list of channels to merge stay harmless no-ops, as today.

## Risks / Trade-offs

- [A model is stricter than a working request] → Test every body the web UI sends, taken from `app.js`, plus the loose values above.
- [`/docs` sends real requests, including deletes] → Destructive operations say so in their description, and the page intro states that requests act on this install.
- [Vendored files age] → Versions are recorded with update steps; they run only behind the admin login under a strict policy.
- [Repository grows by about 3 MB] → Accepted for working offline. Skipping ReDoc would save a third.
- [A script relied on 500 or on the list form of `detail`] → Unlikely; the change is noted in the pull request, and `errors` keeps the per-field information.

## Migration Plan

Merge, then use the Update button. Nothing is stored, so rollback is running the previous version.
