"""Everything the user sets must still be there after the app (or its LXC) restarts."""
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db, jobs, oauth, probe, users
from app.main import app


@pytest.fixture
def fresh_data_dir(monkeypatch):
    d = Path(tempfile.mkdtemp(prefix="iptvagg-restart-"))
    db.close_thread_connection()
    monkeypatch.setattr(config, "DATA_DIR", d)
    monkeypatch.setattr(config, "DB_PATH", d / "aggregator.db")
    monkeypatch.setattr(config, "EPG_CACHE_DIR", d / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", d / "output")
    yield d
    db.close_thread_connection()


def _snapshot(client) -> dict:
    def strip(rows, *keys):
        return [{k: v for k, v in r.items() if k not in keys} for r in rows]

    channels = client.get("/api/channels?size=500").json()["items"]
    return {
        "keys": strip(client.get("/api/keys").json(), "last_used_at", "last_used_ip"),
        "settings": client.get("/api/settings").json(),
        "sources": client.get("/api/sources").json(),
        "groups": client.get("/api/groups").json(),
        "filters": client.get("/api/filters").json(),
        "epg_sources": client.get("/api/epg-sources").json(),
        "channels": strip(channels, "last_checked"),
        "channel_detail": [client.get(f"/api/channels/{c['id']}").json() for c in channels],
        "view": client.get("/api/player/view").json(),
        "playlist": client.get("/playlist.m3u").text,
    }


def _restart():
    """Stop the app, drop every open database handle, start it again on the same data dir."""
    db.close_thread_connection()
    jobs._queued.clear()
    return TestClient(app)


def test_everything_survives_restart(server, fresh_data_dir):
    with TestClient(app) as client:
        client.put("/api/settings", json={
            "output_mode": "direct", "base_url": "http://192.168.1.50:8080", "merge_by_tvg_id": False,
            "strip_country_prefix": False, "hide_dead_channels": True, "new_channels_enabled": False,
            "test_interval_hours": 6, "test_workers": 2, "test_timeout_seconds": 10,
            "epg_days_past": 0, "epg_days_future": 3, "number_start": 100, "update_check": False,
            "player_convert_height": 480, "player_max_conversions": 1,
        })
        client.put("/api/settings", json={"output_token": "generate"})
        token = client.get("/api/settings").json()["output_token"]
        assert token

        sid = client.post("/api/sources", json={
            "name": "Provider A", "type": "m3u", "url": f"{server}/a.m3u", "priority": 3,
            "max_connections": 2, "user_agent": "MyUA/1.0", "refresh_hours": 6,
        }).json()["id"]
        client.post("/api/sources", json={"name": "Provider B", "type": "xtream", "url": f"{server}/get.php",
                                          "username": "u", "password": "p", "enabled": False})
        assert jobs.refresh_source(sid)["ok"]
        client.post("/api/epg-sources", json={"name": "Extra", "url": f"{server}/extra-guide.xml"})
        jobs.rebuild_outputs()

        adult = [g["id"] for g in client.get("/api/groups").json() if g["name"] == "Adult"]
        client.post("/api/groups/bulk", json={"ids": adult, "enabled": False})
        client.post("/api/filters", json={"pattern": "24/7"})
        jobs.rebuild_outputs()

        chans = {c["name"]: c for c in client.get("/api/channels?size=500").json()["items"]}
        cnn = next(c for n, c in chans.items() if "CNN" in n)
        bbc = next(c for n, c in chans.items() if "BBC" in n)
        client.put(f"/api/channels/{cnn['id']}", json={"name": "CNN International", "group_title": "News",
                                                       "number": 7, "enabled": True})
        client.put(f"/api/channels/{bbc['id']}", json={"enabled": False})
        stream = client.get(f"/api/channels/{cnn['id']}").json()["streams"][0]
        client.post(f"/api/streams/{stream['id']}/prefer", json={"preference": 1})
        jobs.rebuild_outputs()
        ui = {"X-UI-Token": re.search(r'name="ui-token" content="([^"]+)"', client.get("/").text)[1]}
        read = client.post("/api/keys", json={"name": "Read", "expires_in_days": 30}).json()["key"]
        full = client.post("/api/keys", json={"name": "Full", "access": "full"}).json()["key"]
        client.put("/api/settings", json={"api_key_required": True})
        assert client.get("/api/status", headers={"X-API-Key": read}).status_code == 200
        client.headers.update(ui)
        client.put("/api/player/view", json={"layout": 4, "channels": [bbc["id"], None, cnn["id"], None], "sound": 2,
                                             "volume": 0.3})
        before = _snapshot(client)

    with _restart() as client:
        assert client.get("/api/status").status_code == 401  # a key is still required
        assert client.get("/api/status", headers={"X-API-Key": read}).status_code == 200
        assert client.post("/api/jobs/rebuild", headers={"X-API-Key": full}).status_code == 200
        client.headers.update(ui)  # a page that stayed open during the restart
        after = _snapshot(client)
        client.put("/api/settings", json={"api_enabled": False})

    with _restart() as client:
        assert client.get("/api/status", headers={"X-API-Key": full}).status_code == 403

    assert after == before
    s = after["settings"]
    assert s["output_mode"] == "direct" and s["number_start"] == 100 and s["output_token"] == token
    assert s["update_check"] is False
    assert s["player_convert_height"] == 480 and s["player_max_conversions"] == 1
    v = after["view"]
    assert (v["layout"], v["sound"], v["volume"]) == (4, 2, 0.3) and v["channels"][2]["name"] == "CNN International"
    names = {c["name"]: c for c in after["channels"]}
    assert names["CNN International"]["number"] == 7
    assert not [c for n, c in names.items() if "BBC" in n][0]["enabled"]
    assert not [n for n in names if "XXX" in n]
    assert [f["pattern"] for f in after["filters"]] == ["24/7"]
    assert [x["password"] for x in after["sources"] if x["name"] == "Provider B"] == ["********"]


def test_users_links_and_open_logins_survive_restart(fresh_data_dir):
    with TestClient(app) as client:
        for name, role in (("anna", "admin"), ("bob", "viewer")):
            client.post("/api/users", json={"name": name, "password": "password-1", "role": role})
        client.put("/api/login-settings", json={"session_days": 9, "provider_url": "https://id.example.com"})
        oauth.link(1, {"issuer": "https://id.example.com", "subject": "x", "name": "Anna P"})
        assert client.post("/api/login-settings/enable", json={"name": "anna", "password": "password-1"}).status_code == 200
        client.headers["X-UI-Token"] = re.search(r'name="ui-token" content="([^"]+)"', client.get("/").text)[1]
        before = [client.get(p).json() for p in ("/api/users", "/api/login-settings", "/api/auth/me")]
        cookies, headers = dict(client.cookies), dict(client.headers)
    users.guesses.tries.clear()

    with _restart() as client:
        assert client.get("/", follow_redirects=False).status_code == 303
        client.cookies.update(cookies)
        client.headers.update(headers)  # the page that stayed open
        assert [client.get(p).json() for p in ("/api/users", "/api/login-settings", "/api/auth/me")] == before
        assert before[0][0]["linked_name"] == "Anna P" and before[1]["session_days"] == 9 and before[2]["linked"]
        assert client.post("/api/auth/login", json={"name": "bob", "password": "password-1"}).status_code == 200


def test_never_refreshed_source_is_due_even_without_interval():
    assert jobs._due(None, 0)
    assert jobs._due("", 12)
    now = datetime.now(timezone.utc)
    assert not jobs._due(now.isoformat(), 0)
    assert not jobs._due(now.isoformat(), 12)
    assert jobs._due((now - timedelta(hours=13)).isoformat(), 12)


def test_interrupted_stream_test_runs_again_after_restart(fresh_data_dir, monkeypatch):
    with TestClient(app):
        db.set_settings({"test_interval_hours": 24})
        jobs._queued.clear()
        jobs.schedule_due()
        # queued, but not recorded as done: a restart now must not skip it
        assert "test_streams" in jobs.pending()
        assert jobs._last("last_test") is None

    with _restart():
        jobs.schedule_due()
        assert "test_streams" in jobs.pending()

        # a run that crashes still counts as done, so it isn't retried every minute
        def boom(ids):
            raise RuntimeError("probe failed")
        monkeypatch.setattr(probe, "test_streams", boom)
        with pytest.raises(RuntimeError):
            jobs.test_streams("enabled")
        assert jobs._last("last_test") is not None
        jobs._queued.clear()
        jobs.schedule_due()
        assert "test_streams" not in jobs.pending()
