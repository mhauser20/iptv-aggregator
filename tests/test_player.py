"""Web player: real ffmpeg against live streams made on the fly, provider connection limits, failover."""
import select
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import config, connections, db, player, probe
from app.main import app

ENCODE = {
    "h264": ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "ac3"],
    "hevc": ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none", "-c:a", "aac"],
    "mpeg2": ["-c:v", "mpeg2video", "-flags", "+ilme+ildct", "-c:a", "mp2"],
}


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    """Eight seconds of each kind, encoded side by side."""
    d = tmp_path_factory.mktemp("clips")
    procs = [subprocess.Popen(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=8", "-f", "lavfi", "-i",
         "sine=d=8", *args, "-g", "25", "-f", "mpegts", str(d / kind)]) for kind, args in ENCODE.items()]
    assert all(p.wait() == 0 for p in procs)
    return {k: (d / k).read_bytes() for k in ENCODE}


class Provider:
    """Sends a clip at about four times live speed, as often as asked, and counts connections."""

    def __init__(self, clips):
        self.connections, self.most, self.requests, self.lock = set(), 0, [], threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                kind, _, rest = self.path[1:].partition("/")
                with outer.lock:
                    outer.requests.append((self.path, self.headers.get("User-Agent")))
                if kind not in clips:
                    self.send_response(403)
                    self.end_headers()
                    return
                with outer.lock:
                    outer.connections.add(self.connection)
                    outer.most = max(outer.most, outer.open)
                try:
                    self.send_response(200)
                    self.end_headers()
                    data, step = clips[kind], len(clips[kind]) // 80
                    for i in range(0, len(data), step):
                        self.wfile.write(data[i:i + step])
                        time.sleep(0.025)
                    if "hang" in rest:
                        self.connection.settimeout(60)
                        self.connection.recv(1)  # until the other side hangs up
                except OSError:
                    pass
                finally:
                    with outer.lock:
                        outer.connections.discard(self.connection)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @property
    def open(self) -> int:
        """Players send nothing after their request, so a connection with something to read was closed by the player.
        The thread sending to it may only find out a moment later."""
        return sum(not select.select([c], [], [], 0)[0] for c in list(self.connections))


@pytest.fixture
def provider(clips):
    p = Provider(clips)
    yield p
    p.server.shutdown()


@pytest.fixture
def client(tmp_path, monkeypatch):
    db.close_thread_connection()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "p.db")
    with TestClient(app) as c:
        yield c
    db.close_thread_connection()


def source(name="A", limit=1, ua=""):
    return db.run("INSERT INTO sources(name, type, url, max_connections, user_agent) VALUES(?, 'm3u', 'http://x', ?, ?)",
                  (name, limit, ua)).lastrowid


def channel(name, *streams):
    """streams: (source, url, codec) with an optional dict of other columns."""
    cid = db.run("INSERT INTO channels(name) VALUES(?)", (name,)).lastrowid
    for n, (sid, url, codec, *more) in enumerate(streams):
        cols = {"source_id": sid, "ext_id": f"{cid}-{n}", "name": f"{name} {n}", "url": url, "vcodec": codec,
                "channel_id": cid, "status": "ok", **(more[0] if more else {})}
        db.run(f"INSERT INTO streams({','.join(cols)}) VALUES({','.join('?' * len(cols))})", list(cols.values()))
    return cid


def start(client, cid, **kw):
    r = client.post("/api/player/sessions", json={"channel_id": cid, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def wait(client, pid, *states, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/player/sessions/{pid}").json()
        if s["state"] in states:
            return s
        time.sleep(0.1)
    raise AssertionError(f"still {s}")


def video(client, s, tmp_path) -> dict:
    """What a browser gets, as ffprobe sees it."""
    text = client.get(s["playlist"]).text
    names = [x for x in text.splitlines() if x.endswith(".ts")]
    assert names and "#EXT-X-ENDLIST" not in text
    r = client.get(s["playlist"].replace("live.m3u8", names[-1]))
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp2t"
    f = tmp_path / "seg.ts"
    f.write_bytes(r.content)
    return probe.ffprobe(str(f), {}, 10)


def idle(provider, timeout=5):
    end = time.time() + timeout
    while provider.open and time.time() < end:
        time.sleep(0.05)
    return provider.open == 0


@pytest.mark.parametrize("kind,recorded,converted", [
    ("h264", "h264", False), ("hevc", "hevc", True), ("mpeg2", "mpeg2video", True),
    ("hevc", "h264", True), ("h264", "hevc", False), ("mpeg2", None, True),  # recorded wrongly or never tested
])
def test_every_kind_becomes_browser_video(client, provider, tmp_path, kind, recorded, converted):
    cid = channel("One", (source(ua="Deck/1"), f"{provider.url}/{kind}/hang", recorded))
    pid = start(client, cid)
    s = wait(client, pid, "playing", "failed")
    assert s["state"] == "playing", s
    assert s["playing"]["converted"] is converted and s["playing"]["source_name"] == "A"
    v = video(client, s, tmp_path)
    assert (v["vcodec"], v["acodec"], v["height"]) == ("h264", "aac", 360)
    assert provider.requests[0][1] == "Deck/1" and provider.most == 1
    folder = player._sessions[pid].feed.folder
    assert client.delete(f"/api/player/sessions/{pid}").json() == {"ok": True}
    assert idle(provider) and not folder.exists() and connections.viewers(1) == 0
    assert client.get(s["playlist"]).status_code == 404
    assert client.delete(f"/api/player/sessions/{pid}").status_code == 404


def test_limit_uses_other_source_then_explains(client, provider):
    a, b = source("A"), source("B")
    one = channel("One", (a, f"{provider.url}/h264/hang", "h264"))
    two = channel("Two", (a, f"{provider.url}/h264/hang2", "h264"), (b, f"{provider.url}/h264/hang3", "h264"))
    three = channel("Three", (a, f"{provider.url}/h264/hang4", "h264"))
    p1 = start(client, one)
    wait(client, p1, "playing")
    s2 = wait(client, start(client, two), "playing", "failed")
    assert s2["state"] == "playing" and s2["playing"]["source_name"] == "B"
    s3 = wait(client, start(client, three), "playing", "failed")
    assert s3["state"] == "failed" and "A: its 1 connection is in use" in s3["message"]
    assert provider.most == 2 and wait(client, p1, "playing")
    # changing channel: the connection is free again as soon as the stop is answered
    client.delete(f"/api/player/sessions/{p1}")
    assert wait(client, start(client, three), "playing", "failed")["state"] == "playing"


def test_viewers_share_a_connection(client, provider):
    cid = channel("One", (source(), f"{provider.url}/h264/hang", "h264"))
    p1, p2 = start(client, cid), start(client, cid)
    wait(client, p1, "playing"), wait(client, p2, "playing")
    assert len(provider.requests) == 1 and len(client.get("/api/player/sessions").json()) == 2
    client.delete(f"/api/player/sessions/{p1}")
    assert wait(client, p2, "playing") and provider.open == 1
    client.delete(f"/api/player/sessions/{p2}")
    assert idle(provider)


def test_failover_and_reasons(client, provider):
    a = source(limit=3)
    bad = f"{provider.url}/live/alice/s3cret/9.ts"
    cid = channel("One", (a, bad, "h264", {"preference": 1}), (a, f"{provider.url}/h264/hang", "h264"))
    s = wait(client, start(client, cid), "playing", "failed")
    assert s["state"] == "playing" and s["playing"]["stream_name"] == "One 1"
    # one stream asked for: no switch
    first = db.one("SELECT id FROM streams WHERE url=?", (bad,))["id"]
    s = wait(client, start(client, cid, stream_id=first), "playing", "failed")
    assert s["state"] == "failed" and "403" in s["message"]
    assert "s3cret" not in s["message"] and "127.0.0.1" not in s["message"]


def test_dropped_stream_goes_on_in_the_same_playlist(client, provider):
    cid = channel("One", (source(), f"{provider.url}/h264/ends", "h264"))
    pid = start(client, cid)
    s = wait(client, pid, "playing")
    end = time.time() + 20
    while "DISCONTINUITY" not in client.get(s["playlist"]).text or len(provider.requests) < 2:
        assert time.time() < end
        time.sleep(0.1)
    assert provider.most == 1


def test_stalled_stream_is_replaced(client, provider, monkeypatch):
    monkeypatch.setattr(player, "STALL_TIMEOUT", 1.5)
    a = source(limit=2)
    cid = channel("One", (a, f"{provider.url}/h264/hang", "h264"))
    wait(client, start(client, cid), "playing")
    end = time.time() + 15
    while len(provider.requests) < 2:
        assert time.time() < end
        time.sleep(0.1)


def test_conversion_cap(client, provider):
    a = source(limit=5)
    db.set_settings({"player_max_conversions": 1})
    one = channel("One", (a, f"{provider.url}/hevc/hang", "hevc"))
    two = channel("Two", (a, f"{provider.url}/hevc/hang", "hevc"))
    both = channel("Both", (a, f"{provider.url}/hevc/hang", "hevc", {"height": 2160}),
                   (a, f"{provider.url}/h264/hang", "h264", {"height": 720}))
    wait(client, start(client, one), "playing")
    s = wait(client, start(client, two), "playing", "failed")
    assert s["state"] == "failed" and "converted" in s["message"]
    s = wait(client, start(client, both), "playing", "failed")
    assert s["state"] == "playing" and s["playing"]["stream_name"] == "Both 1"


def test_silent_browser_is_dropped(client, provider, monkeypatch):
    monkeypatch.setattr(player, "SESSION_TIMEOUT", 1)
    pid = start(client, channel("One", (source(), f"{provider.url}/h264/hang", "h264")))
    wait(client, pid, "playing")
    time.sleep(2.5)
    assert idle(provider) and client.get(f"/api/player/sessions/{pid}").status_code == 404


def test_app_stop_ends_everything(tmp_path, monkeypatch, provider):
    db.close_thread_connection()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "p.db")
    with TestClient(app) as c:
        pid = start(c, channel("One", (source(), f"{provider.url}/h264/hang", "h264")))
        wait(c, pid, "playing")
        proc_dir = player._sessions[pid].feed.folder
    assert idle(provider) and not proc_dir.exists()
    db.close_thread_connection()


def test_bad_requests(client, provider, tmp_path):
    a = source()
    one, two = (channel(n, (a, f"file://{tmp_path}/p.db", "h264")) for n in ("One", "Two"))
    s = wait(client, start(client, one), "failed")
    assert "not a network stream" in s["message"] and str(tmp_path) not in s["message"]
    for name in ("..%2Fp.db", "x.ts", "live.m3u8.tmp"):
        assert client.get(f"/api/player/sessions/{s['id']}/{name}").status_code == 404
    other = db.one("SELECT id FROM streams WHERE channel_id=?", (two,))["id"]
    assert client.post("/api/player/sessions", json={"channel_id": one, "stream_id": other}).status_code == 404
    assert client.post("/api/player/sessions", json={"channel_id": 999}).status_code == 404
    assert client.post("/api/player/sessions", json={}).status_code == 400
    assert "no stream" in wait(client, start(client, channel("Empty")), "failed")["message"]


def test_view_is_checked(client):
    cid = channel("One")
    assert client.get("/api/player/view").json() == {"layout": 1, "channels": [], "sound": 0, "volume": 1.0}
    v = client.put("/api/player/view", json={"layout": 2, "channels": [cid, 999, cid], "sound": 7, "volume": 3}).json()
    assert v == {"layout": 2, "channels": [{"id": cid, "name": "One"}, None], "sound": 0, "volume": 1.0}
    assert client.put("/api/player/view", json={"layout": 3, "channels": [], "sound": 0, "volume": 1}).status_code == 400
    assert "_player_view" not in client.get("/api/settings").json()


def test_settings_are_checked(client):
    assert client.put("/api/settings", json={"player_convert_height": 1080}).json()["player_convert_height"] == 1080
    for bad in ({"player_convert_height": 9999}, {"player_max_conversions": -1}):
        assert client.put("/api/settings", json=bad).status_code == 400


# ---------------------------------------------------------------- connections shared with stream tests

def test_probe_skips_a_watched_source(client, provider):
    a = source()
    watched = channel("One", (a, f"{provider.url}/h264/hang", "h264"))
    other = channel("Two", (a, f"{provider.url}/h264/x", "h264"))
    pid = start(client, watched)
    wait(client, pid, "playing")
    sid = db.one("SELECT id FROM streams WHERE channel_id=?", (other,))["id"]
    before = db.one("SELECT * FROM streams WHERE id=?", (sid,))
    r = client.post(f"/api/streams/{sid}/test").json()
    assert r["status"] == "unknown" and "skipped" in r["error"]
    assert db.one("SELECT * FROM streams WHERE id=?", (sid,)) == before and provider.most == 1
    client.delete(f"/api/player/sessions/{pid}")
    assert client.post(f"/api/streams/{sid}/test").json()["status"] == "ok"


def test_viewer_waits_for_a_test_and_goes_first():
    sid, order, never = 10_001, [], threading.Event()
    release = threading.Event()

    def running_test():
        with connections.for_test(sid, 1) as ok:
            assert ok
            release.wait(5)
            order.append("test 1")

    def viewer():
        assert connections.take_for_viewer(sid, 1, never)
        order.append("viewer")

    def next_test():
        with connections.for_test(sid, 1) as ok:
            order.append(f"test 2 {ok}")

    threads = []
    for f in (running_test, viewer, next_test):
        threads.append(threading.Thread(target=f))
        threads[-1].start()
        time.sleep(0.1)
    assert order == []
    release.set()
    for t in threads:
        t.join(5)
    assert order == ["test 1", "viewer", "test 2 False"]
    assert connections.take_for_viewer(sid, 1, never) is False
    connections.release_viewer(sid)
    gone = threading.Event()
    gone.set()
    assert connections.take_for_viewer(sid, 1, gone) is False
