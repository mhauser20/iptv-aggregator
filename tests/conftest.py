import gzip
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="iptvagg-test-")
os.environ["DISABLE_JOBS"] = "1"


def xmltv(channels: dict[str, str], gz: bool = False) -> bytes:
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    parts = ['<?xml version="1.0" encoding="UTF-8"?><tv>']
    for cid, name in channels.items():
        parts.append(f'<channel id="{cid}"><display-name>{name}</display-name></channel>')
    for cid in channels:
        for h in range(-30, 30, 2):  # some programmes long past, most in range
            st = now + timedelta(hours=h)
            en = st + timedelta(hours=2)
            parts.append(
                f'<programme start="{st:%Y%m%d%H%M%S} +0000" stop="{en:%Y%m%d%H%M%S} +0000" '
                f'channel="{cid}"><title>{cid} show {h}</title></programme>')
    # very old programme that must be dropped
    parts.append('<programme start="20000101000000 +0000" stop="20000101010000 +0000" channel="cnn.us"><title>old</title></programme>')
    parts.append("</tv>")
    data = "".join(parts).encode()
    return gzip.compress(data) if gz else data


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str = "text/plain", code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlsplit(self.path)
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        base = f"http://127.0.0.1:{self.server.server_port}"
        if u.path == "/a.m3u":
            body = f'''#EXTM3U url-tvg="{base}/a-guide.xml.gz"
#EXTINF:-1 tvg-id="cnn.us" tvg-logo="{base}/cnn.png" group-title="US News",US: CNN HD
{base}/s/hd720.ts
#EXTINF:-1 tvg-id="" group-title="US News",US: Fox News
{base}/s/missing.ts
#EXTINF:-1 tvg-id="bbc1.uk" group-title="UK",UK | BBC One
{base}/s/fhd1080.ts
#EXTINF:-1 group-title="Adult",XXX Channel
{base}/s/hd720.ts?x=1
#EXTINF:-1 tvg-type="movie" group-title="Movies",Some Movie (2020)
{base}/movie/u/p/1.mkv
#EXTINF:-1 group-title="US Sports",US: ESPN 24/7 Replay
{base}/s/hd720.ts?x=2
'''
            return self._send(body.encode(), "audio/x-mpegurl")
        if u.path == "/a-guide.xml.gz":
            return self._send(xmltv({"cnn.us": "CNN", "bbc1.uk": "BBC One"}, gz=True), "application/gzip")
        if u.path == "/extra-guide.xml":
            return self._send(xmltv({"FoxNews.us": "Fox News Channel HD", "ESPN.us": "ESPN"}), "application/xml")
        if u.path == "/player_api.php":
            if qs.get("username") != "u" or qs.get("password") != "p":
                return self._send(json.dumps({"user_info": {"auth": 0}}).encode(), "application/json")
            action = qs.get("action")
            if action is None:
                data = {"user_info": {"auth": 1, "status": "Active"}}
            elif action == "get_live_categories":
                data = [{"category_id": "1", "category_name": "NEWS"}, {"category_id": "2", "category_name": "SPORTS"}]
            elif action == "get_live_streams":
                data = [
                    {"stream_id": 101, "name": "|US| CNN FHD", "epg_channel_id": "CNN.us", "stream_icon": "", "category_id": "1"},
                    {"stream_id": 102, "name": "|US| FOX NEWS", "epg_channel_id": "", "stream_icon": "", "category_id": "1"},
                    {"stream_id": 103, "name": "|US| ESPN", "epg_channel_id": "", "stream_icon": "", "category_id": "2"},
                ]
            else:
                data = []
            return self._send(json.dumps(data).encode(), "application/json")
        if u.path == "/xmltv.php":
            return self._send(xmltv({"CNN.us": "CNN"}), "application/xml")
        if u.path.startswith("/live/u/p/"):
            sid = u.path.rsplit("/", 1)[1].split(".")[0]
            f = {"101": "fhd1080.ts", "102": "hd720.ts", "103": "hd720.ts"}.get(sid)
            return self._send((FIX / f).read_bytes(), "video/mp2t") if f else self._send(b"", code=404)
        if u.path.startswith("/s/"):
            f = FIX / u.path[3:]
            if f.exists():
                return self._send(f.read_bytes(), "video/mp2t")
            return self._send(b"nope", code=404)
        self._send(b"not found", code=404)


@pytest.fixture(scope="session")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(autouse=True)
def own_connections(monkeypatch):
    """The server's worker threads outlive a test, and would keep its database open for the next one."""
    from app import db
    monkeypatch.setattr(db, "_local", threading.local())
