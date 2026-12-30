"""Login switched on: who gets in, what each role may do, and the operations for users and login."""
import base64
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import api_keys, config, db, main, updates, users
from app.main import app

BASIC = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
PW = "password-1"


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "login.db")
    monkeypatch.setattr(users, "guesses", users.Guesses())
    monkeypatch.setattr(users, "_N", 2 ** 4)
    monkeypatch.setattr(updates, "check", lambda force=False: {"available": False, "error": "not in tests"})
    api_keys._noted.clear()
    with TestClient(app, follow_redirects=False) as c:
        for role in users.ROLES:
            users.create(role, PW, role)
        yield c
    db.close_thread_connection()


@pytest.fixture
def anyone(fresh):
    """Login is on; this browser has none."""
    users.save_settings({"enabled": True})
    return fresh


def browser(name: str | None = None, **kw) -> TestClient:
    """Another browser, logged in as `name`, that sends what the page sends. Shares the app that is running."""
    c = TestClient(app, follow_redirects=False, **kw)
    if name:
        r = c.post("/api/auth/login", json={"name": name, "password": PW})
        assert r.status_code == 200, r.text
        c.headers["X-UI-Token"] = page_token(c)
    return c


def page_token(c) -> str:
    return re.search(r'name="ui-token" content="([^"]{40,})"', c.get("/").text)[1]


def status(c, path="/api/status", method="GET", headers=None, **kw) -> int:
    return c.request(method, path, headers=headers, **kw).status_code


def key(access="full") -> dict:
    return {"X-API-Key": api_keys.create("k", access, None)["key"]}


def channel(name: str, enabled: int = 1, group: str = "G") -> int:
    src = db.run("INSERT INTO sources(name, type, url) VALUES('s', 'm3u', 'http://u:5ecret@x')").lastrowid
    cid = db.run("INSERT INTO channels(name, group_title, enabled) VALUES(?,?,?)", (name, group, enabled)).lastrowid
    db.run("INSERT INTO streams(source_id, ext_id, name, url, channel_id) VALUES(?, '1', 'n', 'http://x/5ecret', ?)",
           (src, cid))
    return cid


# ---------------------------------------------------------------- the order of checks (design decision 5)

def test_player_links_and_health_stay_open(anyone):
    assert all(status(anyone, p) == 200 for p in ("/healthz", "/playlist.m3u", "/epg.xml"))
    assert status(anyone, "/plex/nope/discover.json") == 404
    db.set_settings({"output_token": "tok"})
    assert status(anyone, "/playlist.m3u") == 401 == status(browser("admin"), "/playlist.m3u")
    assert status(anyone, "/playlist.m3u?token=tok") == 200


def test_without_a_login(anyone):
    for p in ("/", "/docs", "/redoc"):
        r = anyone.get(p)
        assert (r.status_code, r.headers["location"], r.headers["cache-control"]) == (303, "/login", "no-cache"), p
    for p in ("/static/style.css", "/static/login.js", "/login"):
        assert status(anyone, p) == 200, p
    for p in ("/static/app.js", "/static/index.html", "/static/style.css/../app.js", "/static/style.css%3F/../app.js",
              "/static/docs/swagger.js", "/anything", "/favicon.ico"):
        r = anyone.get(p)
        assert r.status_code == 401 and "www-authenticate" not in r.headers, p
    assert status(anyone, headers={"Host": "x/healthz?"}) in (400, 401)


@pytest.mark.parametrize("pw", [False, True])
@pytest.mark.parametrize("required", [False, True])
def test_programs(anyone, monkeypatch, pw, required):
    if pw:
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    db.set_settings({"api_key_required": required})
    for p in ("/api/status", "/openapi.json"):
        for h in ({}, {"Authorization": "Basic " + base64.b64encode(f"admin:{PW}".encode()).decode()}):
            r = anyone.get(p, headers=h)
            assert r.status_code == 401
            if p == "/api/status" and (required or not pw):
                assert "API key is needed" in r.json()["detail"]
        assert status(anyone, p, headers=key("read")) == 200
        assert status(anyone, p, headers={"X-API-Key": "nope"}) == 401
    assert status(anyone, headers=BASIC) == (200 if pw and not required else 401)
    assert status(anyone, "/api/users", headers=BASIC) == (200 if pw and not required else 401)
    for h in (BASIC, key()):  # neither opens the page
        assert anyone.get("/", headers=h).headers["location"] == "/login"
        assert status(anyone, "/static/app.js", headers=h) == 401
        assert status(anyone, "/docs", headers=h) == 303
    # a login without the page token is a program's request, also from another website
    c = browser("admin")
    del c.headers["X-UI-Token"]
    assert status(c, "/api/users", "POST", json={"name": "x", "password": PW, "role": "admin"}) == 401
    assert status(c, "/openapi.json") == status(c, "/docs") == 200
    assert len(users.list_users()) == 3
    # and the page token without a login is nothing
    token = {"X-UI-Token": api_keys.ui_token()}
    r = anyone.get("/api/status", headers={**token, **BASIC, **key()})
    assert r.status_code == 401 and "www-authenticate" not in r.headers


def test_api_switched_off(anyone):
    c = browser("admin")
    assert status(c, "/api/settings", "PUT", json={"api_enabled": False}) == 200
    assert status(c) == 200 and 'id="api-docs" hidden' in c.get("/").text
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert status(c, p) == status(anyone, p) == status(anyone, p, headers=key()) == 403, p
    assert status(anyone, headers=key()) == 403
    c = browser("viewer")  # logging in and out still works
    assert status(c, "/api/auth/logout", "POST") == 200


def test_while_login_is_off(fresh, monkeypatch):
    assert fresh.get("/login").headers["location"] == "/"
    assert fresh.get("/auth/callback").headers["location"].startswith("/login")
    assert status(fresh) == status(fresh, "/") == status(fresh, "/docs") == 200
    assert 'name="user-role" content=""' in fresh.get("/").text and not fresh.cookies
    for m, p, b in (("POST", "login", {"name": "admin", "password": PW}), ("POST", "logout", None), ("GET", "me", None),
                    ("PUT", "password", {"new_password": PW}), ("POST", "link", None), ("DELETE", "link", None)):
        r = fresh.request(m, f"/api/auth/{p}", json=b)
        assert r.status_code == 409 and "off" in r.json()["detail"], p
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    r = fresh.get("/")
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    assert status(fresh, "/", headers=BASIC) == 200


# ---------------------------------------------------------------- roles

V, E, A, OPEN = "viewer", "editor", "admin", "open"
# the least role of every operation; a new one has to be added here, after deciding who may use it
MINIMUM = {
    V: """GET /api/status | GET /api/channels | GET /api/channels/{cid}/listings | GET /api/channel-groups
          POST /api/player/sessions | GET /api/player/sessions/{pid} | DELETE /api/player/sessions/{pid}
          GET /api/player/sessions/{pid}/{name} | GET /api/player/view | PUT /api/player/view
          POST /api/auth/logout | GET /api/auth/me | PUT /api/auth/password | POST /api/auth/link
          DELETE /api/auth/link | GET /""",
    E: """POST /api/jobs/{name} | GET /api/sources | POST /api/sources | POST /api/sources/upload
          PUT /api/sources/{sid} | DELETE /api/sources/{sid} | POST /api/sources/{sid}/refresh
          GET /api/groups | POST /api/groups/bulk | GET /api/category-rules | POST /api/category-rules
          PUT /api/category-rules/{rid} | DELETE /api/category-rules/{rid} | POST /api/category-rules/reorder
          GET /api/category-suggestions | POST /api/category-suggestions/accept | GET /api/group-order
          PUT /api/group-order | GET /api/filters | POST /api/filters | DELETE /api/filters/{fid}
          GET /api/channels/{cid} | PUT /api/channels/{cid} | PUT /api/channels/{cid}/epg | POST /api/channels/bulk
          POST /api/channels/test | POST /api/channels/{cid}/merge | POST /api/channels/{cid}/test
          POST /api/channels/cleanup | POST /api/streams/{sid}/detach | POST /api/streams/{sid}/move
          POST /api/streams/{sid}/unpin | POST /api/streams/{sid}/prefer | POST /api/streams/{sid}/test
          GET /api/epg-sources | POST /api/epg-sources | PUT /api/epg-sources/order | PUT /api/epg-sources/{eid}
          DELETE /api/epg-sources/{eid} | POST /api/epg-sources/{eid}/refresh | GET /api/epg-sources/{eid}/listings
          GET /api/public-epg | GET /api/public-epg/{catalog} | POST /api/public-epg/{catalog} | GET /api/epg-channels
          GET /api/settings | PUT /api/settings | GET /api/player/sessions | POST /api/ai/test | POST /api/ai/suggest
          GET /api/ai/suggestions | POST /api/ai/suggestions/apply | POST /api/ai/suggestions/dismiss
          GET /api/ai/chat | POST /api/ai/chat | DELETE /api/ai/chat | POST /api/ai/chat/undo | GET /api/update
          GET /api/plex | POST /api/plex/sign-in | POST /api/plex/sign-in/check | POST /api/plex/connect
          POST /api/plex/sync | POST /api/plex/remove | GET /docs | GET /redoc""",
    A: """GET /api/keys | POST /api/keys | PUT /api/keys/{kid} | DELETE /api/keys/{kid} | POST /api/update/check
          POST /api/update | GET /api/users | POST /api/users | PUT /api/users/{uid} | DELETE /api/users/{uid}
          DELETE /api/users/{uid}/link | GET /api/login-settings | PUT /api/login-settings
          POST /api/login-settings/enable | POST /api/login-settings/test""",
    OPEN: """GET /healthz | GET /login | GET /auth/start | GET /auth/callback | POST /api/auth/login
             GET /playlist.m3u | GET /playlist.m3u8 | GET /epg.xml | GET /epg.xml.gz | GET /play/{name}
             GET /proxy/{name}""",
}
MINIMUM = {op.strip(): role for role, ops in MINIMUM.items() for op in re.split(r"\||\n", ops)}
RANK = [V, E, A]


def test_every_operation_has_a_role(anyone, monkeypatch):
    served = {f"{m} {r.path}" for r in app.routes if isinstance(r, APIRoute) and not r.path.startswith("/plex/")
              for m in r.methods}
    assert served == set(MINIMUM), "decide who may use a new operation, and add it to the list above"

    async def reached(request):
        return main.JSONResponse({}, status_code=299)
    who = {role: browser(role) for role in RANK}
    token = {"X-UI-Token": api_keys.ui_token()}
    # everything behind the check only answers that it was reached
    monkeypatch.setattr(main, "_check_login", (lambda real: lambda req, _: real(req, reached))(main._check_login))
    for op, least in MINIMUM.items():
        if least == OPEN:
            continue
        method, path = op.split(" ")
        path = re.sub(r"\{\w+\}", "1", path)
        for role, c in who.items():
            want = 299 if RANK.index(role) >= RANK.index(least) else 403
            assert status(c, path, method) == want, (op, role)
        assert status(anyone, path, method, headers=token) == (401 if path.startswith("/api") else 303), op


def test_operations_added_later_are_closed_to_viewers(anyone):
    for m, p in (("GET", "/api/new"), ("POST", "/api/status"), ("GET", "/api/channels/1"), ("GET", "/api/channels/1/x"),
                 ("GET", "/api/status/x"), ("DELETE", "/api/player/view")):
        assert status(browser("viewer"), p, m) == 403, p
    assert status(browser("editor"), "/api/users/", "POST") == 403


def test_viewers_only_get_what_they_need(anyone):
    on, off = channel("On"), channel("Off", 0, "Hidden")
    db.set_settings({"output_token": "tok-5ecret"})
    main.jobs.state["log"].append("log-5ecret")
    c = browser("viewer")
    st = c.get("/api/status").json()
    assert st["urls"] == {"playlist": "", "epg": ""} and st["job"]["log"] == [] and st["counts"]["channels"] == 2
    for q in ("", "?enabled=0", "?enabled=", "?search=Off"):
        r = c.get("/api/channels" + q)
        assert "Off" not in r.text and "5ecret" not in r.text
    assert c.get("/api/channels").json()["total"] == 1
    assert [g["name"] for g in c.get("/api/channel-groups").json()] == ["G"]
    assert status(c, f"/api/channels/{on}/listings") == 200 and status(c, f"/api/channels/{off}/listings") == 404
    r = c.post("/api/player/sessions", json={"channel_id": off})
    assert r.status_code == 404 and not main.player.list_sessions()
    assert c.post("/api/player/sessions", json={"channel_id": on}).status_code == 200
    main.player.stop_all()
    page = c.get("/")
    assert 'id="api-docs" hidden' in page.text and 'name="user-role" content="viewer"' in page.text
    assert all(status(c, p) == 403 for p in ("/docs", "/redoc", "/openapi.json", "/static/docs/swagger.js",
                                             "/static/vendor/redoc/redoc.standalone.js"))
    assert status(c, "/static/vendor/hls/hls.light.min.js") == 200
    # an editor still sees everything
    e = browser("editor")
    assert "5ecret" in e.get("/api/status").text and e.get("/api/channels").json()["total"] == 2
    assert status(e, f"/api/channels/{off}/listings") == 200 and status(e, "/docs") == 200
    main.jobs.state["log"].remove("log-5ecret")


def test_editors(anyone):
    c = browser("editor")
    assert c.put("/api/settings", json={"test_interval_hours": 6}).json()["test_interval_hours"] == 6
    r = c.put("/api/settings", json={"api_enabled": False, "test_workers": 2})
    assert r.status_code == 403 and db.setting("api_enabled") is True and db.setting("test_workers") == 4
    assert status(c, "/api/settings", "PUT", json={"api_key_required": True}) == 403
    assert status(c, "/api/users", "POST", json={"name": "x", "password": PW, "role": "admin"}) == 403
    assert status(c, "/api/login-settings") == 403 and len(users.list_users()) == 3
    assert c.get("/api/update").json()["check"] is None  # only an admin asks GitHub
    assert status(browser("admin"), "/api/settings", "PUT", json={"api_key_required": True}) == 200


def test_keys_cannot_manage_users(fresh):
    k = key()
    for on in (False, True):
        users.save_settings({"enabled": on})
        for m, p, b in (("GET", "/api/users", None), ("POST", "/api/users", {"name": "x", "password": PW, "role": "admin"}),
                        ("PUT", "/api/login-settings", {"enabled": False}), ("DELETE", "/api/users/1", None),
                        ("POST", "/api/login-settings/enable", {"name": "admin", "password": PW}),
                        ("GET", "/api/auth/me", None)):
            assert status(fresh, p, m, k, json=b) == 403, p
        assert users.settings()["enabled"] is on and len(users.list_users()) == 3


# ---------------------------------------------------------------- logging in and out

def test_login_and_logout(anyone):
    c = browser()
    r = c.post("/api/auth/login", json={"name": " Admin ", "password": PW})
    cookie = r.headers["set-cookie"]
    assert re.match(r"iptv_login_[0-9a-f]{8}=", cookie) and "Secure" not in cookie
    assert all(x in cookie for x in ("HttpOnly", "SameSite=lax", "Path=/", "Max-Age=34560000"))
    page = c.get("/")
    assert 'name="user-name" content="admin"' in page.text and "Max-Age" in page.headers["set-cookie"]
    assert page.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert c.get("/login").headers["location"] == "/"
    c.headers["X-UI-Token"] = page_token(c)
    copied = dict(c.cookies)
    assert c.get("/api/auth/me").json() == {"name": "admin", "role": "admin", "has_password": True, "provider": None,
                                            "linked": False, "linked_name": None}
    assert status(c, "/api/auth/logout", "POST") == 200 and not c.cookies
    again = browser(cookies=copied, headers=dict(c.headers))
    assert status(again) == 401 and again.get("/").headers["location"] == "/login"


def test_wrong_details_look_alike(anyone):
    users.update(2, {"enabled": False})
    answers = [anyone.post("/api/auth/login", json={"name": n, "password": p}) for n, p in
               (("admin", "wrong"), ("nobody", PW), (users.get(2)["name"], PW), ("", ""))]
    assert {r.status_code for r in answers} == {401} and len({r.text for r in answers}) == 1
    assert not anyone.cookies


def test_guessing(anyone):
    for _ in range(5):
        assert status(anyone, "/api/auth/login", "POST", json={"name": "admin", "password": "wrong"}) == 401
    r = anyone.post("/api/auth/login", json={"name": "admin", "password": PW})
    assert r.status_code == 429 and r.headers["retry-after"] == "60" and "60 seconds" in r.json()["detail"]
    assert status(browser(client=("10.0.0.9", 1)), "/api/auth/login", "POST", json={"name": "admin", "password": PW}) == 200


def test_login_page_shows_nothing_of_the_install(anyone):
    channel("Priv4te")
    r = anyone.get("/login")
    assert api_keys.ui_token() not in r.text and "Priv4te" not in r.text and "admin" not in r.text
    assert 'id="provider" hidden' in r.text
    links = re.findall(r'(?:src|href)="([^"]+)"', r.text)
    assert links == ["data:,", "/static/style.css", "/auth/start", "/static/login.js"]
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "http" not in csp


def test_forms_of_other_websites_cannot_log_in(anyone):
    body = b'{"name": "admin", "password": "password-1"}'
    for kw in ({"headers": {"Content-Type": "text/plain"}}, {}):
        r = anyone.post("/api/auth/login", content=body, **kw)
        assert r.status_code == 400 and not anyone.cookies


def test_https_cookie(anyone):
    c = browser(base_url="https://testserver")
    r = c.post("/api/auth/login", json={"name": "admin", "password": PW})
    assert "Secure" in r.headers["set-cookie"] and status(c, "/") == 200
    r = anyone.post("/api/auth/login", json={"name": "admin", "password": PW}, headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in r.headers["set-cookie"]


def test_end_of_a_login(anyone):
    c, uid = browser("editor"), next(u["id"] for u in users.list_users() if u["name"] == "editor")
    a = browser("admin")
    assert status(a, f"/api/users/{uid}", "PUT", json={"role": "viewer"}) == 200
    assert status(c) == 200 and status(c, "/api/sources") == 403
    assert a.put(f"/api/users/{uid}", json={"enabled": False}).json()["enabled"] == 0
    r = c.get("/api/status")
    assert r.status_code == 401 and "www-authenticate" not in r.headers


def test_last_use_is_written_after_an_hour(anyone, monkeypatch):
    c, writes = browser("viewer"), []
    monkeypatch.setattr(users, "note_seen", lambda u: writes.append(u["name"]))
    status(c)
    db.run("UPDATE sessions SET last_seen_at='2099-01-01T00:00:00+00:00'")
    real = users.now
    monkeypatch.setattr(users, "now", lambda: real().replace(year=2099, month=1, day=1, hour=2))
    status(c)
    assert writes == ["viewer"]


# ---------------------------------------------------------------- operations

def test_manage_users(anyone):
    c = browser("admin")
    r = c.post("/api/users", json={"name": "Zoe", "password": PW, "role": "editor"})
    uid = r.json()["id"]
    assert r.status_code == 200 and status(browser("zoe"), "/api/sources") == 200
    assert c.post("/api/users", json={"name": "ZOE", "password": PW, "role": "editor"}).status_code == 409
    for body in ({"name": "a b", "password": PW, "role": "viewer"}, {"name": "x", "password": "short", "role": "viewer"},
                 {"name": "x", "password": PW, "role": "owner"}, {"name": "x", "role": "viewer"}):
        assert c.post("/api/users", json=body).status_code == 400, body
    rows = c.get("/api/users").json()
    assert [u["name"] for u in rows] == ["admin", "editor", "viewer", "Zoe"] and rows[-1]["last_login_at"]
    assert "scrypt" not in str(rows)
    assert c.put(f"/api/users/{uid}", json={"name": "zed", "password": ""}).json()["name"] == "zed"
    assert status(browser("zed")) == 200
    me = rows[0]["id"]
    for r in (c.put(f"/api/users/{me}", json={"role": "editor"}), c.put(f"/api/users/{me}", json={"enabled": False}),
              c.delete(f"/api/users/{me}")):
        assert r.status_code == 409 and "last admin" in r.json()["detail"]
    assert status(c, f"/api/users/{uid}", "DELETE") == 200
    assert status(c, f"/api/users/{uid}", "DELETE") == status(c, f"/api/users/{uid}/link", "DELETE") == 404


def test_own_password(anyone):
    laptop, phone = browser("viewer"), browser("viewer")
    r = laptop.put("/api/auth/password", json={"current_password": "wrong", "new_password": "password-2"})
    assert r.status_code == 400 and "current password is wrong" in r.json()["detail"] and status(phone) == 200
    r = laptop.put("/api/auth/password", json={"current_password": PW, "new_password": "seven77"})
    assert r.status_code == 400 and "8" in r.json()["detail"]
    assert status(laptop, "/api/auth/password", "PUT", json={"current_password": PW, "new_password": "password-2"}) == 200
    assert status(laptop) == 200 and phone.get("/").headers["location"] == "/login"


def test_switch_on_and_off(fresh):
    other = browser()
    s = fresh.get("/api/login-settings").json()
    assert s["enabled"] is False and s["session_days"] == 30 and s["admin_ready"] is True
    fresh.headers["X-UI-Token"] = page_token(fresh)
    assert fresh.put("/api/login-settings", json={"enabled": True}).status_code == 400
    for name, pw in (("admin", "wrong"), ("editor", PW)):
        r = fresh.post("/api/login-settings/enable", json={"name": name, "password": pw})
        assert r.status_code == 400 and status(other, "/") == 200
    assert status(fresh, "/api/login-settings/enable", "POST", json={"name": "admin", "password": PW}) == 200
    assert status(fresh, "/") == status(fresh, "/api/users") == 200  # goes on without interruption
    assert other.get("/").headers["location"] == "/login"
    assert status(fresh, "/api/login-settings/enable", "POST", json={"name": "admin", "password": PW}) == 409
    for days in (0, 366, "x"):
        assert fresh.put("/api/login-settings", json={"session_days": days}).status_code == 400
    r = fresh.put("/api/login-settings", json={"session_days": 7}).json()
    assert r["session_days"] == 7 and r["enabled"] is True
    assert "_login" not in fresh.get("/api/settings").text
    assert fresh.put("/api/login-settings", json={"enabled": False}).json()["enabled"] is False
    assert status(other, "/") == 200


def test_no_admin_yet(fresh):
    db.run("DELETE FROM users WHERE role='admin'")
    assert fresh.get("/api/login-settings").json()["admin_ready"] is False
    assert fresh.post("/api/login-settings/enable", json={"name": "editor", "password": PW}).status_code == 400


# ---------------------------------------------------------------- Watch layout

def test_each_user_has_their_own_layout(anyone):
    one, two = channel("One"), channel("Two")
    main.player.save_view(2, [one, None], 0, 0.5)  # from before login was switched on

    def ids(c):
        return [x and x["id"] for x in c.get("/api/player/view").json()["channels"]]
    a, v = browser("admin"), browser("viewer")
    assert ids(a) == ids(v) == [one, None]  # the first visit starts with it
    r = a.put("/api/player/view", json={"layout": 1, "channels": [two], "sound": 0, "volume": 1})
    assert r.json()["channels"][0]["name"] == "Two"
    assert ids(a) == [two] and ids(v) == [one, None]
    db.run("UPDATE channels SET enabled=0 WHERE id=?", (one,))
    assert ids(v) == [None, None]
    uid = next(u["id"] for u in users.list_users() if u["name"] == "admin")
    users.create("boss", PW, "admin")
    assert db.setting(f"_player_view:{uid}")
    users.delete(uid)
    assert db.setting(f"_player_view:{uid}") is None
    users.save_settings({"enabled": False})
    assert ids(anyone) == [one, None]
