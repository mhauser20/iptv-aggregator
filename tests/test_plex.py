"""Plex Live TV: the emulated tuner, its numbers and guide, and the automatic sync."""
import json
import re
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from lxml import etree

from app import config, connections, db, jobs, plex, tuner
from app.main import app
from tests.fake_plex import TOKEN, FakePlex
from tests.test_restart import fresh_data_dir  # noqa: F401

APP = "http://192.168.1.50:8080"


@pytest.fixture
def client(server, fresh_data_dir, monkeypatch):  # noqa: F811
    monkeypatch.setattr(plex, "READ_BACK", (0,))
    jobs._queued.clear()
    with TestClient(app) as c:
        c.put("/api/settings", json={"merge_by_epg": False})
        sid = c.post("/api/sources", json={"name": "A", "type": "m3u", "url": f"{server}/a.m3u"}).json()["id"]
        jobs.refresh_source(sid)
        jobs.rebuild_outputs()
        yield c
    jobs._queued.clear()


@pytest.fixture
def fake(monkeypatch):
    f = FakePlex()
    monkeypatch.setattr(plex, "PLEX_TV", f.url)
    yield f
    f.srv.shutdown()


@pytest.fixture
def linked(client, fake):
    r = client.post("/api/plex/connect", json={"url": fake.url, "token": TOKEN, "app_url": APP + "/"})
    assert r.status_code == 200, r.text
    jobs.rebuild_outputs()
    jobs.plex_sync()
    assert client.get("/api/plex").json()["error"] is None
    return client


def _path():
    return plex.base_path()


def _lineup(c) -> dict[str, int]:
    return {x["GuideName"]: int(x["GuideNumber"]) for x in c.get(_path() + "/lineup.json").json()}


def _add_channel(name: str, group: str = "AAA") -> int:
    """A new channel that sorts before all others."""
    cid = db.run("INSERT INTO channels(name, group_title) VALUES(?,?)", (name, group)).lastrowid
    sid = db.one("SELECT id FROM sources")["id"]
    db.run("INSERT INTO streams(source_id, ext_id, name, url, channel_id, pinned_channel_id, group_title) "
           "VALUES(?,?,?,?,?,?,?)", (sid, name, name, f"http://127.0.0.1:9/{name}", cid, cid, group))
    return cid


# ---------------------------------------------------------------- tuner

def test_tuner_answers_only_under_its_secret(linked, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    db.set_settings({"output_token": "tok", "api_enabled": False, "api_key_required": True})
    d = linked.get(_path() + "/discover.json").json()
    assert d["BaseURL"] == APP + _path() and d["LineupURL"] == d["BaseURL"] + "/lineup.json" and d["TunerCount"] == 1
    for p in ("lineup.json", "lineup_status.json", "device.xml", "guide.xml"):
        assert linked.get(f"{_path()}/{p}").status_code == 200, p
        assert linked.get(f"/plex/wrong/{p}").status_code == 404
    assert linked.post(_path() + "/lineup.post?scan=start").status_code == 200
    assert linked.get(_path() + "/auto/v9999").status_code == 404
    db.set_settings({"plex_enabled": False})
    assert linked.get(_path() + "/lineup.json").status_code == 404


def test_tuner_count(linked):
    db.run("UPDATE sources SET max_connections=3")
    assert tuner.tuner_count() == 3
    db.set_settings({"plex_tuners": 2})
    assert tuner.tuner_count() == 2


def test_numbers_stay_when_channels_come_and_go(linked):
    before = _lineup(linked)
    _add_channel("AAA New")
    cnn = db.one("SELECT id FROM channels WHERE name='CNN'")["id"]
    db.run("UPDATE channels SET enabled=0 WHERE id=?", (cnn,))
    jobs.rebuild_outputs()
    now = _lineup(linked)
    assert "CNN" not in now and now["AAA New"] not in before.values()
    assert {k: v for k, v in now.items() if k != "AAA New"} == {k: v for k, v in before.items() if k != "CNN"}
    db.run("UPDATE channels SET enabled=1 WHERE id=?", (cnn,))
    jobs.rebuild_outputs()
    assert _lineup(linked)["CNN"] == before["CNN"]


def test_number_set_by_hand_wins(linked):
    before = _lineup(linked)
    a, b = list(before)[:2]
    db.run("UPDATE channels SET number=? WHERE name=?", (before[a], b))
    jobs.rebuild_outputs()
    now = _lineup(linked)
    assert now[b] == before[a] and now[a] != before[a] and len(set(now.values())) == len(now)


def test_limit_keeps_channels_already_in_plex(linked):
    before = _lineup(linked)
    linked.put("/api/settings", json={"plex_max_channels": len(before)})
    _add_channel("AAA New")
    jobs.rebuild_outputs()
    assert _lineup(linked) == before
    assert linked.get("/api/plex").json()["left_out"] == 1


def test_groups(linked):
    linked.put("/api/settings", json={"plex_groups": ["US News"]})
    jobs.rebuild_outputs()
    assert set(_lineup(linked)) == {"CNN", "Fox News"}


def test_guide_uses_lineup_numbers_and_placeholders(linked):
    jobs.refresh_epg(db.one("SELECT id FROM epg_sources")["id"])
    jobs.rebuild_outputs()
    names = _lineup(linked)
    tv = etree.fromstring(linked.get(_path() + "/guide.xml").content)
    assert {int(c.get("id")) for c in tv.iter("channel")} == set(names.values())
    titles = {n: {p.findtext("title") for p in tv.iter("programme") if p.get("channel") == str(i)}
              for n, i in names.items()}
    assert all(re.match(r"cnn.us show", t) for t in titles["CNN"]) and titles["CNN"]
    assert titles["Fox News"] == {"Fox News"}


def test_expired_programmes_are_no_guide_change(linked):
    chans = jobs.output.output_channels()
    assert not tuner.refresh(chans)["guide_changed"]
    epg = config.OUTPUT_DIR / "epg.xml"
    text = epg.read_text()
    new = text.replace("</tv>", f'<programme start="20300101000000 +0000" stop="20300101010000 +0000" '
                                f'channel="{chans[0]["tvg_id"]}"><title>New</title></programme></tv>')
    epg.write_text(new)
    assert tuner.refresh(chans)["guide_changed"]
    epg.write_text(text)
    assert not tuner.refresh(chans)["guide_changed"]


# ---------------------------------------------------------------- connect

def test_sign_in_and_connect(client, fake):
    url = client.post("/api/plex/sign-in").json()["url"]
    assert url.startswith("https://app.plex.tv/auth#?") and "code=abcd" in url
    assert client.post("/api/plex/sign-in/check").json() == {"signed_in": False, "servers": []}
    fake.approved = True
    r = client.post("/api/plex/sign-in/check").json()
    assert r == {"signed_in": True, "servers": [{"id": "srv1", "name": "Home", "online": True}]}
    assert client.post("/api/plex/connect", json={"server_id": "srv1", "app_url": APP}).status_code == 200
    jobs.rebuild_outputs()
    jobs.plex_sync()
    st = client.get("/api/plex").json()
    assert st["server_name"] == "Home" and st["server_url"] == fake.url and not st["error"] and st["last_sync"]
    assert fake.enabled() == {str(n) for n in _lineup(client).values()}
    # nothing secret comes back, and the account login is gone
    everything = client.get("/api/settings").text + client.get("/api/plex").text
    assert TOKEN not in everything and "account-token" not in everything
    assert not plex.state()["account_token"]


@pytest.mark.parametrize("body, text", [
    ({"url": "URL", "token": "bad", "app_url": APP}, "refused the login"),
    ({"url": "http://127.0.0.1:1", "token": TOKEN, "app_url": APP}, "Can't reach Plex"),
    ({"url": "nonsense", "token": TOKEN, "app_url": APP}, "must look like"),
    ({"url": "URL", "token": TOKEN, "app_url": ""}, "must look like"),
    ({"url": "URL", "app_url": APP}, "token is needed"),
])
def test_failed_connect_saves_nothing(client, fake, body, text):
    r = client.post("/api/plex/connect", json={**body, "url": body["url"].replace("URL", fake.url)})
    assert r.status_code == 400 and text in r.json()["detail"]
    assert not db.setting("plex_enabled") and not db.setting("plex_token")


# ---------------------------------------------------------------- sync

def _sync(c) -> dict:
    jobs.rebuild_outputs()
    jobs.plex_sync()
    return c.get("/api/plex").json()


@pytest.mark.parametrize("xml", [False, True])
def test_new_and_removed_channels_reach_plex(linked, fake, xml):
    fake.xml = xml
    antenna = json.dumps(fake.devices["7"])
    _add_channel("AAA New")
    db.run("UPDATE channels SET enabled=0 WHERE name='CNN'")
    assert _sync(linked)["error"] is None
    assert fake.enabled() == {str(n) for n in _lineup(linked).values()}
    assert "AAA New" in _lineup(linked) and "CNN" not in _lineup(linked)
    assert json.dumps(fake.devices["7"]) == antenna and "8" in fake.dvrs
    assert not any("/7/" in p or "/8/" in p for _, p, _ in fake.writes())


def test_nothing_is_written_without_changes(linked, fake):
    fake.calls.clear()
    assert _sync(linked)["error"] is None
    assert fake.calls and not fake.writes()


def test_guide_changes_are_pushed_but_not_constantly(linked, fake):
    fake.calls.clear()
    plex.remember(guide_rev="new")
    jobs.plex_sync()
    assert not fake.writes()  # just pushed
    plex.remember(pushed_at=(datetime.now(timezone.utc) - timedelta(hours=4)).isoformat())
    jobs.plex_sync()
    assert any(p.endswith("/channelmap") for _, p, _ in fake.writes())
    fake.calls.clear()
    jobs.plex_sync()
    assert not fake.writes()


def test_ignored_map_is_a_failure_and_retried(linked, fake):
    fake.ignore_map = True
    _add_channel("AAA New")
    st = _sync(linked)
    assert "not taken over" in st["error"] and not plex.due()
    plex.remember(next_try=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    assert plex.due()
    jobs.schedule_due()
    assert "plex_sync" in jobs.pending()
    fake.ignore_map = False
    jobs.plex_sync()
    assert linked.get("/api/plex").json()["error"] is None and str(_lineup(linked)["AAA New"]) in fake.enabled()


def test_pauses_grow_to_an_hour(linked, fake):
    fake.down = True
    waits = []
    for _ in range(9):
        jobs.plex_sync()
        waits.append(round((datetime.fromisoformat(plex.state()["next_try"]) - datetime.now(timezone.utc))
                           .total_seconds() / 60))
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]


def test_empty_lineup_is_never_sent(linked, fake):
    had = fake.enabled()
    linked.put("/api/settings", json={"plex_groups": ["Nope"]})
    assert "no channels" in _sync(linked)["error"]
    assert fake.enabled() == had


def test_app_address_changed(linked, fake):
    linked.put("/api/settings", json={"plex_app_url": "http://192.168.1.99:8080"})
    assert _sync(linked)["error"] is None
    assert fake.ours()["uri"].startswith("http://192.168.1.99:8080/plex/")
    assert "192.168.1.99" in fake.dvrs["30"]["lineup"] and len(fake.devices) == 2


def test_700_channels_fit_in_one_request(linked, fake):
    with db.transaction() as conn:
        conn.execute("DELETE FROM plex_channels")
        cids = [conn.execute("INSERT INTO channels(name) VALUES(?)", (f"C{i}",)).lastrowid for i in range(700)]
        conn.executemany("INSERT INTO plex_channels VALUES(?,?,1)", [(c, 9000 + i) for i, c in enumerate(cids)])
    jobs.plex_sync()
    assert plex.state()["error"] is None and len(fake.enabled()) == 700


def test_remove(linked, fake):
    fake.down = True
    assert linked.post("/api/plex/remove").status_code == 400 and db.setting("plex_enabled")
    fake.down = False
    assert linked.post("/api/plex/remove").status_code == 200
    assert set(fake.devices) == {"7"} and set(fake.dvrs) == {"8"}
    assert not db.setting("plex_enabled") and not db.setting("plex_token")
    jobs.plex_sync()  # does nothing any more
    assert linked.post("/api/plex/sync").status_code == 400


def test_survives_restart(linked, fake):
    db.set_settings({"plex_groups": ["US News"], "plex_tuners": 4})
    jobs.rebuild_outputs()
    before = (linked.get("/api/plex").json(), linked.get("/api/settings").json(), _lineup(linked), plex.state())
    db.close_thread_connection()
    with TestClient(app) as again:
        assert (again.get("/api/plex").json(), again.get("/api/settings").json(), _lineup(again),
                plex.state()) == before
        jobs.plex_sync()
        assert plex.state()["error"] is None


# ---------------------------------------------------------------- watching, through a real server

@pytest.fixture
def live(linked, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning", lifespan="off"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    while not srv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}{_path()}"
    srv.should_exit = True
    t.join(10)


@pytest.fixture
def endless(tmp_path):
    """An endless live stream."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            p = subprocess.Popen([config.FFMPEG, "-v", "error", "-re", "-stream_loop", "-1", "-i",
                                  "tests/fixtures/hd720.ts", "-c", "copy", "-f", "mpegts", "-"],
                                 stdout=subprocess.PIPE)
            try:
                while data := p.stdout.read(8192):
                    self.wfile.write(data)
            except OSError:
                pass
            finally:
                p.kill()
                p.wait()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/live"
    srv.shutdown()


def _until(check, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def test_watch_failover_limit_and_stop(live, linked, endless):
    sid = db.one("SELECT id FROM sources")["id"]
    n = _lineup(linked)
    cnn, bbc = db.one("SELECT id FROM channels WHERE name='CNN'")["id"], n["BBC One"]
    # a dead stream that ranks first, then the live one
    db.run("UPDATE streams SET url=?, preference=0 WHERE channel_id=?", (endless, cnn))
    db.run("INSERT INTO streams(source_id, ext_id, name, url, channel_id, preference) VALUES(?,?,?,?,?,5)",
           (sid, "dead", "CNN", "http://127.0.0.1:9/dead", cnn))
    with httpx.stream("GET", f"{live}/auto/v{n['CNN']}", timeout=30) as r:
        assert r.status_code == 200 and r.headers["content-type"] == "video/mp2t"
        data = r.iter_bytes(188)  # kept: dropping it closes the connection
        assert next(data)[0] == 0x47  # MPEG-TS sync byte
        assert connections.viewers(sid) == 1 and tuner.watching == 1
        busy = httpx.get(f"{live}/auto/v{bbc}", timeout=30)
        assert busy.status_code == 503 and busy.headers["x-hdhomerun-error"].startswith("805")
        assert sum(len(next(data)) for _ in range(5000)) > 900_000  # keeps flowing
    assert _until(lambda: connections.viewers(sid) == 0 and tuner.watching == 0)


def test_dead_channel(live, linked):
    r = httpx.get(f"{live}/auto/v{_lineup(linked)['Fox News']}", timeout=60)
    assert r.status_code == 503 and r.headers["x-hdhomerun-error"].startswith("807")
    assert connections.viewers(db.one("SELECT id FROM sources")["id"]) == 0


def test_stream_that_keeps_ending_stops(live, linked):
    r = httpx.get(f"{live}/auto/v{_lineup(linked)['BBC One']}", timeout=60)  # a short file, not a live stream
    assert r.status_code == 200 and len(r.content) > 10_000
    assert connections.viewers(db.one("SELECT id FROM sources")["id"]) == 0
