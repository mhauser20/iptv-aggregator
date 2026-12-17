"""AI chat with tools, against a fake OpenAI-compatible server that calls tools."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import db, jobs
from app.main import app
from tests.test_ai import _wipe

REQS: list[dict] = []


def _call(name, args, i=0):
    return {"id": f"c{len(REQS)}_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class FakeToolLLM(BaseHTTPRequestHandler):
    """Round 1: search. Round 2: act on what it found. Round 3: answer."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        REQS.append(body)
        msgs = body["messages"]
        user = next(m["content"] for m in reversed(msgs) if m["role"] == "user")
        tool_msgs = []
        for m in reversed(msgs):
            if m["role"] != "tool":
                break
            tool_msgs.insert(0, json.loads(m["content"]))
        last = msgs[-1]["role"]
        if last == "user":
            msg = {"role": "assistant", "content": None, "tool_calls": [_call("search_channels", {"query": ""})]}
        elif last == "tool" and "channels" in tool_msgs[0]:
            chans = tool_msgs[0]["channels"]
            ids = [c["id"] for c in chans]
            if "too many" in user:
                calls = [_call("set_enabled", {"channel_ids": ids, "enabled": False})]
            else:
                calls = [_call("set_enabled", {"channel_ids": [ids[0]], "enabled": False}, 0),
                         _call("rename_channel", {"channel_id": ids[1], "name": "Renamed By AI"}, 1),
                         _call("set_group", {"channel_ids": [ids[1]], "group": "AI Group"}, 2),
                         _call("suggest_merge", {"channel_ids": ids[:2], "reason": "same channel"}, 3)]
            msg = {"role": "assistant", "content": "", "tool_calls": calls}
        else:
            msg = {"role": "assistant", "content": "Done: " + json.dumps(tool_msgs)}
        out = json.dumps({"choices": [{"message": msg}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def clean():
    _wipe()
    db.run("DELETE FROM ai_chat")
    db.run("DELETE FROM ai_changes")
    yield
    _wipe()
    db.run("DELETE FROM ai_chat")
    db.run("DELETE FROM ai_changes")


@pytest.fixture
def llm():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeToolLLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_chat_acts_and_undoes(server, llm, clean):
    REQS.clear()
    with TestClient(app) as client:
        assert client.post("/api/ai/chat", json={"message": "hi"}).status_code == 400  # AI off
        client.put("/api/settings", json={"ai_provider": "openai", "ai_base_url": llm, "ai_model": "fake"})
        sid = client.post("/api/sources", json={"name": "A", "type": "m3u", "url": f"{server}/a.m3u"}).json()["id"]
        assert jobs.refresh_source(sid)["ok"]
        jobs.rebuild_outputs()
        before = {c["id"]: c for c in db.q("SELECT * FROM channels")}

        r = client.post("/api/ai/chat", json={"message": "tidy up please"}).json()
        assert r["error"] is None and r["reply"].startswith("Done")
        assert r["changed"] == 2 and r["can_undo"] is True
        assert {t["function"]["name"] for t in REQS[0]["tools"]} >= {"search_channels", "set_enabled", "suggest_merge"}
        # the search result the model saw has no stream links
        assert server not in json.dumps(REQS[1]["messages"])

        ids = sorted(before)
        hid = db.one("SELECT id FROM channels WHERE enabled=0")["id"]
        ren = db.one("SELECT * FROM channels WHERE name='Renamed By AI'")
        assert ren["group_title"] == "AI Group" and ren["name_override"] == 1 and ren["group_override"] == 1
        # merge only suggested, not done
        assert len(db.q("SELECT id FROM channels")) == len(ids)
        sug = db.q("SELECT * FROM ai_suggestions WHERE status='pending' AND action='merge'")
        assert len(sug) == 1

        # history survives (stored in SQLite) and lists the changes
        h = client.get("/api/ai/chat").json()
        assert [m["role"] for m in h["display"]] == ["user", "assistant"]
        assert any("Renamed" in c for c in h["display"][1]["changes"])

        # changes survive a rebuild like manual edits
        jobs.rebuild_outputs()
        assert db.one("SELECT name FROM channels WHERE id=?", (ren["id"],))["name"] == "Renamed By AI"

        u = client.post("/api/ai/chat/undo").json()
        assert u["undone"] == 3 and u["can_undo"] is False
        assert db.one("SELECT enabled FROM channels WHERE id=?", (hid,))["enabled"] == before[hid]["enabled"]
        back = db.one("SELECT * FROM channels WHERE id=?", (ren["id"],))
        old = before[ren["id"]]
        assert (back["name"], back["name_override"], back["group_title"], back["group_override"]) == \
            (old["name"], old["name_override"], old["group_title"], old["group_override"])
        assert client.get("/api/ai/chat").json()["display"][1]["undone"] is True

        # change limit: the write is refused and the model is told
        client.put("/api/settings", json={"ai_chat_max_changes": 1})
        r = client.post("/api/ai/chat", json={"message": "hide too many"}).json()
        assert r["changed"] == 0 and "change limit" in r["reply"]
        assert db.one("SELECT COUNT(*) AS n FROM channels WHERE enabled=0")["n"] == 0

        # a dead server: error shown, conversation stays valid
        client.put("/api/settings", json={"ai_base_url": "http://127.0.0.1:9/v1"})
        r = client.post("/api/ai/chat", json={"message": "again"}).json()
        assert r["error"] and "can't reach" in r["error"]
        client.put("/api/settings", json={"ai_base_url": llm})
        n_before = len(REQS)
        client.post("/api/ai/chat", json={"message": "tidy up please"})
        convo = REQS[n_before]["messages"]
        assert [m["content"] for m in convo if m["role"] == "user"] == ["tidy up please", "hide too many", "tidy up please"]

        assert client.delete("/api/ai/chat").json()["ok"]
        assert client.get("/api/ai/chat").json()["display"] == []
