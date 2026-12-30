import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
import base64
import hashlib
import html
import logging
import secrets
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Path as PathParam, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import __version__, ai, ai_chat, api_keys, categories, config, db, epg, jobs, merge, oauth, output, player, plex, probe, public_epg, tuner, updates, users
from . import openapi as oa, schemas as S
from .openapi import doc, file_answer
from .parsers import DEFAULT_UA

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs full addresses: secrets, and 50 KB channel maps
log = logging.getLogger("app")


class _HideSignInCodes(logging.Filter):
    """The provider's answer arrives in the address; its code doesn't belong in the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple("/auth/callback?..." if isinstance(a, str) and a.startswith("/auth/callback?") else a
                                for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(_HideSignInCodes())

STATIC = Path(__file__).parent / "static"
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")
OUTPUT_PATHS = ("/playlist.m3u", "/epg.xml", "/play/", "/proxy/")

@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.init()
    if os.environ.get("DISABLE_JOBS") != "1":
        jobs.start()
    player.clean_leftovers()
    yield
    await asyncio.to_thread(player.stop_all)


# operation names in /openapi.json are the handler names
app = FastAPI(title="IPTV Aggregator", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
              generate_unique_id_function=lambda route: route.name)
oa.setup(app, OUTPUT_PATHS, STATIC)


# ---------------------------------------------------------------- parameters

def _choice(description: str, *values: str, param=Query):
    """Lists the useful values in the docs; the handler decides what to do with others."""
    return param(description=description, json_schema_extra={"enum": list(values)})


SourceId = Annotated[int, PathParam(description="Source id.")]
StreamId = Annotated[int, PathParam(description="Stream id, from `GET /api/channels/{cid}`.")]
ChannelId = Annotated[int, PathParam(description="Channel id, from `GET /api/channels`.")]
EpgSourceId = Annotated[int, PathParam(description="Guide source id.")]
RuleId = Annotated[int, PathParam(description="Category rule id.")]
UserId = Annotated[int, PathParam(description="User id, from `GET /api/users`.")]
KeyId = Annotated[int, PathParam(description="Key id, from `GET /api/keys`.")]
PlayerId = Annotated[str, PathParam(description="Session id, from `POST /api/player/sessions`.")]
FilterId = Annotated[int, PathParam(description="Name filter id.")]
JobName = Annotated[str, _choice("The job.", "refresh_all", "test_streams", "rebuild", param=PathParam)]
TestScope = Annotated[str, _choice("For `test_streams`: streams of switched-on channels, every stream, or only "
                                   "untested ones.", "enabled", "all", "untested")]
CatalogKey = Annotated[str, _choice("The catalog.", *public_epg.CATALOGS, param=PathParam)]
XmlId = Annotated[str, Query(description="Channel id inside the guide.")]
HoursPast = Annotated[float, Query(description="Hours before now, at most 48.")]
HoursFuture = Annotated[float, Query(description="Hours after now, at most 336.")]
PlayName = Annotated[str, PathParam(description="Channel id with an ending such as `.ts`, as in the playlist.",
                                    examples=["10.ts"])]


# ---------------------------------------------------------------- auth

@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.scope["path"]  # what the router matches; request.url also depends on the Host header
    if path.startswith(OUTPUT_PATHS):
        token = db.setting("output_token")
        if token and not secrets.compare_digest(request.query_params.get("token", ""), token):
            return PlainTextResponse("bad or missing token", status_code=401)
        return await call_next(request)
    if path == "/healthz" or path.startswith("/plex/"):  # the tuner checks its own secret
        return await call_next(request)
    if users.settings()["enabled"]:
        resp = await _check_login(request, call_next)
        if not path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp
    if path == "/" or path.startswith("/static/"):
        # always revalidate the UI files, so a new version shows without a hard refresh
        resp = await _check_admin(request, call_next)
        resp.headers["Cache-Control"] = "no-cache"
        return resp
    if path.startswith("/api/") or path in DOCS_PATHS:
        return await _check_api(request, call_next)
    return await _check_admin(request, call_next)


def _refuse(status: int, detail: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def _sent_key(request: Request) -> str | None:
    key = request.headers.get("x-api-key")
    if key is None:
        scheme, _, rest = request.headers.get("authorization", "").partition(" ")
        key = rest if scheme.lower() == "bearer" else None
    return None if key is None else key.strip()


def _from_web_ui(request: Request) -> bool:
    page, known = request.headers.get("x-ui-token"), db.setting("_ui_token")
    return bool(page and known and api_keys.same(page, known))


async def _check_api(request: Request, call_next):
    """The web UI only needs the admin password (or a user's login, see _check_login), so no API setting can lock
    the user out of it. Everything else also has to pass the API switches and, when it sends a key, the key's rules."""
    path = request.scope["path"]
    if _from_web_ui(request):
        return await _check_admin(request, call_next)
    if not db.setting("api_enabled"):
        return _refuse(403, "The API is switched off in Settings, API access")
    if path in ("/docs", "/redoc"):
        return await _check_admin(request, call_next)
    sent = _sent_key(request)
    if sent is None:
        if db.setting("api_key_required") and path != "/openapi.json":  # /docs loads that file without a key
            return _refuse(401, "An API key is needed: send it in the X-API-Key header")
        return await _check_admin(request, call_next)

    key, problem = api_keys.check(sent)
    if key is None:
        return _refuse(401, problem)
    if what := oa.no_key(path):
        return _refuse(403, f"{what} can't be managed with an API key")
    if key["access"] != "full" and request.method not in ("GET", "HEAD"):
        return _refuse(403, "This API key is read only")
    request.state.api_key = key["id"]
    resp = await call_next(request)
    if api_keys.use_is_due(key["id"]):
        resp.background = BackgroundTask(api_keys.note_use, key["id"], request.client.host if request.client else "")
    return resp


async def _check_admin(request: Request, call_next):
    if config.ADMIN_PASSWORD:
        ok = False
        h = request.headers.get("authorization", "")
        if h.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                ok = secrets.compare_digest(pw, config.ADMIN_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return _refuse(401, "Wrong or missing password", {"WWW-Authenticate": 'Basic realm="iptv-aggregator"'})
    elif users.settings()["enabled"]:  # programs, while the web UI needs a login
        return _refuse(401, "An API key is needed: send it in the X-API-Key header")
    return await call_next(request)


# -- while login is on

LOGIN_OPEN = {"/login", "/auth/start", "/auth/callback", "/static/style.css", "/static/login.js"}
DOCS_FILES = ("/static/docs/", "/static/vendor/swagger-ui/", "/static/vendor/redoc/")

# What a role may do. Viewers: only what is listed, so a new operation is closed to them until it is added here.
# Editors: everything except what is listed. tests/test_login.py has the role of every operation.
VIEWER_MAY = [(methods.split(), re.compile(path)) for methods, path in (
    ("GET", r"/api/status"),
    ("GET", r"/api/channels"),
    ("GET", r"/api/channels/[^/]+/listings"),
    ("GET", r"/api/channel-groups"),
    ("POST", r"/api/player/sessions"),
    ("GET DELETE", r"/api/player/sessions/[^/]+"),
    ("GET", r"/api/player/sessions/[^/]+/[^/]+"),
    ("GET PUT", r"/api/player/view"),
    ("GET", r"/api/auth/me"),
    ("PUT", r"/api/auth/password"),
    ("POST DELETE", r"/api/auth/link"),
    ("POST", r"/api/auth/logout"),
)]
EDITOR_MAY_NOT = ("/api/keys", "/api/users", "/api/login-settings")


def _role_allows(role: str, method: str, path: str) -> bool:
    if role == "admin":
        return True
    if role == "editor":
        return not (any(path == p or path.startswith(p + "/") for p in EDITOR_MAY_NOT)
                    or path.startswith("/api/update") and method != "GET")
    return any(method in methods and p.fullmatch(path) for methods, p in VIEWER_MAY)


async def _check_login(request: Request, call_next):
    """The session cookie counts for /api/ only together with the page token, which other websites can't read or
    send. Without it a request is a program's."""
    path, method = request.scope["path"], request.method
    api = path.startswith("/api/")
    if (method, path) == ("POST", "/api/auth/login"):
        return await call_next(request)
    if (api or path in DOCS_PATHS) and not (api and _from_web_ui(request)):
        if path == "/openapi.json" and _sent_key(request) is None or path in ("/docs", "/redoc"):
            if not db.setting("api_enabled"):
                return _refuse(403, "The API is switched off in Settings, API access")
            user = users.session(_login_cookie(request))
            if path == "/openapi.json" and not user:
                return await _check_api(request, call_next)
        else:
            return await _check_api(request, call_next)
    else:
        user = users.session(_login_cookie(request))
    if path in LOGIN_OPEN:
        request.state.user = user
        return await call_next(request)
    if not user:
        if path in ("/", "/docs", "/redoc"):
            return RedirectResponse("/login", status_code=303)
        return _refuse(401, "Log in first")
    if api:
        allowed = _role_allows(user["role"], method, path)
    else:
        allowed = user["role"] != "viewer" or path not in DOCS_PATHS and not path.startswith(DOCS_FILES)
    if not allowed:
        return _refuse(403, "Your role is not allowed to do this")
    request.state.user = user
    resp = await call_next(request)
    if users.seen_is_due(user):
        resp.background = BackgroundTask(users.note_seen, user)
    return resp


def _user(request: Request) -> dict | None:
    """Who is logged in; None while login is off, and for programs."""
    return getattr(request.state, "user", None)


def _is_viewer(request: Request) -> bool:
    user = _user(request)
    return bool(user and user["role"] == "viewer")


def _https(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return (forwarded or request.url.scheme) == "https"


def _cookie_name(request: Request, kind: str) -> str:
    """Cookies ignore the port, so each install has its own names. And over http a browser refuses to replace a cookie
    that was set over https, so those have another name."""
    install = hashlib.sha256(b"cookie:" + api_keys.ui_token().encode()).hexdigest()[:8]
    return f"iptv_{kind}_{install}{'_s' if _https(request) else ''}"


def _login_cookie(request: Request) -> str | None:
    return request.cookies.get(_cookie_name(request, "login"))


def _set_login_cookie(resp: Response, request: Request, token: str) -> None:
    # as long as browsers allow; the server decides when a login ends
    resp.set_cookie(_cookie_name(request, "login"), token, max_age=400 * 86400, httponly=True, samesite="lax",
                    secure=_https(request))


def _address(request: Request) -> str:
    return request.client.host if request.client else ""


@app.exception_handler(users.Refused)
async def _refused(request: Request, exc: users.Refused) -> JSONResponse:
    return _refuse(exc.status, exc.message, exc.headers)


@app.get("/healthz", **doc(oa.STATUS, "Check that the app is up", S.Ok))
def healthz():
    """Always open, for uptime monitors and Docker health checks."""
    return {"ok": True}


# ---------------------------------------------------------------- UI

app.mount("/static", StaticFiles(directory=STATIC), name="static")


# a login can't be used from inside another website's page
NO_FRAMES = "frame-ancestors 'self'"


@app.get("/", include_in_schema=False)
def index(request: Request):
    user = _user(request)
    page = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{ui_token}}", api_keys.ui_token()) \
        .replace("{{role}}", user["role"] if user else "").replace("{{user}}", html.escape(user["name"]) if user else "")
    if not db.setting("api_enabled") or _is_viewer(request):
        page = page.replace('<a id="api-docs"', '<a id="api-docs" hidden')
    resp = HTMLResponse(page)
    if user:
        resp.headers["Content-Security-Policy"] = NO_FRAMES
        _set_login_cookie(resp, request, _login_cookie(request))  # keeps it from expiring in the browser
    return resp


@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    cfg = users.settings()
    if not cfg["enabled"] or _user(request):
        return RedirectResponse("/", status_code=303)
    page = (STATIC / "login.html").read_text(encoding="utf-8")
    if not oauth.ready(cfg):
        page = page.replace('<div id="provider"', '<div id="provider" hidden')
    return HTMLResponse(page.replace("{{provider}}", html.escape(cfg["provider_name"])), headers={
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                   "img-src data:; base-uri 'none'; form-action 'self'; " + NO_FRAMES})


def _seen_address(request: Request) -> str:
    """The address the browser uses, as far as we can tell: a proxy may not say that it speaks https."""
    return f"{'https' if _https(request) else 'http'}://{request.headers.get('host', '').lower()}"


def _set_sign_in_cookie(resp: Response, request: Request, value: str) -> None:
    resp.set_cookie(_cookie_name(request, "signin"), value, max_age=oauth.SIGN_IN_TIME, path="/auth", httponly=True,
                    samesite="lax", secure=_https(request))


@app.get("/auth/start", include_in_schema=False)
def start_sign_in(request: Request, here: str = ""):
    cfg = users.settings()
    if not oauth.ready(cfg):
        return RedirectResponse("/login", status_code=303)
    if not here and _seen_address(request) != cfg["app_url"]:
        # the cookie must be set where the provider's answer arrives; only once, should a proxy hide the address
        return RedirectResponse(f"{cfg['app_url']}/auth/start?here=1", status_code=303)
    try:
        url, browser = oauth.begin(cfg)
    except oauth.SignInError as e:
        log.warning("sign-in through the provider: %s", e)
        return RedirectResponse(f"/login?error={e.code}", status_code=303)
    resp = RedirectResponse(url, status_code=303)
    _set_sign_in_cookie(resp, request, browser)
    return resp


@app.get("/auth/callback", include_in_schema=False)
def finish_sign_in(request: Request, state: str = "", code: str = "", error: str = "", iss: str = ""):
    cfg, me = users.settings(), _user(request)
    linking, token = me is not None, None
    try:
        entry = oauth.take(state, request.cookies.get(_cookie_name(request, "signin")))
        linking = entry["user_id"] is not None
        if not oauth.ready(cfg) or oauth.issuer(cfg) != oauth.issuer(entry["cfg"]):
            raise oauth.SignInError("expired", "the provider was changed meanwhile")
        if error or not code:
            raise oauth.SignInError("failed", "cancelled or refused at the provider")
        if iss and cfg["provider_kind"] == "oidc" and iss.rstrip("/") != oauth.issuer(cfg):
            raise oauth.SignInError("failed", "answer from another provider")
        if linking and (not me or me["id"] != entry["user_id"]):
            raise oauth.SignInError("expired", "another user is logged in now")
        who = oauth.finish(entry, code)
        if linking:
            oauth.link(me["id"], who)
        else:
            token = users.open_session(oauth.user_for(cfg, who))
        result = "/?account=linked" if linking else "/"
    except (oauth.SignInError, users.Refused) as e:
        log.warning("sign-in through the provider: %s", e)
        problem = e.code if isinstance(e, oauth.SignInError) else "refused"
        result = f"/?account={problem}" if linking and me else f"/login?error={problem}"
    resp = RedirectResponse(result, status_code=303)
    resp.delete_cookie(_cookie_name(request, "signin"), path="/auth")
    if token:
        _set_login_cookie(resp, request, token)
    return resp


# ---------------------------------------------------------------- status

def _base_url(request: Request) -> str:
    return (db.setting("base_url") or str(request.base_url)).rstrip("/")


@app.get("/api/status", **doc(oa.STATUS, "Get status", S.Status))
def get_status(request: Request):
    """Counts, running and waiting jobs, stream test progress, and the links for your player.
    Background work is done when `job.pending` is empty. Viewers get no links and no log."""
    base = _base_url(request)
    token = db.setting("output_token")
    tq = f"?token={token}" if token else ""
    counts = db.one(
        """SELECT (SELECT COUNT(*) FROM sources) AS sources,
                  (SELECT COUNT(*) FROM streams WHERE active=1) AS streams,
                  (SELECT COUNT(*) FROM streams WHERE active=1 AND status='ok') AS streams_ok,
                  (SELECT COUNT(*) FROM streams WHERE active=1 AND status='dead') AS streams_dead,
                  (SELECT COUNT(DISTINCT channel_id) FROM streams WHERE channel_id IS NOT NULL) AS channels,
                  (SELECT COUNT(*) FROM channels c WHERE enabled=1 AND EXISTS
                      (SELECT 1 FROM streams s WHERE s.channel_id=c.id)) AS channels_enabled,
                  (SELECT COUNT(*) FROM channels c WHERE enabled=1
                      AND EXISTS (SELECT 1 FROM channel_epg e WHERE e.channel_id=c.id) AND EXISTS
                      (SELECT 1 FROM streams s WHERE s.channel_id=c.id)) AS channels_with_epg,
                  (SELECT COUNT(*) FROM epg_sources) AS epg_sources"""
    )
    viewer = _is_viewer(request)
    return {
        "version": __version__,
        "counts": counts,
        "job": {**jobs.state, "pending": jobs.pending()} | ({"log": []} if viewer else {}),
        "probe": probe.progress,
        "urls": {"playlist": "", "epg": ""} if viewer else
                {"playlist": f"{base}/playlist.m3u{tq}", "epg": f"{base}/epg.xml.gz{tq}"},
    }


@app.post("/api/jobs/{name}", **doc(oa.STATUS, "Start a job", S.Queued, (404,)))
def run_job(name: JobName, scope: TestScope = "enabled"):
    """`refresh_all` refreshes every source and guide, `test_streams` tests streams, `rebuild` rebuilds the
    playlist and guide. The answer comes before the work is finished; follow it with `GET /api/status`."""
    if name not in ("rebuild", "refresh_all", "test_streams"):
        raise HTTPException(404, "unknown job")
    args = (scope,) if name == "test_streams" else ()
    return {"queued": jobs.enqueue(name, *args)}


# ---------------------------------------------------------------- sources

SOURCE_FIELDS = ("name", "type", "url", "username", "password", "user_agent", "xtream_output",
                 "max_connections", "priority", "enabled", "refresh_hours", "new_groups_enabled")


def _source_out(s: dict) -> dict:
    s = dict(s)
    s["password"] = "********" if s.get("password") else ""
    return s


@app.get("/api/sources", **doc(oa.SOURCES, "List sources", list[S.Source]))
def list_sources():
    """Highest priority first. Passwords are masked, but an M3U `url` may contain your provider login."""
    return [_source_out(s) for s in db.q("SELECT * FROM sources ORDER BY priority DESC, id")]


@app.post("/api/sources", **doc(oa.SOURCES, "Add a source", S.Created, (400,)))
def create_source(body: S.SourceCreate):
    """The first refresh and a rebuild run in the background; follow them with `GET /api/status`."""
    data = body.sent()
    vals = {k: data[k] for k in SOURCE_FIELDS if k in data}
    if not vals.get("name") or not vals.get("url") or vals.get("type") not in ("m3u", "xtream"):
        raise HTTPException(400, "name, type (m3u|xtream) and url are required")
    cols = ",".join(vals)
    cur = db.run(f"INSERT INTO sources({cols}) VALUES({','.join('?' * len(vals))})", list(vals.values()))
    jobs.enqueue("refresh_source", cur.lastrowid)
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.post("/api/sources/upload", **doc(oa.SOURCES, "Upload an M3U file", S.Created, (400,)))
async def upload_source(name: Annotated[str, Form(description="Your name for the source.")],
                        file: Annotated[UploadFile, File(description="The `.m3u` or `.m3u8` file.")]):
    """Adds the file as a source that is never refreshed. It is read in the background;
    follow that with `GET /api/status`."""
    up = config.DATA_DIR / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    dest = up / f"{secrets.token_hex(6)}.m3u"
    dest.write_bytes(await file.read())
    cur = db.run("INSERT INTO sources(name, type, url, refresh_hours) VALUES(?, 'm3u', ?, 0)",
                 (name, f"file://{dest}"))
    jobs.enqueue("refresh_source", cur.lastrowid)
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.put("/api/sources/{sid}", **doc(oa.SOURCES, "Change a source", S.Ok, (400,)))
def update_source(sid: SourceId, body: S.SourceUpdate):
    """Only the fields you send change. The playlist is rebuilt in the background."""
    data = body.sent()
    vals = {k: data[k] for k in SOURCE_FIELDS if k in data}
    if vals.get("password") == "********":
        vals.pop("password")
    if vals:
        db.run(f"UPDATE sources SET {','.join(f'{k}=?' for k in vals)} WHERE id=?", [*vals.values(), sid])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/sources/{sid}", **doc(oa.SOURCES, "Delete a source", S.Ok))
def delete_source(sid: SourceId):
    """Deletes the source with its streams, categories and own guide. This can't be undone.
    The playlist is rebuilt in the background."""
    db.run("DELETE FROM sources WHERE id=?", (sid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/sources/{sid}/refresh", **doc(oa.SOURCES, "Refresh a source", S.Queued))
def refresh_source(sid: SourceId):
    """Reads the provider's channel list again in the background; follow it with `GET /api/status`."""
    jobs.enqueue("refresh_source", sid)
    jobs.enqueue("rebuild")
    return {"queued": True}


# ---------------------------------------------------------------- groups & filters

@app.get("/api/groups", **doc(oa.CATEGORIES, "List provider categories", list[S.Group]))
def list_groups(source_id: Annotated[int | None, Query(description="Only this source.")] = None,
                search: Annotated[str, Query(description="Part of the category name.")] = ""):
    """Each category with the playlist group it ends up in."""
    sql = ("SELECT g.*, s.name AS source_name FROM groups g JOIN sources s ON s.id=g.source_id "
           "WHERE g.stream_count > 0")
    params: list[Any] = []
    if source_id:
        sql += " AND g.source_id=?"
        params.append(source_id)
    if search:
        sql += " AND g.name LIKE ?"
        params.append(f"%{search}%")
    rows = db.q(sql + " ORDER BY s.priority DESC, s.id, g.name", params)
    rules = categories.load()
    for r in rows:  # what each provider category becomes in the playlist
        out = rules.resolve(r["source_id"], r["name"])
        r["output_group"] = None if out is categories.DROP else out
        r["rule_id"] = rules.rule_for(r["source_id"], r["name"])
    return rows


@app.get("/api/category-rules", **doc(oa.CATEGORIES, "List category rules", list[S.CategoryRule]))
def list_category_rules():
    """In the order they are tried. The first match wins."""
    return db.q("""SELECT r.*, s.name AS source_name FROM category_rules r
                   LEFT JOIN sources s ON s.id=r.source_id ORDER BY r.position, r.id""")


@app.post("/api/category-rules", **doc(oa.CATEGORIES, "Add a category rule", S.Created, (400,)))
def add_category_rule(body: S.CategoryRuleCreate):
    """Maps provider categories to a playlist group, or drops them. The playlist is rebuilt in the background."""
    data = body.sent()
    try:
        v = categories.validate(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if v["source_id"] and not db.one("SELECT id FROM sources WHERE id=?", (v["source_id"],)):
        raise HTTPException(400, f"unknown source {v['source_id']}")
    pos = (db.one("SELECT MAX(position) AS m FROM category_rules")["m"] or 0) + 1
    if data.get("first"):
        pos = (db.one("SELECT MIN(position) AS m FROM category_rules")["m"] or 0) - 1
    cur = db.run("INSERT INTO category_rules(position, source_id, match_type, pattern, action, target_group) "
                 "VALUES(?,?,?,?,?,?)", (pos, v["source_id"], v["match_type"], v["pattern"], v["action"],
                                          v["target_group"]))
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.put("/api/category-rules/{rid}", **doc(oa.CATEGORIES, "Replace a category rule", S.Ok, (400,)))
def update_category_rule(rid: RuleId, body: S.CategoryRuleIn):
    """Send the whole rule: fields left out go back to their defaults. The playlist is rebuilt in the background."""
    data = body.sent()
    try:
        v = categories.validate(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if v["source_id"] and not db.one("SELECT id FROM sources WHERE id=?", (v["source_id"],)):
        raise HTTPException(400, f"unknown source {v['source_id']}")
    db.run("UPDATE category_rules SET source_id=?, match_type=?, pattern=?, action=?, target_group=? WHERE id=?",
           (v["source_id"], v["match_type"], v["pattern"], v["action"], v["target_group"], rid))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/category-rules/{rid}", **doc(oa.CATEGORIES, "Delete a category rule", S.Ok))
def delete_category_rule(rid: RuleId):
    """Its categories go back to their own names. The playlist is rebuilt in the background."""
    db.run("DELETE FROM category_rules WHERE id=?", (rid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/category-rules/reorder", **doc(oa.CATEGORIES, "Reorder category rules", S.Ok, (400,)))
def reorder_category_rules(body: S.IdsIn):
    """Send all rule ids, first to try first. The playlist is rebuilt in the background."""
    data = body.sent()
    ids = [int(i) for i in data.get("ids", [])]
    with db.transaction() as conn:
        conn.executemany("UPDATE category_rules SET position=? WHERE id=?", [(i, rid) for i, rid in enumerate(ids)])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.get("/api/category-suggestions", **doc(oa.CATEGORIES, "Suggest category groups", list[S.CategorySuggestion]))
def category_suggestions():
    """Look-alike categories that no rule covers yet, biggest first."""
    return categories.suggestions()


@app.post("/api/category-suggestions/accept",
          **doc(oa.CATEGORIES, "Accept a category suggestion", S.RulesAdded, (400,)))
def accept_category_suggestion(body: S.CategorySuggestionAccept):
    """Adds one exact rule per category. The playlist is rebuilt in the background."""
    data = body.sent()
    try:
        n = categories.accept(data.get("target_group", ""), list(data.get("categories", [])))
    except ValueError as e:
        raise HTTPException(400, str(e))
    jobs.enqueue("rebuild")
    return {"rules_added": n}


@app.get("/api/group-order", **doc(oa.CATEGORIES, "Get the group order", list[S.GroupOrderItem]))
def get_group_order():
    """Playlist groups: the ones you ordered first, the rest alphabetically."""
    pos = categories.group_positions()
    names = [r["name"] for r in db.q(
        """SELECT DISTINCT group_title AS name FROM channels c
           WHERE EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)""")]
    names.sort(key=lambda n: (pos.get(n, 10**6), (n or "").lower()))
    return [{"name": n, "ordered": n in pos} for n in names]


@app.put("/api/group-order", **doc(oa.CATEGORIES, "Set the group order", list[S.GroupOrderItem], (400,)))
def put_group_order(body: S.GroupOrderIn):
    """Replaces the order and returns the result. Automatic channel numbers follow it.
    The playlist is rebuilt in the background."""
    data = body.sent()
    categories.set_group_order([str(n) for n in data.get("names", [])])
    jobs.enqueue("rebuild")
    return get_group_order()


@app.post("/api/groups/bulk", **doc(oa.CATEGORIES, "Switch categories on or off", S.Updated, (400,)))
def bulk_groups(body: S.GroupsBulk):
    """Categories that are off are dropped before channels are merged. The playlist is rebuilt in the background."""
    data = body.sent()
    ids = [int(i) for i in data.get("ids", [])]
    if ids:
        db.run(f"UPDATE groups SET enabled=? WHERE id IN ({','.join('?' * len(ids))})",
               [1 if data.get("enabled") else 0, *ids])
    jobs.enqueue("rebuild")
    return {"updated": len(ids)}


@app.get("/api/filters", **doc(oa.CATEGORIES, "List name filters", list[S.NameFilter]))
def list_filters():
    """Streams whose name matches any of these are left out."""
    return db.q("SELECT * FROM name_filters ORDER BY id")


@app.post("/api/filters", **doc(oa.CATEGORIES, "Add a name filter", S.Ok, (400,)))
def add_filter(body: S.FilterIn):
    """Leaves out every stream whose name matches. The playlist is rebuilt in the background."""
    data = body.sent()
    pattern = (data.get("pattern") or "").strip()
    try:
        re.compile(pattern)
    except re.error as e:
        raise HTTPException(400, f"bad regex: {e}")
    if not pattern:
        raise HTTPException(400, "pattern required")
    db.run("INSERT INTO name_filters(pattern) VALUES(?)", (pattern,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/filters/{fid}", **doc(oa.CATEGORIES, "Delete a name filter", S.Ok))
def delete_filter(fid: FilterId):
    """Streams it left out come back. The playlist is rebuilt in the background."""
    db.run("DELETE FROM name_filters WHERE id=?", (fid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


# ---------------------------------------------------------------- channels

@app.get("/api/channels", **doc(oa.CHANNELS, "Find channels", S.ChannelPage))
def list_channels(
    request: Request,
    search: Annotated[str, Query(description="Part of the channel name.")] = "",
    group: Annotated[str, Query(description="Exact playlist group.")] = "",
    enabled: Annotated[str, _choice("`1` for channels in the playlist, `0` for switched-off ones.", "", "1", "0")] = "",
    health: Annotated[str, _choice("`ok`: a stream works. `dead`: all streams failed. `untested`: none works and "
                                   "some are untested.", "", "ok", "dead", "untested")] = "",
    epg: Annotated[str, _choice("Channels with (`matched`) or without (`missing`) a guide.",
                                "", "matched", "missing")] = "",
    page: Annotated[int, Query(description="Page number, from 1.")] = 1,
    size: Annotated[int, Query(description="Channels per page, at most 1000.", le=1000)] = 100,
):
    """Merged channels that have at least one stream, in pages. All filters are combined. Viewers only get
    switched-on channels."""
    if _is_viewer(request):
        enabled = "1"
    where = ["EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)"]
    params: list[Any] = []
    if search:
        where.append("(c.name LIKE ? OR c.auto_name LIKE ?)")
        params += [f"%{search}%"] * 2
    if group:
        where.append("c.group_title=?")
        params.append(group)
    if enabled in ("0", "1"):
        where.append("c.enabled=?")
        params.append(int(enabled))
    if epg == "missing":
        where.append("NOT EXISTS (SELECT 1 FROM channel_epg e WHERE e.channel_id=c.id)")
    elif epg == "matched":
        where.append("EXISTS (SELECT 1 FROM channel_epg e WHERE e.channel_id=c.id)")
    agg = """(SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id) AS stream_count,
             (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS ok_count,
             (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='dead') AS dead_count,
             (SELECT MAX(height) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS best_height,
             (SELECT MAX(fps) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS best_fps"""
    base = f"SELECT c.*, {agg} FROM channels c WHERE {' AND '.join(where)}"
    if health == "ok":
        base = f"SELECT * FROM ({base}) WHERE ok_count>0"
    elif health == "dead":
        base = f"SELECT * FROM ({base}) WHERE dead_count=stream_count"
    elif health == "untested":
        base = f"SELECT * FROM ({base}) WHERE ok_count=0 AND dead_count<stream_count"
    total = db.one(f"SELECT COUNT(*) AS n FROM ({base})", params)["n"]
    rows = db.q(f"{base} ORDER BY COALESCE(number, 999999), group_title, name LIMIT ? OFFSET ?",
                [*params, size, (max(page, 1) - 1) * size])
    if rows:  # show the number each channel gets in the playlist, auto-numbered ones too
        numbers = {c["id"]: c["number"] for c in output.output_channels()}
        for r in rows:
            r["out_number"] = numbers.get(r["id"])
    return {"total": total, "page": page, "size": size, "items": rows}


@app.get("/api/channel-groups", **doc(oa.CHANNELS, "List playlist groups", list[S.ChannelGroup]))
def channel_groups(request: Request):
    """Every group with its number of channels. For viewers only switched-on channels count."""
    return db.q("""SELECT group_title AS name, COUNT(*) AS count, SUM(enabled) AS enabled
                   FROM channels c WHERE EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id) AND enabled>=?
                   GROUP BY group_title ORDER BY group_title""", (int(_is_viewer(request)),))


@app.get("/api/channels/{cid}", **doc(oa.CHANNELS, "Get a channel", S.ChannelDetail, (404,)))
def get_channel(cid: ChannelId):
    """The channel with its streams (best first) and guides. Stream links can contain your provider login."""
    ch = db.one("SELECT * FROM channels WHERE id=?", (cid,))
    if not ch:
        raise HTTPException(404)
    sts = output.channel_streams(cid)
    for s in sts:
        s.pop("headers", None)
        s.pop("source_ua", None)
    ch["streams"] = sts
    ch["guides"] = _channel_guides(cid)
    return ch


@app.put("/api/channels/{cid}", **doc(oa.CHANNELS, "Change a channel", S.Ok, (400, 404)))
def update_channel(cid: ChannelId, body: S.ChannelUpdate):
    """Only the fields you send change, and your changes survive refreshes. An unknown id is ignored; 404 comes
    only with the deprecated guide fields. The playlist is rebuilt in the background."""
    data = body.sent()
    sets, params = [], []
    for f in ("name", "group_title", "logo"):
        if f in data:
            ov = "name_override" if f == "name" else f"{f.split('_')[0]}_override"
            if data[f] in (None, ""):
                # clearing a field goes back to the automatic value on next rebuild
                sets.append(f"{ov}=0")
            else:
                sets += [f"{f}=?", f"{ov}=1"]
                params.append(data[f])
    if "number" in data:
        sets.append("number=?")
        params.append(int(data["number"]) if data["number"] not in (None, "") else None)
    if "enabled" in data:
        sets.append("enabled=?")
        params.append(1 if data["enabled"] else 0)
    if "epg_channel_id" in data:  # older single-guide form, kept for API clients
        if data["epg_channel_id"]:
            _set_guides(cid, {"guides": [{"epg_source_id": data["epg_source_id"],
                                          "xml_id": data["epg_channel_id"]}]})
        elif data.get("epg_auto"):
            _set_guides(cid, {"auto": True})
        else:
            _set_guides(cid, {"guides": []})
    if sets:
        db.run(f"UPDATE channels SET {','.join(sets)} WHERE id=?", [*params, cid])
    jobs.enqueue("rebuild")
    return {"ok": True}


def _channel_guides(cid: int) -> list[dict]:
    rows = db.q(
        """SELECT e.rank, e.epg_source_id, e.xml_id, e.how, s.name AS source_name, s.enabled AS source_enabled,
                  x.display_names, x.icon
           FROM channel_epg e JOIN epg_sources s ON s.id=e.epg_source_id
           LEFT JOIN epg_channels x ON x.epg_source_id=e.epg_source_id AND x.xml_id=e.xml_id
           WHERE e.channel_id=? ORDER BY e.rank""", (cid,))
    for r in rows:
        r["display_names"] = json.loads(r["display_names"] or "[]")
    return rows


def _set_guides(cid: int, data: dict) -> None:
    if not db.one("SELECT id FROM channels WHERE id=?", (cid,)):
        raise HTTPException(404, "channel not found")
    if data.get("auto"):
        db.run("UPDATE channels SET epg_manual=0 WHERE id=?", (cid,))
        return
    if not isinstance(data.get("guides"), list):
        raise HTTPException(400, 'send {"guides": [...]} or {"auto": true}')
    guides, seen = [], set()
    for g in data["guides"]:
        key = (int(g["epg_source_id"]), str(g["xml_id"]))
        if key in seen:
            continue
        if not db.one("SELECT id FROM epg_sources WHERE id=?", (key[0],)):
            raise HTTPException(400, f"unknown guide source {key[0]}")
        seen.add(key)
        guides.append((*key, None))
    with db.transaction() as conn:
        conn.execute("UPDATE channels SET epg_manual=1 WHERE id=?", (cid,))
        db.set_channel_guides(conn, cid, guides)


def _listing_window(hours_past: float, hours_future: float):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=min(max(hours_past, 0), 48)), now + timedelta(hours=min(max(hours_future, 1), 24 * 14))


def _iso_programmes(progs: list[dict]) -> list[dict]:
    return [{**p, "start": p["start"].isoformat(), "stop": p["stop"].isoformat()} for p in progs]


@app.get("/api/channels/{cid}/listings", **doc(oa.GUIDE, "Compare a channel's guides", S.ChannelListings, (404,)))
def channel_listings(request: Request, cid: ChannelId, hours_past: HoursPast = 2, hours_future: HoursFuture = 24):
    """What each of the channel's guides lists for the window, and the merged result
    that goes into epg.xml, so guides can be compared side by side."""
    if not db.one("SELECT id FROM channels WHERE id=? AND enabled>=?", (cid, int(_is_viewer(request)))):
        raise HTTPException(404)
    lo, hi = _listing_window(hours_past, hours_future)
    guides = [g for g in _channel_guides(cid) if g["source_enabled"]]
    r = epg.compare([(g["epg_source_id"], g["xml_id"]) for g in guides], lo, hi)
    return {
        "from": lo.isoformat(), "to": hi.isoformat(),
        "guides": [{"epg_source_id": g["epg_source_id"], "xml_id": g["xml_id"], "source_name": g["source_name"],
                    "programmes": _iso_programmes(p)} for g, p in zip(guides, r["guides"])],
        "merged": _iso_programmes(r["merged"]),
    }


@app.get("/api/epg-sources/{eid}/listings", **doc(oa.GUIDE, "Preview a guide channel", S.GuideListings, (404,)))
def guide_channel_listings(eid: EpgSourceId, xml_id: XmlId, hours_past: HoursPast = 2, hours_future: HoursFuture = 24):
    """Listings of any one guide channel, to preview it before adding it to a channel."""
    src = db.one("SELECT name FROM epg_sources WHERE id=?", (eid,))
    if not src:
        raise HTTPException(404)
    lo, hi = _listing_window(hours_past, hours_future)
    return {"epg_source_id": eid, "xml_id": xml_id, "source_name": src["name"],
            "programmes": _iso_programmes(epg.listings(eid, xml_id, lo, hi))}


@app.put("/api/channels/{cid}/epg", **doc(oa.GUIDE, "Set a channel's guides", S.ChannelGuides, (400, 404)))
def put_channel_guides(cid: ChannelId, body: S.ChannelGuidesIn):
    """Send `guides` in order, an empty list for no guide, or `auto` to go back to automatic matching.
    The playlist is rebuilt in the background."""
    data = body.sent()
    _set_guides(cid, data)
    jobs.enqueue("rebuild")
    return {"guides": _channel_guides(cid)}


@app.post("/api/channels/bulk", **doc(oa.CHANNELS, "Change many channels", S.Updated, (400,)))
def bulk_channels(body: S.ChannelsBulk):
    """Switches channels on or off, moves them to a group, or both. The playlist is rebuilt in the background."""
    data = body.sent()
    ids = [int(i) for i in data.get("ids", [])]
    if data.get("all_in_group") is not None:
        ids = [r["id"] for r in db.q("SELECT id FROM channels WHERE group_title=?", (data["all_in_group"],))]
    if ids and "enabled" in data:
        db.run(f"UPDATE channels SET enabled=? WHERE id IN ({','.join('?' * len(ids))})",
               [1 if data["enabled"] else 0, *ids])
    if ids and data.get("group_title"):
        db.run(f"UPDATE channels SET group_title=?, group_override=1 WHERE id IN ({','.join('?' * len(ids))})",
               [data["group_title"], *ids])
    jobs.enqueue("rebuild")
    return {"updated": len(ids)}


@app.post("/api/channels/test", **doc(oa.CHANNELS, "Test several channels", S.TestQueued, (400,)))
def test_selected_channels(body: S.IdsIn):
    """Tests all streams of these channels in the background; follow it with `GET /api/status`."""
    data = body.sent()
    ids = tuple(sorted({int(i) for i in data.get("ids", [])}))
    if not ids:
        raise HTTPException(400, "no channels selected")
    return {"queued": jobs.enqueue("test_channels", ids), "channels": len(ids),
            "streams": len(jobs.channel_stream_ids(ids))}


def _need(table: str, row_id: int) -> None:
    if not db.one(f"SELECT id FROM {table} WHERE id=?", (row_id,)):
        raise HTTPException(404, f"{table.rstrip('s')} {row_id} not found")


@app.post("/api/channels/{cid}/merge", **doc(oa.CHANNELS, "Merge channels", S.Ok, (400, 404)))
def merge_into(cid: ChannelId, body: S.IdsIn):
    """Moves the streams of the channels in `ids` into this one and deletes those channels.
    To take a stream out again, detach it. The playlist is rebuilt in the background."""
    data = body.sent()
    _need("channels", cid)
    merge.merge_channels(cid, [int(i) for i in data.get("ids", [])])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/channels/{cid}/test", **doc(oa.CHANNELS, "Test a channel", S.Queued))
def test_channel(cid: ChannelId):
    """Tests all its streams in the background; follow it with `GET /api/status`."""
    return {"queued": jobs.enqueue("test_channel", cid)}


@app.post("/api/channels/cleanup", **doc(oa.CHANNELS, "Delete empty channels", S.Deleted))
def cleanup_channels():
    """Deletes channels that no source offers any more, with your changes to them. This can't be undone."""
    return {"deleted": merge.delete_empty_channels()}


@app.post("/api/streams/{sid}/detach", **doc(oa.STREAMS, "Split a stream into its own channel", S.Detached, (400, 404)))
def detach_stream(sid: StreamId, body: S.StreamDetach | None = None):
    """The stream stays split and is never merged back automatically. The playlist is rebuilt in the background."""
    data = body.sent() if body else {}
    _need("streams", sid)
    cid = merge.detach_stream(sid, data.get("name"))
    jobs.enqueue("rebuild")
    return {"channel_id": cid}


@app.post("/api/streams/{sid}/move", **doc(oa.STREAMS, "Move a stream to another channel", S.Ok, (400, 404)))
def move_stream(sid: StreamId, body: S.StreamMove):
    """The stream stays there through refreshes. The playlist is rebuilt in the background."""
    data = body.sent()
    _need("streams", sid)
    _need("channels", data["channel_id"])
    merge.move_stream(sid, data["channel_id"])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/streams/{sid}/unpin", **doc(oa.STREAMS, "Undo a move or split", S.Ok))
def unpin_stream(sid: StreamId):
    """Lets automatic merging place the stream again. The playlist is rebuilt in the background."""
    db.run("UPDATE streams SET pinned_channel_id=NULL WHERE id=?", (sid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/streams/{sid}/prefer", **doc(oa.STREAMS, "Prefer a stream", S.Ok, (400,)))
def prefer_stream(sid: StreamId, body: S.StreamPrefer):
    """A preferred stream is used before all others of its channel, whatever the tests say."""
    data = body.sent()
    db.run("UPDATE streams SET preference=? WHERE id=?", (int(data.get("preference", 0)), sid))
    return {"ok": True}


@app.post("/api/streams/{sid}/test", **doc(oa.STREAMS, "Test a stream now", S.ProbeResult))
def test_stream(sid: StreamId):
    """Unlike the other tests this one answers when it is done, which can take as long as the test timeout.
    An unknown stream answers with status `unknown`."""
    return probe.test_stream(sid)


# ---------------------------------------------------------------- EPG

EPG_FIELDS = ("name", "url", "priority", "enabled", "refresh_hours")


@app.get("/api/epg-sources", **doc(oa.GUIDE, "List guide sources", list[S.EpgSource]))
def list_epg_sources():
    """Highest priority first. Provider guides are added automatically."""
    rows = db.q("SELECT * FROM epg_sources ORDER BY priority DESC, id")
    for r in rows:
        if "password=" in r["url"]:
            r["url"] = re.sub(r"password=[^&]*", "password=********", r["url"])
    return rows


@app.post("/api/epg-sources", **doc(oa.GUIDE, "Add a guide source", S.Created, (400,)))
def add_epg_source(body: S.EpgSourceCreate):
    """The guide is downloaded and matched in the background; follow it with `GET /api/status`."""
    data = body.sent()
    vals = {k: data[k] for k in EPG_FIELDS if k in data}
    if not vals.get("name") or not vals.get("url"):
        raise HTTPException(400, "name and url required")
    cur = db.run(f"INSERT INTO epg_sources({','.join(vals)}) VALUES({','.join('?' * len(vals))})",
                 list(vals.values()))
    jobs.enqueue("refresh_epg", cur.lastrowid)
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.put("/api/epg-sources/order", **doc(oa.GUIDE, "Reorder guide sources", S.Ok, (400,)))
def order_epg_sources(body: S.IdsIn):
    """Send the guide source ids, most important first. This sets their priorities.
    The playlist is rebuilt in the background."""
    data = body.sent()
    ids = [int(i) for i in data.get("ids") or []]
    with db.transaction() as conn:
        for i, eid in enumerate(ids):
            conn.execute("UPDATE epg_sources SET priority=? WHERE id=?", (len(ids) - i, eid))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.put("/api/epg-sources/{eid}", **doc(oa.GUIDE, "Change a guide source", S.Ok, (400,)))
def update_epg_source(eid: EpgSourceId, body: S.EpgSourceUpdate):
    """Only the fields you send change. The playlist is rebuilt in the background."""
    data = body.sent()
    vals = {k: data[k] for k in EPG_FIELDS if k in data}
    if "url" in vals and "********" in vals["url"]:
        vals.pop("url")
    if vals:
        db.run(f"UPDATE epg_sources SET {','.join(f'{k}=?' for k in vals)} WHERE id=?", [*vals.values(), eid])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/epg-sources/{eid}", **doc(oa.GUIDE, "Delete a guide source", S.Ok))
def delete_epg_source(eid: EpgSourceId):
    """Channels that used it fall back to their next guide. This can't be undone.
    The playlist is rebuilt in the background."""
    with db.transaction() as conn:
        conn.execute("DELETE FROM epg_sources WHERE id=?", (eid,))
        db.sync_primary_guides(conn)
    epg.cache_path(eid).unlink(missing_ok=True)
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/epg-sources/{eid}/refresh", **doc(oa.GUIDE, "Refresh a guide source", S.Queued))
def refresh_epg_source(eid: EpgSourceId):
    """Downloads it again in the background; follow it with `GET /api/status`."""
    jobs.enqueue("refresh_epg", eid)
    jobs.enqueue("rebuild")
    return {"queued": True}


@app.get("/api/public-epg", **doc(oa.GUIDE, "List public guide catalogs", list[S.PublicCatalog]))
def list_public_catalogs():
    """Websites with free guides that can be added in one step."""
    return [{"key": k, "title": c["title"], "homepage": c["homepage"], "note": c["note"],
             "refresh_hours": c["refresh_hours"]} for k, c in public_epg.CATALOGS.items()]


@app.get("/api/public-epg/{catalog}", **doc(oa.GUIDE, "List the guides in a catalog", S.PublicGuides, (404,)))
def public_catalog(catalog: CatalogKey,
                   refresh: Annotated[bool, Query(description="Read the website again now.")] = False):
    """Read from the website and kept for 6 hours. When the site can't be read, a built-in list is returned."""
    if catalog not in public_epg.CATALOGS:
        raise HTTPException(404, "unknown catalog")
    entries, error = public_epg.catalog(catalog, refresh)
    have = {r["url"] for r in db.q("SELECT url FROM epg_sources")}
    return {"entries": [{**e, "added": e["url"] in have} for e in entries], "error": error}


@app.post("/api/public-epg/{catalog}", **doc(oa.GUIDE, "Add public guides", S.PublicGuidesAdded, (400, 404)))
def add_public_guides(catalog: CatalogKey, body: S.PublicGuidesAdd):
    """Adds each guide as a guide source. Unknown ids and guides you already have are skipped.
    They are downloaded in the background; follow that with `GET /api/status`."""
    data = body.sent()
    if catalog not in public_epg.CATALOGS:
        raise HTTPException(404, "unknown catalog")
    cat = public_epg.CATALOGS[catalog]
    wanted = {str(i) for i in data.get("ids") or []}
    entries, _ = public_epg.catalog(catalog)
    priority = int(data.get("priority") or 0)
    hours = float(data.get("refresh_hours") or cat["refresh_hours"])
    added = []
    with db.transaction() as conn:
        have = {r["url"] for r in conn.execute("SELECT url FROM epg_sources")}
        for e in entries:
            if e["id"] in wanted and e["url"] not in have:
                cur = conn.execute(
                    "INSERT INTO epg_sources(name, url, priority, refresh_hours) VALUES(?,?,?,?)",
                    (f"{cat['title']}: {e['name']}", e["url"], priority, hours))
                added.append(cur.lastrowid)
                have.add(e["url"])
    for eid in added:
        jobs.enqueue("refresh_epg", eid)
    if added:
        jobs.enqueue("rebuild")
    return {"added": len(added), "ids": added}


@app.get("/api/epg-channels", **doc(oa.GUIDE, "Search guide channels", list[S.EpgChannel]))
def search_epg_channels(search: Annotated[str, Query(description="Part of the id or name.")] = "",
                        limit: Annotated[int, Query(description="Most results to return.")] = 50):
    """Finds channels in all guide sources by id or name, to use with `PUT /api/channels/{cid}/epg`."""
    return db.q(
        """SELECT x.epg_source_id, x.xml_id, x.display_names, x.icon, s.name AS source_name
           FROM epg_channels x JOIN epg_sources s ON s.id=x.epg_source_id
           WHERE x.xml_id LIKE ? OR x.display_names LIKE ? ORDER BY s.priority DESC, x.xml_id LIMIT ?""",
        (f"%{search}%", f"%{search}%", limit),
    )


# ---------------------------------------------------------------- settings

@app.get("/api/settings", **doc(oa.SETTINGS, "Get settings", S.Settings))
def get_settings():
    """All options. The AI key and Plex token are never returned, only whether one is saved. The
    access token is returned."""
    out = {k: v for k, v in db.get_settings().items() if not k.startswith("_")}
    # the AI key is write-only: say whether one is stored, never send it back
    out["ai_api_key_set"] = bool(out.get("ai_api_key"))
    out["ai_api_key"] = ""
    out["plex_token_set"] = bool(out.get("plex_token"))
    out["plex_token"] = ""
    out["admin_password_set"] = api_keys.password_set()
    return out


@app.put("/api/settings", **doc(oa.SETTINGS, "Change settings", S.Settings, (400,)))
def put_settings(body: S.SettingsUpdate, request: Request):
    """Only the fields you send change; the result is returned. Send `output_token` as `generate` for a new
    token (update the link in your player afterwards). `ai_api_key` and `plex_token` are write-only: blank
    keeps the saved one and `clear` removes it. The playlist is rebuilt in the background unless only AI, API or
    web player options changed. API keys and editors can't change `api_enabled` or `api_key_required`."""
    data = body.sent()
    for k in ("api_enabled", "api_key_required"):
        if k in data and getattr(request.state, "api_key", None):
            raise HTTPException(403, f"{k} can't be changed with an API key")
        if k in data and (_user(request) or {"role": "admin"})["role"] != "admin":
            raise HTTPException(403, f"Only an admin can change {k}")
        if data.get(k, True) is None:  # blank must not read as "off"
            data.pop(k)
    if data.get("output_mode") not in (None, "redirect", "proxy", "direct"):
        raise HTTPException(400, "output_mode must be redirect, proxy or direct")
    if data.get("output_token") == "generate":
        data["output_token"] = secrets.token_urlsafe(16)
    if data.get("ai_provider") not in (None, "", "anthropic", "openai"):
        raise HTTPException(400, "ai_provider must be empty, anthropic or openai")
    if "ai_api_key" in data:
        key = (data.pop("ai_api_key") or "").strip()
        if key == "clear":
            data["ai_api_key"] = ""
        elif key:  # empty keeps the stored key
            data["ai_api_key"] = key
    if "plex_token" in data:
        token = (data.pop("plex_token") or "").strip()
        if token:
            data["plex_token"] = "" if token == "clear" else token
    if "plex_groups" in data:
        data["plex_groups"] = sorted({g for g in data["plex_groups"] or [] if g})
    # a different model or server has its own context window: forget the learned one
    cur = db.get_settings()
    if any(k in data and data[k] != cur.get(k) for k in ("ai_provider", "ai_model", "ai_base_url")) \
            and data.get("ai_context_tokens", cur["ai_context_tokens"]) == cur["ai_context_tokens"]:
        data["ai_context_tokens"] = 0
    same_playlist = all(k.startswith(("ai_", "api_", "player_")) for k in data)
    db.set_settings(data)
    if same_playlist:
        return get_settings()
    jobs.enqueue("rebuild")
    return get_settings()


# ---------------------------------------------------------------- web player

NO_SESSION = "This player session has ended"


@app.post("/api/player/sessions", **doc(oa.PLAYER, "Start watching a channel", S.PlayerSession, (400, 404)))
def start_player(body: S.PlayerStart, request: Request):
    """Opens the channel for a browser and answers before the video is there: ask for the session until `state` is
    `playing`, then play `playlist` with any HLS player. Sessions of the same channel share one provider
    connection. A session ends after 90 seconds without a request, so keep reading it or its video."""
    if body.sent().get("channel_id") is None:
        raise HTTPException(400, "channel_id is required")
    if _is_viewer(request) and not db.one("SELECT id FROM channels WHERE id=? AND enabled=1", (body.channel_id,)):
        _no_channel()
    return player.start(body.channel_id, body.stream_id) or _no_channel()


def _no_channel():
    raise HTTPException(404, "channel or stream not found")


@app.get("/api/player/sessions", **doc(oa.PLAYER, "List who is watching", list[S.PlayerSession]))
def list_player_sessions():
    """Every open session, on all devices."""
    return player.list_sessions()


@app.get("/api/player/sessions/{pid}", **doc(oa.PLAYER, "Get a player session", S.PlayerSession, (404,)))
def get_player_session(pid: PlayerId):
    """What the session is doing. Reading it also keeps it open."""
    session = player.get(pid)
    if not session:
        raise HTTPException(404, NO_SESSION)
    return session.info()


@app.delete("/api/player/sessions/{pid}", **doc(oa.PLAYER, "Stop watching", S.Ok, (404,)))
def stop_player(pid: PlayerId):
    """Closes the provider connection if nobody else watches the channel."""
    if not player.stop(pid):
        raise HTTPException(404, NO_SESSION)
    return {"ok": True}


@app.get("/api/player/sessions/{pid}/{name}", **doc(oa.PLAYER, "Get the video", errors=(404,),
         response_class=Response, responses={200: {"description": "The HLS playlist or a piece of video", "content": {
             "application/vnd.apple.mpegurl": {"schema": {"type": "string"}},
             "video/mp2t": {"schema": {"type": "string", "format": "binary"}}}}}))
def get_player_file(pid: PlayerId, name: Annotated[str, PathParam(
        description="`live.m3u8`, or a file named in it.", examples=["live.m3u8"])]):
    """For the HLS player: `live.m3u8` lists the newest pieces, a few seconds each."""
    data = player.read_file(pid, name)
    if data is None:
        raise HTTPException(404, "not there (any more)")
    return Response(data, media_type="application/vnd.apple.mpegurl" if name.endswith(".m3u8") else "video/mp2t",
                    headers={"Cache-Control": "no-store"})


@app.get("/api/player/view", **doc(oa.PLAYER, "Get the Watch tab's layout", S.PlayerView))
def get_player_view(request: Request):
    """The layout and channels last used on the Watch tab. While login is on, each user has their own."""
    return player.view((_user(request) or {}).get("id"), _is_viewer(request))


@app.put("/api/player/view", **doc(oa.PLAYER, "Remember the Watch tab's layout", S.PlayerView, (400,)))
def put_player_view(body: S.PlayerViewIn, request: Request):
    """Only stores it: nothing starts or stops playing."""
    player.save_view(body.layout, body.channels, body.sound, body.volume, (_user(request) or {}).get("id"))
    return get_player_view(request)


# ---------------------------------------------------------------- API keys

@app.get("/api/keys", **doc(oa.KEYS, "List API keys", list[S.ApiKey]))
def list_api_keys():
    """Every key with its access, expiry and last use. Only the first characters of a key are shown."""
    return api_keys.list_keys()


@app.post("/api/keys", **doc(oa.KEYS, "Create an API key", S.ApiKeyCreated, (400,)))
def create_api_key(body: S.ApiKeyCreate):
    """The answer holds the full `key`. Save it now: it can't be shown again."""
    return api_keys.create(body.name, body.access, body.expires_in_days)


@app.put("/api/keys/{kid}", **doc(oa.KEYS, "Change an API key", S.ApiKey, (400, 404)))
def update_api_key(kid: KeyId, body: S.ApiKeyUpdate):
    """Only the fields you send change. The expiry can't be changed; create a new key instead."""
    api_keys.update(kid, body.sent())
    return api_keys.get(kid) or _missing_key(kid)


@app.delete("/api/keys/{kid}", **doc(oa.KEYS, "Remove an API key", S.Ok, (404,)))
def delete_api_key(kid: KeyId):
    """Programs that use it are refused from now on. This can't be undone."""
    return {"ok": True} if api_keys.delete(kid) else _missing_key(kid)


def _missing_key(kid: int):
    raise HTTPException(404, f"API key {kid} not found")


# ---------------------------------------------------------------- users and login

def _me(request: Request) -> dict:
    if not users.settings()["enabled"]:
        raise HTTPException(409, "Login is off")
    return _user(request) or _only_web_ui()


def _only_web_ui():
    raise HTTPException(403, "This only works in the web UI, for the user who is logged in")


@app.post("/api/auth/login", **doc(oa.LOGIN, "Log in", S.Ok, (409, 429)))
def log_in(body: S.LoginIn, request: Request, response: Response):
    """For the login page: a login is a cookie that only the web UI can use. Programs need an API key."""
    if "json" not in request.headers.get("content-type", ""):  # what another website's form can't send
        raise HTTPException(400, "body: Must be a JSON object, sent with Content-Type: application/json")
    if not users.settings()["enabled"]:
        raise HTTPException(409, "Login is off")
    token = users.log_in(body.name, body.password, _address(request))
    users.close_session(_login_cookie(request))  # its cookie is replaced
    _set_login_cookie(response, request, token)
    return {"ok": True}


@app.post("/api/auth/logout", **doc(oa.LOGIN, "Log out", S.Ok, (409,)))
def log_out(request: Request, response: Response):
    """Ends this browser's login. A copy of its cookie stops working too."""
    _me(request)
    users.close_session(_login_cookie(request))
    response.delete_cookie(_cookie_name(request, "login"))
    return {"ok": True}


@app.get("/api/auth/me", **doc(oa.LOGIN, "Get your own user", S.Me, (409,)))
def get_me(request: Request):
    """Who is logged in, and whether an outside account is linked."""
    me, cfg = _me(request), users.settings()
    u = users.get(me["id"], oauth.issuer(cfg))
    return {**{k: u[k] for k in ("name", "role", "has_password", "linked", "linked_name")},
            "provider": cfg["provider_name"] if oauth.ready(cfg) else None}


@app.put("/api/auth/password", **doc(oa.LOGIN, "Change your own password", S.Ok, (400, 409, 429)))
def change_my_password(body: S.PasswordChange, request: Request):
    """Ends your logins on other devices."""
    users.change_own_password(_me(request), body.current_password, body.new_password, _address(request))
    return {"ok": True}


@app.post("/api/auth/link", **doc(oa.LOGIN, "Start linking your outside account", S.LinkStart, (409,),
                                 responses={502: oa.error(502, "The provider could not be reached")}))
def link_account(request: Request, response: Response):
    """Open the answer's `url` in the same browser. After signing in there, the provider's button on the login page
    logs you in."""
    me, cfg = _me(request), users.settings()
    if not oauth.ready(cfg):
        raise HTTPException(409, "No outside provider is switched on")
    if users.get(me["id"], oauth.issuer(cfg))["linked"]:
        raise HTTPException(409, "Remove the present link first")
    if (request.headers.get("origin") or _seen_address(request)).lower() != cfg["app_url"]:
        raise HTTPException(409, f"Open the web UI at {cfg['app_url']} to link your account: "
                                 "the provider sends you back there")
    try:
        url, browser = oauth.begin(cfg, me["id"])
    except oauth.SignInError as e:
        log.warning("linking an account: %s", e)
        raise HTTPException(502, "The provider could not be reached. Try again later.")
    _set_sign_in_cookie(response, request, browser)
    return {"url": url}


@app.delete("/api/auth/link", **doc(oa.LOGIN, "Remove your own link", S.Ok, (409,)))
def unlink_my_account(request: Request):
    """You then log in with your password again, so you need to have one."""
    me = _me(request)
    if not me["has_password"]:
        raise HTTPException(409, "Set a password first: without the link you could not log in any more")
    oauth.unlink(me["id"])
    return {"ok": True}


@app.get("/api/users", **doc(oa.LOGIN, "List users", list[S.User]))
def list_users():
    """Everyone who can log in to the web UI, by name."""
    return users.list_users(oauth.issuer(users.settings()))


@app.post("/api/users", **doc(oa.LOGIN, "Add a user", S.Created, (400, 409, 429)))
def create_user(body: S.UserCreate):
    """Users can be prepared while login is off."""
    return {"id": users.create(body.name, body.password, body.role)}


@app.put("/api/users/{uid}", **doc(oa.LOGIN, "Change a user", S.User, (400, 404, 409, 429)))
def update_user(uid: UserId, body: S.UserUpdate):
    """Only the fields you send change. While login is on, the last admin who can log in with a password can't be
    switched off or get another role."""
    users.update(uid, body.sent())
    return users.get(uid, oauth.issuer(users.settings()))


@app.delete("/api/users/{uid}", **doc(oa.LOGIN, "Delete a user", S.Ok, (404, 409)))
def delete_user(uid: UserId):
    """With their logins, link and Watch tab layout. This can't be undone."""
    users.delete(uid)
    return {"ok": True}


@app.delete("/api/users/{uid}/link", **doc(oa.LOGIN, "Remove a user's link", S.Ok, (404,)))
def unlink_user(uid: UserId):
    """A user without a password can't log in afterwards, until you set one."""
    users.get(uid)
    oauth.unlink(uid)
    return {"ok": True}


@app.get("/api/login-settings", **doc(oa.LOGIN, "Get the login settings", S.LoginSettings))
def get_login_settings():
    """Whether login is on, how long one lasts, and the outside provider. The client secret is never returned."""
    cfg = users.settings()
    current = oauth.issuer(cfg)
    links = db.one("SELECT COUNT(*) AS n FROM identities WHERE issuer=?", (current,))["n"]
    return {**cfg, "client_secret": "", "client_secret_set": bool(cfg["client_secret"]),
            "admin_ready": users.working_admins() > 0, "links": links, "issuer": current}


@app.put("/api/login-settings", **doc(oa.LOGIN, "Change the login settings", S.LoginSettings, (400,)))
def put_login_settings(body: S.LoginSettingsUpdate):
    """Only the fields you send change; the result is returned. The callback address to enter at the provider is
    `app_url` followed by `/auth/callback`."""
    data = body.sent()
    if data.pop("enabled", None) not in (None, False):
        raise HTTPException(400, "To switch login on, use POST /api/login-settings/enable")
    cfg = oauth.clean(data, users.settings())
    cfg.pop("enabled")  # only touched when asked: the server command may just have switched login off
    users.save_settings(cfg | ({"enabled": False} if body.enabled is False else {}))
    return get_login_settings()


@app.post("/api/login-settings/enable", **doc(oa.LOGIN, "Switch login on", S.Ok, (400, 409, 429)))
def switch_login_on(body: S.LoginIn, request: Request, response: Response):
    """Needs the name and password of an admin, as proof that somebody can log in. This browser is logged in as that
    admin; all others see the login page. Programs then need an API key or `ADMIN_PASSWORD`."""
    if users.settings()["enabled"]:
        raise HTTPException(409, "Login is already on")
    _set_login_cookie(response, request, users.switch_login_on(body.name, body.password, _address(request)))
    return {"ok": True}


@app.post("/api/login-settings/test", **doc(oa.LOGIN, "Test the outside provider", S.ProviderTest, (400,)))
def test_provider(body: S.LoginSettingsUpdate | None = None):
    """Tries the addresses you send, or else the saved ones, without saving them. It can't check the client ID and
    secret: only a real sign-in does that."""
    data = {k: v for k, v in (body.sent() if body else {}).items() if k not in ("enabled", "provider_enabled")}
    error = oauth.test(oauth.clean(data, {**users.settings(), "provider_enabled": False}))
    return {"ok": error is None, "error": error}


# ---------------------------------------------------------------- AI assistant

def _ai_ready() -> None:
    if not ai.configured():
        raise HTTPException(400, "AI assistant is off: choose a provider in Settings → AI assistant")


@app.post("/api/ai/test", **doc(oa.AI, "Test the AI connection", S.AiTestResult, (400,)))
def ai_test():
    """Sends a short request and waits for the answer. A failure answers 200 with `ok` false and the reason."""
    _ai_ready()
    try:
        return ai.test_connection()
    except ai.AIError as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/ai/suggest", **doc(oa.AI, "Ask for suggestions", S.Queued, (400,)))
def ai_suggest(body: S.AiSuggestIn | None = None):
    """Asks the model about every enabled channel, in the background. Nothing changes until you apply a
    suggestion; read them with `GET /api/ai/suggestions`."""
    data = body.sent() if body else {}
    _ai_ready()
    instruction = str(data.get("instruction") or "")[:1000]
    return {"queued": jobs.enqueue("ai_suggest", instruction)}


@app.get("/api/ai/suggestions", **doc(oa.AI, "List suggestions", S.AiSuggestions))
def ai_suggestions(status: Annotated[str, _choice("Which ones to list.", "pending", "applied", "dismissed",
                                                 "stale")] = "pending"):
    """Suggestions with one status, and the progress of a running request."""
    return {"items": ai.list_suggestions(status), "progress": ai.progress,
            "configured": ai.configured()}


@app.post("/api/ai/suggestions/apply", **doc(oa.AI, "Apply suggestions", S.AiApplied, (400,)))
def ai_apply(body: S.IdsIn):
    """Carries out pending suggestions; other ids are skipped. The playlist is rebuilt in the background."""
    data = body.sent()
    res = ai.apply([int(i) for i in data.get("ids", [])])
    if res["applied"]:
        jobs.enqueue("rebuild")
    return res


@app.post("/api/ai/suggestions/dismiss", **doc(oa.AI, "Dismiss suggestions", S.AiDismissed, (400,)))
def ai_dismiss(body: S.IdsIn):
    """Removes pending suggestions from the list without changing anything."""
    data = body.sent()
    return {"dismissed": ai.dismiss([int(i) for i in data.get("ids", [])])}


@app.get("/api/ai/chat", **doc(oa.AI, "Get the chat", S.AiChatHistory))
def ai_chat_history():
    """The conversation so far, and whether the last changes can be undone."""
    return {**ai_chat.history(), "configured": ai.configured()}


@app.post("/api/ai/chat", **doc(oa.AI, "Send a chat message", S.AiChatReply, (400,)))
def ai_chat_send(body: S.AiChatIn):
    """The AI changes channels right away, so this acts on your install; undo with
    `POST /api/ai/chat/undo`. Merges only become suggestions. Answers when the AI is finished, which can
    take minutes. If the AI fails, the answer is 200 with `error` set."""
    data = body.sent()
    _ai_ready()
    msg = str(data.get("message") or "").strip()
    if not msg:
        raise HTTPException(400, "empty message")
    res = ai_chat.send(msg[:4000])
    if res["changed"]:
        jobs.enqueue("rebuild")
    return res


@app.delete("/api/ai/chat", **doc(oa.AI, "Start a new chat", S.Ok))
def ai_chat_reset():
    """Deletes the conversation. Its changes stay, and can't be undone any more."""
    ai_chat.reset()
    return {"ok": True}


@app.post("/api/ai/chat/undo", **doc(oa.AI, "Undo the last chat changes", S.AiUndone))
def ai_chat_undo():
    """Puts back what the last reply changed. Repeat to go further back. The playlist is rebuilt in the background."""
    res = ai_chat.undo()
    if res["undone"]:
        jobs.enqueue("rebuild")
    return res


# ---------------------------------------------------------------- updates

@app.get("/api/update", **doc(oa.UPDATES, "Get version and update state", S.UpdateInfo))
def update_info(request: Request):
    """The running version, the last check and update progress. Asks GitHub when the last check is over an
    hour old, unless update checks are off or an editor asks."""
    check = updates.cached_check()
    if check is None and db.setting("update_check") and (_user(request) or {"role": "admin"})["role"] == "admin":
        check = updates.check()
    return {"local": updates.local(), "check": check, "progress": updates.progress()}


@app.post("/api/update/check", **doc(oa.UPDATES, "Check for updates now", S.UpdateInfo))
def update_check(request: Request):
    """Asks GitHub again, even if the last check is recent."""
    updates.check(force=True)
    return update_info(request)


@app.post("/api/update", **doc(oa.UPDATES, "Install the update", S.UpdateInfo, (409,)))
def update_start(request: Request):
    """Updates the app to the newest version and restarts it, in the background. Answers 409 when this install
    can't update itself or an update is already running. Follow it with `GET /api/update`."""
    try:
        updates.request()
    except ValueError as e:
        raise HTTPException(409, str(e))
    return update_info(request)


# ---------------------------------------------------------------- Plex

def _plex(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except plex.PlexError as e:
        raise HTTPException(400, str(e))


@app.get("/api/plex", **doc(oa.PLEX, "Get the Plex connection", S.PlexStatus))
def plex_status():
    """How the last sync went and what Plex gets. The tuner address contains a secret: whoever has it can watch."""
    return plex.status()


@app.post("/api/plex/sign-in", **doc(oa.PLEX, "Start signing in to Plex", S.PlexSignIn, (400,)))
def plex_sign_in():
    """Open `url` in a browser and approve, then poll `POST /api/plex/sign-in/check`."""
    return {"url": _plex(plex.sign_in)}


@app.post("/api/plex/sign-in/check", **doc(oa.PLEX, "Check whether the sign-in is done", S.PlexServers, (400,)))
def plex_sign_in_check():
    """`signed_in` turns true after you approve. `servers` then lists the Plex servers you own."""
    done = _plex(plex.check_sign_in)
    return {"signed_in": done, "servers": _plex(plex.servers) if done else []}


@app.post("/api/plex/connect", **doc(oa.PLEX, "Connect a Plex server", S.Queued, (400,)))
def plex_connect(body: S.PlexConnect):
    """Send `server_id` from the sign-in, or `url` and `token` by hand. The tuner, guide and channels are then set
    up in Plex in the background, and kept up to date from then on; follow it with `GET /api/plex`."""
    _plex(plex.connect, **{k: v or "" for k, v in body.sent().items()} | {"app_url": body.app_url})
    return {"queued": jobs.enqueue("rebuild")}


@app.post("/api/plex/sync", **doc(oa.PLEX, "Sync with Plex now", S.Queued, (400,)))
def plex_sync():
    """Not normally needed: it runs after every change and once an hour."""
    if not plex.status()["connected"]:
        raise HTTPException(400, "Connect a Plex server first")
    plex.remember(pushed_at=None)  # don't hold back guide changes
    return {"queued": jobs.enqueue("rebuild")}


@app.post("/api/plex/remove", **doc(oa.PLEX, "Remove this app from Plex", S.Ok, (400,)))
def plex_remove(body: S.PlexRemove | None = None):
    """Deletes the tuner this app made in Plex, with its recording schedules, and stops syncing. Other tuners and
    finished recordings stay."""
    _plex(plex.remove, bool(body and body.forget))
    return {"ok": True}


# The tuner itself. Plex uses these; they are not part of the API.
def _tuner(secret: str) -> str:
    if not plex.is_ours(secret):
        raise HTTPException(404, "Not Found")
    return plex.tuner_url()


@app.get("/plex/{secret}/discover.json", include_in_schema=False)
def tuner_discover(secret: str):
    return tuner.discover(_tuner(secret), plex.state()["device_id"])


@app.get("/plex/{secret}/device.xml", include_in_schema=False)
def tuner_device(secret: str):
    return Response(tuner.device_xml(_tuner(secret), plex.state()["device_id"]), media_type="application/xml")


@app.get("/plex/{secret}/lineup.json", include_in_schema=False)
def tuner_lineup(secret: str):
    return tuner.lineup(_tuner(secret))


@app.get("/plex/{secret}/lineup_status.json", include_in_schema=False)
def tuner_lineup_status(secret: str):
    _tuner(secret)
    return {"ScanInProgress": 0, "ScanPossible": 1, "Source": "Cable", "SourceList": ["Cable"]}


@app.api_route("/plex/{secret}/lineup.post", methods=["GET", "POST"], include_in_schema=False)
def tuner_scan(secret: str):
    _tuner(secret)
    return Response()


@app.get("/plex/{secret}/guide.xml", include_in_schema=False)
def tuner_guide(secret: str):
    _tuner(secret)
    if not tuner.guide_path().exists():
        raise HTTPException(503, "The guide is not ready yet")
    return FileResponse(tuner.guide_path(), media_type="application/xml")


@app.get("/plex/{secret}/auto/v{number}", include_in_schema=False)
async def tuner_watch(secret: str, number: int):
    await asyncio.to_thread(_tuner, secret)
    resp, problem = await tuner.watch(number)
    if resp:
        return resp
    status = 404 if problem.startswith("801") else 503
    return PlainTextResponse(problem, status_code=status, headers={"X-HDHomeRun-Error": problem})


# ---------------------------------------------------------------- outputs for the player

PLAYLIST_DOC = doc(oa.OUTPUTS, "Get the playlist", response_class=Response, responses=file_answer(
    "audio/x-mpegurl", "The M3U playlist",
    '#EXTM3U url-tvg="http://192.168.1.50:8080/epg.xml.gz"\n'
    '#EXTINF:-1 tvg-id="cnn.us" tvg-name="CNN" tvg-chno="1" tvg-type="live" group-title="News",CNN\n'
    'http://192.168.1.50:8080/play/10.ts\n'))


@app.get("/playlist.m3u", **PLAYLIST_DOC)
@app.get("/playlist.m3u8", operation_id="get_playlist_m3u8", **PLAYLIST_DOC)
def get_playlist(request: Request):
    """Every switched-on channel that has a stream, with the guide link in the first line.
    Add this link to your IPTV player."""
    text, _ = output.build_playlist(str(request.base_url), db.setting("output_token") or "")
    return Response(text, media_type="audio/x-mpegurl",
                    headers={"Content-Disposition": 'inline; filename="playlist.m3u"'})


def _epg_file(name: str):
    path = config.OUTPUT_DIR / name
    if not path.exists():
        epg.build(output.output_channels())
    return path


@app.get("/epg.xml", **doc(oa.OUTPUTS, "Get the guide", response_class=Response, responses=file_answer(
    "application/xml", "The XMLTV guide", '<tv><channel id="cnn.us">...</channel></tv>')))
def get_guide():
    """The merged XMLTV guide, with only the channels in your playlist."""
    return FileResponse(_epg_file("epg.xml"), media_type="application/xml")


@app.get("/epg.xml.gz", **doc(oa.OUTPUTS, "Get the guide, compressed", response_class=Response,
                              responses=file_answer("application/gzip", "The XMLTV guide, gzipped")))
def get_guide_gz():
    """The same guide as `/epg.xml`, much smaller. The playlist points players here."""
    path = _epg_file("epg.xml")
    return FileResponse(str(path) + ".gz", media_type="application/gzip")


def _pick_streams(cid: int) -> list[dict]:
    sts = output.channel_streams(cid)
    if not sts:
        raise HTTPException(404, "channel has no streams")
    return sts


def _cid(name: str) -> int:
    try:
        return int(name.split(".", 1)[0])
    except ValueError:
        raise HTTPException(404, "unknown channel")


TO_PROVIDER = {302: {"description": "Go to the provider's stream", "headers": {
    "Location": {"description": "The provider's link", "schema": {"type": "string"}}}}}


@app.get("/play/{name}", **doc(oa.OUTPUTS, "Play a channel", errors=(404,), status_code=302,
                               response_class=RedirectResponse, responses=TO_PROVIDER))
def play(name: PlayName):
    """Sends the player to the channel's best stream at this moment. Meant for players: a browser page
    such as `/docs` can't follow the redirect to another server."""
    best = _pick_streams(_cid(name))[0]
    return RedirectResponse(best["url"], status_code=302)


@app.get("/proxy/{name}", **doc(oa.OUTPUTS, "Play a channel through this server", errors=(404, 502),
                                response_class=Response,
                                responses=file_answer("video/mp2t", "The live video, which never ends")
                                | {302: TO_PROVIDER[302] | {"description": "An HLS stream: go to the provider"}}))
async def proxy(name: PlayName):
    """Relays the stream and switches to the next one if it drops. HLS streams are redirected instead.
    Open it in a player: the answer has no end, so trying it from `/docs` never finishes."""
    sts = await asyncio.to_thread(_pick_streams, _cid(name))
    client = httpx.AsyncClient(follow_redirects=True, verify=False,
                               timeout=httpx.Timeout(15, read=20, connect=8))

    async def open_next(start: int):
        for i in range(start, len(sts)):
            s = sts[i]
            headers = output.stream_headers(s)
            headers.setdefault("User-Agent", DEFAULT_UA)
            try:
                req = client.build_request("GET", s["url"], headers=headers)
                resp = await client.send(req, stream=True)
                if resp.status_code != 200:
                    await resp.aclose()
                    continue
                return i, resp
            except httpx.HTTPError:
                continue
        return None, None

    idx, resp = await open_next(0)
    if resp is None:
        await client.aclose()
        raise HTTPException(502, "no working stream")
    ctype = resp.headers.get("content-type", "")
    if "mpegurl" in ctype.lower() or resp.url.path.lower().endswith(".m3u8"):
        # HLS playlists reference relative segments; hand the player the real URL instead
        url = str(resp.url)
        await resp.aclose()
        await client.aclose()
        return RedirectResponse(url, status_code=302)

    async def body():
        nonlocal idx, resp
        failovers = 0
        try:
            while resp is not None:
                try:
                    async for chunk in resp.aiter_raw(64 * 1024):
                        yield chunk
                    break  # upstream ended cleanly
                except httpx.HTTPError:
                    await resp.aclose()
                    failovers += 1
                    if failovers > 3:
                        break
                    idx, resp = await open_next((idx or 0) + 1)
        finally:
            if resp is not None:
                await resp.aclose()
            await client.aclose()

    return StreamingResponse(body(), media_type=ctype or "video/mp2t")
