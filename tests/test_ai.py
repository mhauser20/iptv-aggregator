"""AI suggestions with a fake OpenAI-compatible server (no real model or key needed)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import ai, db, jobs
from app.main import app

SEEN: list[dict] = []


class FakeLLM(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        rows = [line.split("\t") for line in body["messages"][1]["content"].splitlines() if line[:1].isdigit()]
        by_name = {r[1]: int(r[0]) for r in rows}
        groups = {int(r[0]): r[2] for r in rows}
        cnn = [i for n, i in by_name.items() if "CNN" in n]
        espn = next((i for n, i in by_name.items() if "CNN" not in n), None)
        sugg = [] if not (cnn and espn) else [
            {"action": "hide", "channel_ids": [espn], "value": "", "reason": "24/7 replay loop"},
            {"action": "rename", "channel_ids": [cnn[0]], "value": "CNN News", "reason": "clean name"},
            {"action": "group", "channel_ids": [cnn[0]], "value": "News", "reason": "news channel"},
            {"action": "merge", "channel_ids": [cnn[0]], "value": "", "reason": "only one id: invalid"},
            {"action": "hide", "channel_ids": [999999], "value": "", "reason": "not in batch: invalid"},
            {"action": "group", "channel_ids": [espn], "value": groups[espn], "reason": "already there: no-op"},
            {"action": "explode", "channel_ids": [espn], "value": "", "reason": "unknown action"},
        ]
        # small local models wrap JSON in prose; the parser must cope
        content = "Sure! Here you go:\n" + json.dumps({"suggestions": sugg}) + "\nHope that helps."
        out = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def _wipe():
    db.init()
    with db.transaction() as conn:
        for t in ("ai_suggestions", "channel_epg", "streams", "channel_keys", "channels", "groups",
                  "epg_channels", "epg_sources", "sources", "name_filters", "settings"):
            conn.execute(f"DELETE FROM {t}")


@pytest.fixture
def clean():
    """Own database state, and leave none behind for the other tests sharing the file."""
    _wipe()
    yield
    _wipe()


@pytest.fixture
def llm():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_validate_rules():
    raw = [
        {"action": "merge", "channel_ids": [1, 2], "reason": "same"},
        {"action": "merge", "channel_ids": [1, 1], "reason": "dupe ids -> one id"},
        {"action": "group", "channel_ids": [1, 2], "value": "News"},  # split into one row each
        {"action": "rename", "channel_ids": [1, 2], "value": "X"},  # rename needs exactly one
        {"action": "rename", "channel_ids": [3], "value": ""},  # needs a value
        {"action": "hide", "channel_ids": ["x"]},
        {"action": "hide", "channel_ids": [4]},  # not in batch
    ]
    kept, skipped = ai.validate(raw, {1, 2, 3})
    assert [(k["action"], k["channel_ids"]) for k in kept] == [("merge", [1, 2]), ("group", [1]), ("group", [2])]
    assert skipped == 5


def test_ai_suggestions_flow(server, llm, clean):
    SEEN.clear()
    with TestClient(app) as client:
        # off: refused with a pointer to Settings
        client.put("/api/settings", json={"ai_provider": ""})
        r = client.post("/api/ai/suggest", json={})
        assert r.status_code == 400 and "Settings" in r.json()["detail"]

        # key is write-only
        s = client.put("/api/settings", json={"ai_provider": "openai", "ai_base_url": llm,
                                              "ai_model": "fake-model", "ai_api_key": "sk-secret"}).json()
        assert s["ai_api_key"] == "" and s["ai_api_key_set"] is True
        assert "sk-secret" not in json.dumps(client.get("/api/settings").json())
        client.put("/api/settings", json={"ai_api_key": ""})  # empty keeps it
        assert db.setting("ai_api_key") == "sk-secret"

        assert client.post("/api/ai/test").json()["ok"] is True

        sid = client.post("/api/sources", json={"name": "AI", "type": "m3u", "url": f"{server}/a.m3u"}).json()["id"]
        assert jobs.refresh_source(sid)["ok"]
        jobs.rebuild_outputs()

        assert client.post("/api/ai/suggest", json={"instruction": "hide replays"}).json()["queued"]
        jobs.ai_suggest("hide replays")  # jobs thread is off in tests: run inline
        sent = SEEN[-1]
        assert sent["path"] == "/v1/chat/completions" and sent["auth"] == "Bearer sk-secret"
        prompt = sent["body"]["messages"][1]["content"]
        assert "hide replays" in prompt
        assert server not in prompt and "http" not in prompt  # no stream links leave the box

        items = client.get("/api/ai/suggestions").json()["items"]
        assert sorted(i["action"] for i in items) == ["group", "hide", "rename"]
        by = {i["action"]: i for i in items}
        before = db.one("SELECT COUNT(*) AS n FROM channels WHERE enabled=0")["n"]

        # nothing changed yet
        assert db.one("SELECT COUNT(*) AS n FROM channels WHERE enabled=0")["n"] == before
        r = client.post("/api/ai/suggestions/apply", json={"ids": [by["hide"]["id"], by["rename"]["id"]]}).json()
        assert r == {"applied": 2, "stale": 0}
        hid, ren = by["hide"]["channel_ids"][0], by["rename"]["channel_ids"][0]
        assert db.one("SELECT enabled FROM channels WHERE id=?", (hid,))["enabled"] == 0
        assert client.post("/api/ai/suggestions/dismiss", json={"ids": [by["group"]["id"]]}).json()["dismissed"] == 1
        assert client.get("/api/ai/suggestions").json()["items"] == []

        # applied edits survive a rebuild (same path as manual edits)
        jobs.rebuild_outputs()
        ch = db.one("SELECT name, enabled FROM channels WHERE id=?", (ren,))
        assert ch["name"] == "CNN News"
        assert db.one("SELECT enabled FROM channels WHERE id=?", (hid,))["enabled"] == 0

        client.put("/api/settings", json={"ai_provider": "", "ai_api_key": "clear"})
        assert db.setting("ai_api_key") == ""


def test_merge_and_stale(server, clean):
    with TestClient(app) as client:
        sid = client.post("/api/sources", json={"name": "AI", "type": "m3u", "url": f"{server}/a.m3u"}).json()["id"]
    assert jobs.refresh_source(sid)["ok"]
    jobs.rebuild_outputs()
    a, b = [r["id"] for r in db.q("SELECT id FROM channels ORDER BY id LIMIT 2")]
    db.run("INSERT INTO ai_suggestions(action, channel_ids) VALUES('merge', ?)", (json.dumps([a, b]),))
    db.run("INSERT INTO ai_suggestions(action, channel_ids) VALUES('hide', ?)", (json.dumps([b]),))
    first, second = [r["id"] for r in db.q("SELECT id FROM ai_suggestions ORDER BY id")]
    assert ai.apply([first]) == {"applied": 1, "stale": 0}
    assert db.one("SELECT id FROM channels WHERE id=?", (b,)) is None
    # b is gone now, so the hide is stale and nothing changes
    assert ai.apply([second]) == {"applied": 0, "stale": 1}
