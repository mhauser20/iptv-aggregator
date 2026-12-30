"""The API description: complete, valid, matching real answers, safe to show, and readable errors."""
import base64
import hashlib
import json
import re
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from openapi_spec_validator import validate
from pydantic import TypeAdapter
from starlette.routing import Match

from app import config, db, jobs, plex, public_epg, schemas as S
from app.main import app
from tests.fake_oauth import FakeProvider
from tests.fake_plex import FakePlex
from tests.test_ai_chat import clean, llm  # noqa: F401 (fixtures)
from tests.test_public_epg import site  # noqa: F401
from tests.test_updates import fake_github, install  # noqa: F401

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
SPEC = app.openapi()
OPS = [(m, p, op) for p, ops in SPEC["paths"].items() for m, op in ops.items()]
ROUTES = [r for r in app.routes if isinstance(r, APIRoute) and r.include_in_schema]


# ---------------------------------------------------------------- description

def problems(target: FastAPI) -> list[str]:
    """What is missing from the description of each operation."""
    out = []
    spec = target.openapi()
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            where = f"{method.upper()} {path}"
            if len(op.get("tags", [])) != 1:
                out.append(f"{where}: needs one group")
            # FastAPI makes up a summary from the function name; a description only comes from us
            if not op.get("summary") or not op.get("description"):
                out.append(f"{where}: needs a summary and description")
            out += [f"{where}: describe parameter {p['name']}" for p in op.get("parameters", [])
                    if not p.get("description")]
            for media in op.get("requestBody", {}).get("content", {}).values():
                if media["schema"].get("additionalProperties") is True:
                    out.append(f"{where}: needs a typed body")
            good = [a for s, a in op["responses"].items() if s in ("200", "302")]
            if not good:
                out.append(f"{where}: needs a 200 or 302 answer")
            for a in good:
                if any(not media.get("schema") for media in a.get("content", {}).values()):
                    out.append(f"{where}: needs a typed answer")
    for name, model in spec["components"]["schemas"].items():
        out += [f"{name}.{field}: needs a description" for field, d in model.get("properties", {}).items()
                if "description" not in d and "$ref" not in d and "$ref" not in d.get("items", {})]
    return out


def test_everything_is_described():
    assert problems(app) == []
    listed = {(m.upper(), p) for m, p, _ in OPS}
    served = {(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods
              if not r.path.startswith("/plex/")}  # the emulated tuner: a device Plex talks to, not our API
    assert served - listed == {("GET", p) for p in ("/", "/docs", "/redoc", "/login", "/auth/start", "/auth/callback")}
    ids = [op["operationId"] for *_, op in OPS]
    assert len(ids) == len(set(ids)) and all(re.fullmatch(r"[a-z0-9_]+", i) for i in ids)
    assert {op["tags"][0] for *_, op in OPS} == {t["name"] for t in SPEC["tags"]}


def test_undocumented_route_is_noticed():
    bare = FastAPI()

    @bare.post("/api/new")
    def new(data: dict):
        return {}
    found = " ".join(problems(bare))
    assert all(w in found for w in ("one group", "description", "typed body", "typed answer"))


def test_spec_is_valid_openapi():
    assert SPEC["openapi"].startswith("3.1")
    validate(SPEC)


def test_request_models_have_working_examples():
    bodies = {r.body_field.field_info.annotation for r in ROUTES if r.body_field}
    models = [m for b in bodies for m in ([b] if isinstance(b, type) else b.__args__)
              if isinstance(m, type) and issubclass(m, S.In)]
    assert len(models) >= 18
    for m in models:
        for ex in m.model_config["json_schema_extra"]["examples"]:
            assert m.model_validate(ex).sent() == ex


def test_login_is_described():
    sec = {(m, p): op["security"] for m, p, op in OPS}
    assert sec["get", "/healthz"] == []
    assert sec["get", "/api/sources"] == [{}, {"basic": []}, {"key": []}]
    assert sec["get", "/api/keys"] == sec["get", "/api/users"] == [{}, {"basic": []}]
    assert sec["post", "/api/auth/login"] == [] and sec["get", "/api/auth/me"] == [{}]
    assert "programs always need an API key or, unless a key is required, `ADMIN_PASSWORD`" in \
        SPEC["info"]["description"].replace("\n", " ")
    assert sec["get", "/play/{name}"] == sec["get", "/epg.xml.gz"] == [{}, {"token": []}]
    play = SPEC["paths"]["/play/{name}"]["get"]["responses"]
    assert set(play) == {"302", "401", "404"}


def test_settings_model_covers_every_option():
    assert set(S.SettingsUpdate.model_fields) == set(db.DEFAULT_SETTINGS)


# ---------------------------------------------------------------- real answers match

class Checked(TestClient):
    """Checks each answer against the documented status and shape (strict types, no extra fields)."""
    seen: set[str] = set()

    def request(self, method, url, **kw):
        r = super().request(method, url, **kw)
        scope = {"type": "http", "method": str(method).upper(), "path": r.request.url.path if not r.history
                 else r.history[0].request.url.path, "headers": [], "root_path": ""}
        route = next(x for x in ROUTES if x.matches(scope)[0] == Match.FULL)
        op = SPEC["paths"][route.path][scope["method"].lower()]
        assert str(r.status_code) in op["responses"], f"{method} {url}: {r.status_code} is not documented"
        media = op["responses"][str(r.status_code)].get("content", {})
        if media:
            assert r.headers["content-type"].split(";")[0] in media, f"{method} {url}"
        if r.status_code >= 400 and "application/json" in media:
            TypeAdapter(S.Error).validate_python(r.json(), strict=True, extra="forbid")
        elif r.status_code == 200 and "application/json" in media:
            TypeAdapter(route.responses[200]["model"]).validate_python(r.json(), strict=True, extra="forbid")
        if r.status_code < 400:
            self.seen.add(route.operation_id or route.name)
        return r


def test_real_answers_match(server, llm, clean, site, install, fake_github, monkeypatch):  # noqa: F811
    """Uses every operation once or more, with the bodies the web UI (app.js) sends."""
    fake_github.origin = install["origin"]
    monkeypatch.setattr(public_epg, "OPEN_EPG_PAGE", f"{site}/guides.php")
    public_epg.clear_cache()
    db.close_thread_connection()
    monkeypatch.setattr(config, "DB_PATH", install["data"] / "docs.db")  # its own database
    Checked.seen = set()
    with Checked(app, follow_redirects=False) as c:
        ok = lambda r: (r.status_code == 200 or pytest.fail(f"{r.request.url}: {r.text}")) and r.json()  # noqa: E731
        ok(c.get("/healthz"))
        ok(c.put("/api/settings", json={"test_timeout_seconds": 10, "update_check": True}))

        # sources, as the source form sends them
        form = {"name": "A", "type": "m3u", "url": f"{server}/a.m3u", "username": "", "password": "",
                "xtream_output": "ts", "user_agent": "", "max_connections": 2, "priority": 1, "refresh_hours": 12,
                "new_groups_enabled": 1, "enabled": 1}
        a = ok(c.post("/api/sources", json=form))["id"]
        b = ok(c.post("/api/sources", json={**form, "name": "B", "type": "xtream", "url": server, "username": "u",
                                            "password": "p"}))["id"]
        ok(c.put(f"/api/sources/{b}", json={**form, "name": "B2", "type": "xtream", "url": server, "username": "u",
                                            "password": "********"}))
        up = ok(c.post("/api/sources/upload", data={"name": "File"}, files={"file": ("x.m3u", b"#EXTM3U\n")}))["id"]
        for s in ok(c.get("/api/sources")):
            jobs.refresh_source(s["id"])
        ok(c.post(f"/api/sources/{a}/refresh"))
        assert len(ok(c.get("/api/sources"))) == 3

        # categories
        gs = ok(c.get("/api/groups"))
        adult = next(g["id"] for g in gs if g["name"] == "Adult")
        ok(c.post("/api/groups/bulk", json={"ids": [str(adult)], "enabled": False}))
        ok(c.post("/api/filters", json={"pattern": "24/7"}))
        ok(c.post("/api/filters", json={"pattern": "zzz"}))
        ok(c.delete(f"/api/filters/{ok(c.get('/api/filters'))[1]['id']}"))
        sug = ok(c.get("/api/category-suggestions"))
        ok(c.post("/api/category-suggestions/accept",
                  json={"target_group": sug[0]["target_group"], "categories": sug[0]["categories"]}))
        rule = {"match_type": "exact", "pattern": "UK", "source_id": None, "action": "map", "target_group": "Britain"}
        r1 = ok(c.post("/api/category-rules", json=rule))["id"]
        r2 = ok(c.post("/api/category-rules", json={**rule, "source_id": str(a), "action": "drop",
                                                    "target_group": "", "pattern": "Nope"}))["id"]
        ok(c.put(f"/api/category-rules/{r1}", json={**rule, "target_group": "UK TV"}))
        ids = [x["id"] for x in ok(c.get("/api/category-rules"))]
        ok(c.post("/api/category-rules/reorder", json={"ids": ids[::-1]}))
        ok(c.delete(f"/api/category-rules/{r2}"))

        # guides
        e = ok(c.post("/api/epg-sources", json={"name": "Extra", "url": f"{server}/extra-guide.xml", "priority": 0,
                                                "refresh_hours": 12}))["id"]
        ok(c.put(f"/api/epg-sources/{e}", json={"enabled": 1}))
        ok(c.put(f"/api/epg-sources/{e}", json={"priority": 3}))
        eids = [str(x["id"]) for x in ok(c.get("/api/epg-sources"))]
        ok(c.put("/api/epg-sources/order", json={"ids": eids}))
        ok(c.post(f"/api/epg-sources/{e}/refresh"))
        for i in eids:
            assert jobs.refresh_epg(int(i))["ok"]
        ok(c.get("/api/public-epg"))
        assert ok(c.get("/api/public-epg/open-epg?refresh=1"))["entries"]
        new = ok(c.post("/api/public-epg/open-epg", json={"ids": ["uae"], "priority": 0, "refresh_hours": 24}))
        ok(c.delete(f"/api/epg-sources/{new['ids'][0]}"))
        jobs.rebuild_outputs()

        # channels, tested so that every stream field has a value
        jobs.test_streams("all")
        page = ok(c.get("/api/channels", params={"search": "", "group": "", "enabled": "1", "health": "ok", "page": 1}))
        ch = {x["name"]: x["id"] for x in page["items"]}
        cnn, bbc = ch["CNN"], ch["BBC One"]
        for q in ({"health": "dead"}, {"health": "untested"}, {"epg": "matched"}, {"epg": "missing"}, {"group": "x"}):
            ok(c.get("/api/channels", params=q))
        ok(c.get("/api/channel-groups"))
        names = [g["name"] for g in ok(c.get("/api/group-order"))]
        ok(c.put("/api/group-order", json={"names": names[::-1]}))
        ok(c.put(f"/api/channels/{bbc}", json={"name": "BBC", "group_title": "", "logo": "", "number": "",
                                               "enabled": True}))
        ok(c.put(f"/api/channels/{bbc}", json={"number": "50"}))
        ok(c.post("/api/channels/bulk", json={"ids": [str(bbc)], "enabled": True}))
        ok(c.post("/api/channels/bulk", json={"ids": [str(bbc)], "group_title": "Britain"}))
        ok(c.post("/api/channels/test", json={"ids": [bbc]}))
        ok(c.post(f"/api/channels/{bbc}/test"))
        detail = ok(c.get(f"/api/channels/{cnn}"))
        assert len(detail["streams"]) == 2 and detail["guides"]
        g = detail["guides"][0]
        assert any(x["programmes"] for x in ok(c.get(f"/api/channels/{cnn}/listings"))["guides"])
        assert ok(c.get(f"/api/channels/{cnn}/listings"))["merged"]
        ok(c.get("/api/epg-channels", params={"search": "cnn"}))
        ok(c.get(f"/api/epg-sources/{g['epg_source_id']}/listings", params={"xml_id": g["xml_id"]}))
        ok(c.put(f"/api/channels/{cnn}/epg", json={"guides": [{k: g[k] for k in ("epg_source_id", "xml_id")}]}))
        ok(c.put(f"/api/channels/{cnn}/epg", json={"auto": True}))

        # web player
        pid = ok(c.post("/api/player/sessions", json={"channel_id": cnn}))["id"]
        end = time.time() + 20
        while (state := ok(c.get(f"/api/player/sessions/{pid}")))["state"] == "starting" and time.time() < end:
            time.sleep(0.05)
        assert state["playing"], state
        ok(c.get("/api/player/sessions"))
        hls = c.get(state["playlist"])
        assert hls.status_code == 200
        piece = next(x for x in hls.text.splitlines() if x.endswith(".ts"))
        assert c.get(f"/api/player/sessions/{pid}/{piece}").status_code == 200
        ok(c.delete(f"/api/player/sessions/{pid}"))
        assert c.get(f"/api/player/sessions/{pid}").status_code == 404
        ok(c.put("/api/player/view", json={"layout": 4, "channels": [cnn, None, None, None], "sound": 0, "volume": 1}))
        ok(c.get("/api/player/view"))

        # streams
        s0, s1 = (s["id"] for s in detail["streams"])
        assert ok(c.post(f"/api/streams/{s0}/test"))["status"] == "ok"
        ok(c.post("/api/streams/999999/test"))
        ok(c.post(f"/api/streams/{s0}/prefer", json={"preference": 1}))
        split = ok(c.post(f"/api/streams/{s1}/detach", json={"name": None}))["channel_id"]
        ok(c.post(f"/api/streams/{s1}/move", json={"channel_id": cnn}))
        ok(c.post(f"/api/streams/{s1}/unpin", json={}))
        ok(c.post(f"/api/channels/{cnn}/merge", json={"ids": [split]}))
        ok(c.post("/api/channels/cleanup"))
        for j in ("refresh_all", "rebuild", "test_streams?scope=untested"):
            ok(c.post(f"/api/jobs/{j}", json={}))
        ok(c.get("/api/status"))

        # player outputs
        for p in ("/playlist.m3u", "/playlist.m3u8", "/epg.xml", "/epg.xml.gz", f"/proxy/{cnn}.ts"):
            assert c.get(p).status_code == 200, p
        assert c.get(f"/play/{cnn}.ts").status_code == 302

        # AI
        assert c.post("/api/ai/test").status_code == 400
        ok(c.put("/api/settings", json={"ai_provider": "openai", "ai_model": "fake", "ai_base_url": llm,
                                        "ai_api_key": "", "ai_batch_size": 300, "ai_context_tokens": 0}))
        ok(c.get("/api/settings"))
        c.post("/api/ai/test")
        ok(c.post("/api/ai/suggest", json={"instruction": ""}))
        ok(c.post("/api/ai/suggest"))
        assert ok(c.post("/api/ai/chat", json={"message": "tidy up"}))["changed"]
        ok(c.get("/api/ai/chat"))
        ok(c.post("/api/ai/chat/undo", json={}))
        ok(c.post("/api/ai/chat/undo", json={}))  # nothing left to undo
        items = ok(c.get("/api/ai/suggestions"))["items"]
        assert items
        ok(c.post("/api/ai/suggestions/dismiss", json={"ids": [items[0]["id"]]}))
        ok(c.post("/api/ai/suggestions/apply", json={"ids": [items[0]["id"]]}))
        ok(c.delete("/api/ai/chat"))

        # API keys
        k = ok(c.post("/api/keys", json={"name": "Script", "access": "read", "expires_in_days": 30}))
        assert c.get("/api/status", headers={"X-API-Key": k["key"]}).status_code == 200
        assert c.post("/api/jobs/rebuild", headers={"X-API-Key": k["key"]}).status_code == 403
        assert c.get("/api/status", headers={"X-API-Key": "nope"}).status_code == 401
        assert ok(c.get("/api/keys"))[0]["last_used_at"]
        ok(c.put(f"/api/keys/{k['id']}", json={"enabled": False}))
        ok(c.delete(f"/api/keys/{k['id']}"))
        assert c.delete(f"/api/keys/{k['id']}").status_code == 404

        # users and login
        who = {"name": "anna", "password": "password-1"}
        assert c.get("/api/auth/me").status_code == 409
        uid = ok(c.post("/api/users", json={**who, "role": "admin"}))["id"]
        bob = ok(c.post("/api/users", json={"name": "bob", "password": "password-1", "role": "viewer"}))["id"]
        ok(c.put(f"/api/users/{bob}", json={"role": "editor", "name": "bob", "password": "", "enabled": True}))
        ok(c.post("/api/login-settings/enable", json=who))
        c.headers["X-UI-Token"] = re.search(r'ui-token" content="([^"]+)"', TestClient.request(c, "GET", "/").text)[1]
        ok(c.delete(f"/api/users/{bob}"))
        assert c.delete(f"/api/users/{bob}").status_code == 404
        ok(c.get("/api/login-settings"))
        provider = FakeProvider()
        ok(c.post("/api/login-settings/test", json=provider.oidc()))
        assert ok(c.post("/api/login-settings/test", json=provider.oidc(provider_url="http://127.0.0.1:1")))["error"]
        ok(c.put("/api/login-settings", json={"session_days": 30, "app_url": "http://testserver", **provider.oidc()}))
        ok(c.post("/api/login-settings/test"))
        ok(c.get("/api/auth/me"))
        url = ok(c.post("/api/auth/link"))["url"]
        TestClient.request(c, "GET", provider.answer(url))
        assert ok(c.get("/api/users"))[0]["linked_name"] == ok(c.get("/api/auth/me"))["linked_name"] == "anna"
        ok(c.delete("/api/auth/link"))
        ok(c.delete(f"/api/users/{uid}/link"))
        ok(c.put("/api/auth/password", json={"current_password": "password-1", "new_password": "password-2"}))
        ok(c.post("/api/auth/logout"))
        assert c.get("/api/status").status_code == 401
        assert c.post("/api/auth/login", json=who).status_code == 401
        ok(c.post("/api/auth/login", json={**who, "password": "password-2"}))
        ok(c.put("/api/login-settings", json={"enabled": False}))
        provider.server.shutdown()

        # Plex
        fake = FakePlex()
        monkeypatch.setattr(plex, "PLEX_TV", fake.url)
        monkeypatch.setattr(plex, "READ_BACK", (0,))
        assert c.post("/api/plex/sync").status_code == 400
        ok(c.get("/api/plex"))
        ok(c.post("/api/plex/sign-in"))
        fake.approved = True
        assert ok(c.post("/api/plex/sign-in/check"))["servers"]
        assert c.post("/api/plex/connect", json={"server_id": "x", "app_url": "http://a:1"}).status_code == 400
        ok(c.post("/api/plex/connect", json={"server_id": "srv1", "app_url": "http://192.168.1.50:8080"}))
        ok(c.put("/api/settings", json={"plex_groups": ["News"], "plex_max_channels": "100", "plex_tuners": "",
                                        "plex_token": ""}))
        ok(c.put("/api/settings", json={"plex_groups": []}))
        jobs.rebuild_outputs()
        jobs.plex_sync()
        assert ok(c.get("/api/plex"))["last_sync"]
        ok(c.post("/api/plex/sync"))
        ok(c.post("/api/plex/remove", json={"forget": False}))
        fake.srv.shutdown()

        # updates
        ok(c.get("/api/update"))
        ok(c.post("/api/update/check", json={}))
        (install["data"] / "update-status.json").write_text(json.dumps(
            {"state": "done", "message": "Updated", "old_commit": "a", "new_commit": "b", "started": "x",
             "finished": "y"}))
        ok(c.get("/api/update"))
        ok(c.post("/api/update", json={}))
        assert c.post("/api/update").status_code == 409

        ok(c.delete(f"/api/sources/{up}"))
    db.close_thread_connection()
    assert {op["operationId"] for *_, op in OPS} - Checked.seen == set()


# ---------------------------------------------------------------- requests: loose values, errors

def test_models_accept_what_the_handlers_accepted():
    assert S.ChannelUpdate(number="50", enabled=0).sent() == {"number": 50, "enabled": False}
    assert S.ChannelUpdate(number="", name=None).sent() == {"number": None, "name": None}
    assert S.ChannelUpdate(name=24, nonsense=1).sent() == {"name": "24"}
    assert S.SourceUpdate(enabled=1, refresh_hours="0.5", priority=None).sent() == {
        "enabled": True, "refresh_hours": 0.5, "priority": None}
    assert S.CategoryRuleIn(source_id="").sent() == {"source_id": None}
    assert S.IdsIn(ids=None).sent() == {"ids": []}
    assert S.IdsIn(ids=["3", 1]).sent() == {"ids": [3, 1]}
    assert S.SettingsUpdate(ai_api_key_set=True, merge_by_epg=True).sent() == {"merge_by_epg": True}


@pytest.fixture
def client(clean):  # noqa: F811
    with TestClient(app) as c:
        yield c


def _channel(name="One"):
    return db.run("INSERT INTO channels(name, group_title, number) VALUES(?, 'G', 5)", (name,)).lastrowid


def _stream(cid):
    src = db.run("INSERT INTO sources(name, type, url) VALUES('s', 'm3u', 'http://x')").lastrowid
    return db.run("INSERT INTO streams(source_id, ext_id, name, url, channel_id) VALUES(?, '1', 'n', 'http://x/1', ?)",
                  (src, cid)).lastrowid


def test_partial_update_keeps_the_rest(client):
    cid = _channel()
    assert client.put(f"/api/channels/{cid}", json={"enabled": False}).status_code == 200
    row = db.one("SELECT name, group_title, number, enabled, name_override FROM channels WHERE id=?", (cid,))
    assert row == {"name": "One", "group_title": "G", "number": 5, "enabled": 0, "name_override": 0}
    client.put(f"/api/channels/{cid}", json={"number": ""})
    assert db.one("SELECT number FROM channels WHERE id=?", (cid,))["number"] is None


def test_bad_requests_say_what_is_wrong(client):
    cid = _channel()
    sid = _stream(cid)
    for method, path, body, field in [
        ("POST", "/api/groups/bulk", {"ids": ["x"]}, "ids"),
        ("POST", f"/api/streams/{sid}/move", {}, "channel_id"),
        ("PUT", f"/api/channels/{cid}", {"enabled": False, "number": "abc"}, "number"),
        ("PUT", f"/api/channels/{cid}/epg", {"guides": [{"xml_id": "x"}]}, "epg_source_id"),
        ("PUT", f"/api/channels/{cid}", {"epg_channel_id": "x"}, "epg_source_id"),
        ("PUT", "/api/settings", {"output_mode": "nope"}, "output_mode"),
        ("POST", "/api/filters", [1], "body"),
    ]:
        r = client.request(method, path, json=body)
        assert r.status_code == 400, (path, r.text)
        d = r.json()
        assert isinstance(d["detail"], str) and field in d["detail"] and d["errors"], d
    assert db.one("SELECT enabled FROM channels WHERE id=?", (cid,))["enabled"] == 1

    r = client.post("/api/filters", content="{oops", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json()["detail"] == "body: Not valid JSON"
    r = client.get("/api/channels/abc")
    assert r.status_code == 422 and isinstance(r.json()["detail"], str) and "cid" in r.json()["detail"]
    # the handlers' own messages stay
    assert client.post("/api/sources", json={}).json()["detail"] == "name, type (m3u|xtream) and url are required"
    r = client.post("/api/category-rules", json={"pattern": "a", "target_group": "b", "source_id": 999})
    assert r.status_code == 400 and r.json()["detail"] == "unknown source 999"


def test_rejected_values_are_not_repeated(client):
    r = client.post("/api/sources", json={"name": "a", "type": "m3u", "url": "http://x", "password": ["hunter2"]})
    assert r.status_code == 400 and "password" in r.json()["detail"] and "hunter2" not in r.text


def test_unknown_streams_and_channels_are_404(client):
    cid = _channel()
    sid = _stream(cid)
    other = _channel("Two")
    for path, body in [(f"/api/streams/{sid + 99}/detach", {}), (f"/api/streams/{sid + 99}/move", {"channel_id": cid}),
                       (f"/api/streams/{sid}/move", {"channel_id": 9999}), ("/api/channels/9999/merge", {"ids": [other]})]:
        r = client.post(path, json=body)
        assert r.status_code == 404 and "not found" in r.json()["detail"], path
    assert db.one("SELECT channel_id, pinned_channel_id FROM streams WHERE id=?", (sid,)) == {
        "channel_id": cid, "pinned_channel_id": None}
    assert db.one("SELECT COUNT(*) AS n FROM channels")["n"] == 2


# ---------------------------------------------------------------- pages

def test_no_install_data_in_the_description(client):
    client.put("/api/settings", json={"output_token": "tok-5ecret", "ai_api_key": "sk-5ecret"})
    client.post("/api/sources", json={"name": "Priv4te", "type": "xtream", "url": "http://host-5ecret",
                                      "username": "u5ecret", "password": "p5ecret"})
    app.openapi_schema = None  # build it again with the data in place
    text = client.get("/openapi.json").text
    assert "5ecret" not in text and "Priv4te" not in text and json.loads(text) == SPEC


def test_docs_need_the_password_when_set(client, monkeypatch):
    paths = ("/docs", "/redoc", "/openapi.json", "/static/vendor/redoc/redoc.standalone.js")
    assert all(client.get(p).status_code == 200 for p in paths)
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    assert all(client.get(p).status_code == 401 for p in paths)
    auth = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
    assert all(client.get(p, headers=auth).status_code == 200 for p in paths)
    assert client.get("/healthz").status_code == 200


def test_pages_only_load_from_the_app(client):
    for p in ("/docs", "/redoc"):
        r = client.get(p)
        links = re.findall(r'(?:src|href)="([^"]+)"', r.text)
        assert len(links) >= 3 and not re.search(r"https?://|//", " ".join(links))
        for link in links:
            if not link.startswith("data:"):
                assert client.get("/" + link).status_code == 200, link
        csp = r.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "http" not in csp
    assert 'href="/docs"' in client.get("/").text


def test_vendored_files_are_the_recorded_ones():
    rows = re.findall(r"^\| `([^`]+)` .* `([0-9a-f]{64})` \|$", (STATIC / "vendor/VERSIONS.md").read_text(), re.M)
    assert len(rows) == 4
    for name, digest in rows:
        assert hashlib.sha256((STATIC / "vendor" / name).read_bytes()).hexdigest() == digest, name
