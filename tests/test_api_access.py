"""Who may use the API: the web UI, programs with and without keys, and the switches."""
import base64
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import api_keys, config, db, jobs
from app.main import STATIC, app

BASIC = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
DOCS = ("/docs", "/redoc", "/openapi.json")


@pytest.fixture
def client(tmp_path, monkeypatch):
    db.close_thread_connection()
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "keys.db")
    api_keys._noted.clear()
    with TestClient(app) as c:
        yield c
    db.close_thread_connection()


@pytest.fixture
def password(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")


def ui(client, headers=None) -> dict:
    page = client.get("/", headers=headers).text
    return {"X-UI-Token": re.search(r'name="ui-token" content="([^"]{40,})"', page)[1]}


def make(name="k", access="read", days=None) -> tuple[int, dict]:
    k = api_keys.create(name, access, days)
    return k["id"], {"X-API-Key": k["key"]}


def status(client, headers=None, path="/api/status", method="GET", **kw) -> int:
    return client.request(method, path, headers=headers, **kw).status_code


# ---------------------------------------------------------------- switches

def test_defaults_change_nothing(client):
    assert status(client) == 200 and all(status(client, path=p) == 200 for p in DOCS)
    s = client.get("/api/settings").json()
    assert s["api_enabled"] is True and s["api_key_required"] is False and s["admin_password_set"] is False


def test_defaults_with_password(client, password):
    r = client.get("/api/status")
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    assert status(client, BASIC) == 200
    assert client.get("/api/settings", headers=BASIC).json()["admin_password_set"] is True


@pytest.mark.parametrize("pw", [False, True])
def test_api_off(client, monkeypatch, pw):
    if pw:
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    login = BASIC if pw else {}
    page = {**ui(client, login), **login}
    _, key = make(access="full")
    assert 'id="api-docs" hidden' not in client.get("/", headers=login).text
    assert client.put("/api/settings", json={"api_enabled": False}, headers=page).status_code == 200
    for h in (None, key, BASIC):
        r = client.get("/api/channels", headers=h)
        assert r.status_code == 403 and "switched off" in r.json()["detail"]
        assert all(status(client, h, p) == 403 for p in DOCS)
    assert status(client, path="/healthz") == status(client, path="/playlist.m3u") == 200
    assert status(client, path="/epg.xml") == 200
    # the web UI goes on, and can switch it on again
    assert status(client, page) == 200 and status(client, page, "/api/keys") == 200
    assert 'id="api-docs" hidden' in client.get("/", headers=login).text
    assert client.put("/api/settings", json={"api_enabled": True}, headers=page).status_code == 200
    assert status(client, key) == 200


@pytest.mark.parametrize("pw", [False, True])
def test_key_required(client, monkeypatch, pw):
    if pw:
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    login = BASIC if pw else {}
    page = {**ui(client, login), **login}
    client.put("/api/settings", json={"api_key_required": True}, headers=page)
    for h in (None, BASIC):
        r = client.get("/api/status", headers=h)
        assert r.status_code == 401 and "API key is needed" in r.json()["detail"]
    assert status(client, page) == 200  # even without any key
    _, key = make()
    assert status(client, key) == 200
    assert status(client, {**BASIC, **key}) == 200
    assert all(status(client, login, p) == 200 for p in DOCS)


def test_page_token_does_not_replace_the_password(client, password):
    page = ui(client, BASIC)
    assert status(client, page) == 401 and status(client, {**page, **BASIC}) == 200
    client.put("/api/settings", json={"api_key_required": True}, headers={**page, **BASIC})
    assert status(client, {"X-UI-Token": "wrong", **BASIC}) == 401
    assert status(client, {"X-UI-Token": "ü".encode("latin-1"), **BASIC}) == 401


def test_switches_ignore_blank_and_do_not_rebuild(client):
    jobs._queued.clear()
    s = client.put("/api/settings", json={"api_enabled": None, "api_key_required": ""}).json()
    assert s["api_enabled"] is True and s["api_key_required"] is False
    client.put("/api/settings", json={"api_key_required": True})
    assert "rebuild" not in jobs.pending()


# ---------------------------------------------------------------- keys

def test_key_instead_of_password(client, password):
    _, key = make()
    assert status(client, key) == 200 and status(client, key, "/openapi.json") == 200
    assert status(client, {"Authorization": f"Bearer {key['X-API-Key']}"}) == 200
    for p in ("/", "/static/app.js", "/docs"):  # the page would hand out the page token
        assert status(client, key, p) == 401, p


def test_unusable_keys_are_refused_on_an_open_api(client):
    kid, key = make(days=30)
    assert status(client, key) == 200
    for bad in ("nope", "", "ü".encode("latin-1")):
        assert status(client, {"X-API-Key": bad}) == 401
    client.put(f"/api/keys/{kid}", json={"enabled": False})
    assert "switched off" in client.get("/api/status", headers=key).json()["detail"]
    client.put(f"/api/keys/{kid}", json={"enabled": True})
    assert status(client, key) == 200
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    db.run("UPDATE api_keys SET expires_at=? WHERE id=?", (past, kid))
    assert "expired" in client.get("/api/status", headers=key).json()["detail"]
    assert client.get("/api/keys").json()[0]["expired"] is True
    assert client.delete(f"/api/keys/{kid}").status_code == 200
    assert "Unknown" in client.get("/api/status", headers=key).json()["detail"]
    assert client.delete(f"/api/keys/{kid}").status_code == 404
    assert client.put(f"/api/keys/{kid}", json={"name": "x"}).status_code == 404


def test_full_key_is_shown_once_and_not_stored(client):
    r = client.post("/api/keys", json={"name": " Home Assistant ", "expires_in_days": 90}).json()
    assert r["name"] == "Home Assistant" and r["access"] == "read" and r["key"].startswith(r["prefix"])
    left = datetime.fromisoformat(r["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(days=89) < left <= timedelta(days=90)
    listed = client.get("/api/keys").json()
    assert "key" not in listed[0] and r["key"] not in str(listed)
    for f in config.DB_PATH.parent.glob("keys.db*"):
        assert r["key"].encode() not in f.read_bytes()


def test_bad_key_requests(client):
    for body in ({}, {"name": "  "}, {"name": "a", "access": "admin"}, {"name": "a", "expires_in_days": 0}):
        assert client.post("/api/keys", json=body).status_code == 400, body
    assert client.get("/api/keys").json() == []
    for never in (None, ""):  # as the web UI sends it
        r = client.post("/api/keys", json={"name": "a", "expires_in_days": never})
        assert r.status_code == 200 and r.json()["expires_at"] is None


def test_read_only_and_full(client):
    kid, key = make()
    cid = db.run("INSERT INTO channels(name) VALUES('One')").lastrowid
    r = client.put(f"/api/channels/{cid}", json={"name": "Two"}, headers=key)
    assert r.status_code == 403 and "read only" in r.json()["detail"]
    assert db.one("SELECT name FROM channels WHERE id=?", (cid,))["name"] == "One"
    client.put(f"/api/keys/{kid}", json={"access": "full"})
    assert status(client, key, f"/api/channels/{cid}", "PUT", json={"name": "Two"}) == 200


def test_keys_cannot_extend_their_power(client, password):
    kid, key = make(access="full")
    for method, path in (("GET", "/api/keys"), ("POST", "/api/keys"), ("PUT", f"/api/keys/{kid}"),
                         ("DELETE", f"/api/keys/{kid}")):
        assert status(client, {**key, **BASIC}, path, method, json={"name": "x"}) == 403, method
    r = client.put("/api/settings", json={"api_key_required": False, "test_workers": 2}, headers=key)
    assert r.status_code == 403
    assert db.setting("test_workers") == 4 and [k["name"] for k in api_keys.list_keys()] == ["k"]
    assert client.put("/api/settings", json={"test_workers": 2}, headers=key).status_code == 200


def test_player_links_ignore_keys(client):
    client.put("/api/settings", json={"output_token": "tok"})
    _, key = make(access="full")
    assert status(client, key, "/playlist.m3u") == 401
    assert status(client, path="/playlist.m3u?token=tok") == 200


# ---------------------------------------------------------------- last use

def test_last_use_is_stored_at_most_once_a_minute(client, monkeypatch):
    kid, key = make()
    assert api_keys.get(kid)["last_used_at"] is None
    writes = []
    real = api_keys.note_use
    monkeypatch.setattr(api_keys, "note_use", lambda *a: (writes.append(a), real(*a)))
    for _ in range(3):
        assert status(client, key) == 200
    row = api_keys.get(kid)
    assert len(writes) == 1 and row["last_used_at"] and row["last_used_ip"] == "testclient"
    api_keys._noted[kid] = time.monotonic() - 61
    status(client, key)
    assert len(writes) == 2


def test_new_key_with_the_id_of_a_removed_one(client):
    kid, key = make()
    status(client, key)
    client.delete(f"/api/keys/{kid}")
    again, key = make()
    status(client, key)
    assert again == kid and api_keys.get(again)["last_used_at"]


def test_busy_database_does_not_fail_the_request(client, monkeypatch):
    kid, key = make()

    def locked(*a):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(api_keys.db, "run", locked)
    assert status(client, key) == 200
    monkeypatch.undo()


# ---------------------------------------------------------------- web UI

def test_web_ui_marks_all_its_requests():
    js = (STATIC / "app.js").read_text()
    # besides the wrapper itself, only the open health check is fetched directly
    assert re.findall(r"(?<!ui)\bfetch\(([^,)]+)", js) == ["path", '"/healthz"']
    player = (STATIC / "player.js").read_text()
    assert not re.search(r"(?<!ui)\bfetch\(", player) and 'setRequestHeader("X-UI-Token"' in player
