"""Public guide catalogs (Open-EPG, EPGenius) on the EPG tab."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import config, db, jobs, public_epg

GUIDES_PAGE = b"""<html><body>
<a href="https://www.open-epg.com/files/unitedkingdom.xml.gz">United Kingdom</a>
<a href="/files/unitedstates.xml.gz">USA</a> <a href="/files/unitedstates.xml">plain</a>
<a href="https://www.open-epg.com/files/uae.xml.gz">UAE</a>
<a href="https://www.open-epg.com/files/atlantis.xml.gz">new one</a>
</body></html>"""

PLAYLISTS = [
    {"id": 6, "owner": "GanjaRelease", "service_name": "Strong 8k", "countries": "US, UK",
     "main_categories": "Sports", "github_epg_url": "https://example.org/epg6.xml.gz"},
    {"id": 9, "owner": "GanjaRelease", "service_name": "Trex", "countries": ["CA"]},
    {"owner": "no id, skipped"},
]


REPO = [{"name": ".github", "type": "dir"}, {"name": "epg6.xml.gz", "type": "file"},
        {"name": "epg59.xml.gz", "type": "file"}, {"name": "README.md", "type": "file"}]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/guides.php":
            body, ctype = GUIDES_PAGE, "text/html"
        elif self.path == "/playlists":
            body, ctype = json.dumps(PLAYLISTS).encode(), "application/json"
        elif self.path == "/repo":
            body, ctype = json.dumps(REPO).encode(), "application/json"
        else:
            self.send_response(503)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def site():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def client(site, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "EPG_CACHE_DIR", tmp_path / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(public_epg, "OPEN_EPG_PAGE", f"{site}/guides.php")
    monkeypatch.setattr(public_epg, "EPGENIUS_API", f"{site}/playlists")
    monkeypatch.setattr(public_epg, "EPGENIUS_REPO_LIST", f"{site}/repo")
    queued = []
    monkeypatch.setattr(jobs, "enqueue", lambda name, *a: queued.append((name, *a)) or True)
    public_epg.clear_cache()
    db.close_thread_connection()
    from app.main import app
    with TestClient(app) as c:
        c.queued = queued
        yield c
    db.close_thread_connection()
    public_epg.clear_cache()


def test_open_epg_catalog_from_page(client):
    r = client.get("/api/public-epg/open-epg").json()
    assert r["error"] is None
    by_id = {e["id"]: e for e in r["entries"]}
    assert set(by_id) == {"unitedkingdom", "unitedstates", "uae", "atlantis"}
    assert by_id["unitedkingdom"]["name"] == "United Kingdom"
    assert by_id["uae"]["name"] == "UAE"
    assert by_id["atlantis"]["name"] == "Atlantis"
    assert by_id["unitedstates"]["url"] == "https://www.open-epg.com/files/unitedstates.xml.gz"
    assert not any(e["added"] for e in r["entries"])


def test_open_epg_falls_back_when_site_down(client, site, monkeypatch):
    monkeypatch.setattr(public_epg, "OPEN_EPG_PAGE", f"{site}/down")
    r = client.get("/api/public-epg/open-epg").json()
    assert "built-in" in r["error"]
    assert len(r["entries"]) == len(public_epg.OPEN_EPG_COUNTRIES) >= 100
    urls = {e["url"] for e in r["entries"]}
    assert "https://www.open-epg.com/files/southafrica.xml.gz" in urls
    assert "https://www.open-epg.com/files/unitedkingdom.xml.gz" in urls


def test_add_guides_once(client):
    r = client.post("/api/public-epg/open-epg", json={"ids": ["unitedkingdom", "uae"], "priority": 3})
    assert r.json()["added"] == 2
    rows = db.q("SELECT name, url, priority, refresh_hours FROM epg_sources ORDER BY name DESC")
    assert rows[0] == {"name": "Open-EPG: United Kingdom",
                       "url": "https://www.open-epg.com/files/unitedkingdom.xml.gz",
                       "priority": 3, "refresh_hours": 24}
    assert [q[0] for q in client.queued].count("refresh_epg") == 2
    # shown as added, and adding again creates nothing
    entries = client.get("/api/public-epg/open-epg").json()["entries"]
    assert {e["id"] for e in entries if e["added"]} == {"unitedkingdom", "uae"}
    assert client.post("/api/public-epg/open-epg", json={"ids": ["uae", "nope"]}).json()["added"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM epg_sources")["n"] == 2


def test_epgenius_catalog(client):
    r = client.get("/api/public-epg/epgenius").json()
    assert r["error"] is None
    assert [e["id"] for e in r["entries"]] == ["6", "9"]
    six, nine = r["entries"]
    assert six["url"] == "https://example.org/epg6.xml.gz"
    assert six["name"] == "Guide 6 · Strong 8k · GanjaRelease"
    assert six["detail"] == "US, UK · Sports"
    assert nine["url"].endswith("/epg9.xml.gz")  # no github_epg_url: fall back to the repo pattern
    assert client.post("/api/public-epg/epgenius", json={"ids": ["9"]}).json()["added"] == 1
    assert db.one("SELECT refresh_hours FROM epg_sources")["refresh_hours"] == 12


def test_epgenius_api_gone_uses_github_repo(client, site, monkeypatch):
    monkeypatch.setattr(public_epg, "EPGENIUS_API", f"{site}/down")  # the site's API answered 404 for mike
    r = client.get("/api/public-epg/epgenius").json()
    assert r["error"] is None
    assert [(e["id"], e["name"]) for e in r["entries"]] == [
        ("6", "Guide 6 · Strong 8k · GanjaRelease"), ("59", "Guide 59")]
    assert r["entries"][1]["url"] == \
        "https://github.com/ferteque/Curated-M3U-Repository/raw/refs/heads/main/epg59.xml.gz"


def test_epgenius_all_down_uses_builtin_and_unknown_catalog(client, site, monkeypatch):
    monkeypatch.setattr(public_epg, "EPGENIUS_API", f"{site}/down")
    monkeypatch.setattr(public_epg, "EPGENIUS_REPO_LIST", f"{site}/down")
    r = client.get("/api/public-epg/epgenius").json()
    assert "built-in" in r["error"]
    assert len(r["entries"]) == len(public_epg.EPGENIUS_KNOWN)
    assert client.get("/api/public-epg/nope").status_code == 404
    assert [c["key"] for c in client.get("/api/public-epg").json()] == ["open-epg", "epgenius"]
