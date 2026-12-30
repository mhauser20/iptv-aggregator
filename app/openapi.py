"""How the HTTP API describes itself: groups, intro, login schemes, error answers and docs pages."""
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse

from . import schemas

GUIDE_URL = "https://github.com/mhauser20/iptv-aggregator/blob/main/docs/api.md"

STATUS, SOURCES, CATEGORIES, CHANNELS, STREAMS, GUIDE, PLAYER, SETTINGS, KEYS, LOGIN, PLEX, AI, UPDATES, OUTPUTS = (
    "Status and jobs", "Sources", "Categories", "Channels", "Streams", "Guide", "Web player", "Settings",
    "API keys", "Users and login", "Plex", "AI assistant", "Updates", "Player outputs")

TAGS = [
    {"name": STATUS, "description": "What the app is doing, and starting work by hand."},
    {"name": SOURCES, "description": "Your IPTV providers: Xtream Codes accounts and M3U playlists."},
    {"name": CATEGORIES, "description": "Which provider categories to keep, how they map to playlist groups, "
                                        "and name filters."},
    {"name": CHANNELS, "description": "Merged channels: find, rename, renumber, group, merge, switch on or off."},
    {"name": STREAMS, "description": "The provider streams behind each channel."},
    {"name": GUIDE, "description": "Guide (EPG) sources, public guides and programme listings."},
    {"name": PLAYER, "description": "Watching channels in the web UI, several at once."},
    {"name": SETTINGS, "description": "Every option in the Settings tab."},
    {"name": KEYS, "description": "Keys for programs that use this API. Requests made with a key can't use these."},
    {"name": LOGIN, "description": "Users, the login page and the outside provider. `/api/auth/...` only works from the "
                                   "web UI, and requests made with a key can't use any of these."},
    {"name": PLEX, "description": "Live TV in Plex: connect a server and see how the automatic sync is doing."},
    {"name": AI, "description": "Suggestions and chat. Works only when an AI provider is chosen in the settings."},
    {"name": UPDATES, "description": "Running version and in-app updates."},
    {"name": OUTPUTS, "description": "What your IPTV player reads. These use the access token, not the password."},
]

INTRO = f"""\
Everything the web UI does goes through this API, so you can script it too.
New here? The [API guide]({GUIDE_URL}) has copy-paste examples.

**This page is live.** Requests you send with *Try it out* act on this install, including deletes.

**Login.** While login is off (Settings, Users and login), `/api/...` needs HTTP basic login (user `admin`) when `ADMIN_PASSWORD` is set, or
an API key in the `X-API-Key` header (`Authorization: Bearer <key>` works too). Keys are made in Settings, where
you can also require one or switch the API off. A read-only key can only send `GET` requests. The player outputs
need `?token=...` instead when an access token is set.

While login is on, programs always need an API key or, unless a key is required, `ADMIN_PASSWORD`. A user's own name
and password only work on the login page, so *Try it out* needs a key too. `/api/auth/...` only works from the web UI.

**Background jobs.** Refreshes, tests and playlist rebuilds run after the answer is sent.
Follow them with `GET /api/status`: work is done when `job.pending` is empty.

**Errors.** Failed requests answer with `detail`, a sentence saying what is wrong.

**Values.** Flags in answers are `0` or `1`; requests take `true`/`false` as well. Unknown fields are ignored.
Updates and deletes of an id that does not exist answer normally and change nothing, unless a 404 is listed.
"""

# never open to requests made with a key
NO_KEY_PATHS = {"/api/keys": "API keys", "/api/users": "Users", "/api/login-settings": "The login settings",
                "/api/auth": "Logins"}


def no_key(path: str) -> str | None:
    """What a path manages, if keys may not touch it."""
    return next((what for p, what in NO_KEY_PATHS.items() if path == p or path.startswith(p + "/")), None)


ERRORS = {
    400: "The request can't be used; `detail` says why",
    404: "Not found",
    409: "Not possible right now; `detail` says why",
    429: "Too many failed logins; `detail` says how long to wait",
    422: "A path or query value is not valid",
    502: "None of the channel's streams could be opened",
}


def error(status: int, text: str | None = None) -> dict:
    return {"description": text or ERRORS[status],
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}


def doc(tag: str, summary: str, answer: Any = None, errors: tuple[int, ...] = (), **kw) -> dict:
    """Route arguments that document an operation. `answer` is the JSON shape of a 200 answer;
    it is published, not enforced, so answers are sent exactly as the handler made them."""
    responses: dict = {200: {"model": answer, "description": "Done"}} if answer is not None else {}
    responses |= {s: error(s) for s in errors}
    responses |= kw.pop("responses", {})
    return {"tags": [tag], "summary": summary, "responses": responses, **kw}


def file_answer(media_type: str, description: str, example: str | None = None) -> dict:
    """A 200 answer that isn't JSON."""
    media: dict = {"schema": {"type": "string"}}
    if example is not None:
        media["example"] = example
    else:
        media["schema"]["format"] = "binary"
    return {200: {"description": description, "content": {media_type: media}}}


def _finish(schema: dict, output_paths: tuple[str, ...]) -> dict:
    """Add what follows from the path or parameters alone: login, 400/401/422 answers."""
    parts = schema.setdefault("components", {})
    parts["securitySchemes"] = {
        "basic": {"type": "http", "scheme": "basic",
                  "description": "User `admin` and your `ADMIN_PASSWORD`. Only needed when that is set. Not enough "
                                 "when an API key is required. The password of a user doesn't work here."},
        "key": {"type": "apiKey", "in": "header", "name": "X-API-Key",
                "description": "A key from Settings, API access. Also accepted as `Authorization: Bearer`."},
        "token": {"type": "apiKey", "in": "query", "name": "token",
                  "description": "The access token from Settings. Only needed when one is set."},
    }
    for name in ("HTTPValidationError", "ValidationError"):
        parts["schemas"].pop(name, None)  # replaced by Error
    for path, ops in schema["paths"].items():
        for op in ops.values():
            answers = op["responses"]
            answers.pop("422", None)
            if any(p["schema"].get("type") != "string" for p in op.get("parameters", [])):
                answers["422"] = error(422)
            if "requestBody" in op:
                answers.setdefault("400", error(400))
            if path in ("/healthz", "/api/auth/login"):
                op["security"] = []
                if path != "/healthz":
                    answers["401"] = error(401, "Wrong user name or password")
                op["responses"] = dict(sorted(answers.items()))
                continue
            output = path.startswith(output_paths)
            op["security"] = [{}, {"token": []}] if output else [{}, {"basic": []}]
            if path.startswith("/api/auth/"):
                op["security"] = [{}]  # the web UI's own login
            elif not output and not no_key(path):
                op["security"].append({"key": []})
            answers["401"] = ({"description": "Bad or missing token",
                               "content": {"text/plain": {"schema": {"type": "string"}}}} if output else
                              error(401, "Wrong or missing password or API key"))
            if not output:
                answers["403"] = error(403, "The API is switched off, or your API key or role is not allowed to "
                                             "do this")
            op["responses"] = dict(sorted(answers.items()))
    return schema


async def _invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Readable text instead of FastAPI's list. Never repeats submitted values: they may be passwords."""
    errors, in_body = [], False
    for e in exc.errors():
        where, *rest = e["loc"]
        in_body |= where == "body"
        if e["type"] == "json_invalid":
            field, message = "body", "Not valid JSON"
        else:
            field = ".".join(str(x) for x in rest) or "body"
            message = e["msg"].removeprefix("Value error, ")
            if field == "body" and e["type"] in ("model_attributes_type", "model_type", "dict_type"):
                message = "Must be a JSON object, sent with Content-Type: application/json"
        errors.append({"field": field, "message": message})
    detail = "; ".join(f"{e['field']}: {e['message']}" for e in errors[:3])
    return JSONResponse({"detail": detail, "errors": errors}, status_code=400 if in_body else 422)


# The pages may only load from and talk to the app itself.
_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'self'")


def setup(app: FastAPI, output_paths: tuple[str, ...], static: Path) -> None:
    app.add_exception_handler(RequestValidationError, _invalid_request)

    def openapi() -> dict:
        if not app.openapi_schema:
            schema = get_openapi(title=app.title, version=app.version, summary="One playlist and guide from all "
                                 "your IPTV sources", description=INTRO, routes=app.routes, tags=TAGS)
            schema["components"]["schemas"].setdefault(
                "Error", schemas.Error.model_json_schema(ref_template="#/components/schemas/{model}"))
            for name, sub in schema["components"]["schemas"]["Error"].pop("$defs", {}).items():
                schema["components"]["schemas"].setdefault(name, sub)
            app.openapi_schema = _finish(schema, output_paths)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]

    def page(name: str):
        return lambda: FileResponse(static / "docs" / name, headers={"Content-Security-Policy": _CSP})

    app.add_api_route("/docs", page("swagger.html"), include_in_schema=False)
    app.add_api_route("/redoc", page("redoc.html"), include_in_schema=False)
