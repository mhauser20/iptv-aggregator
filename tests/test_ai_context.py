"""Small local models: requests are sized to the model's context window, which is learned
from the server's "too long" error when it isn't set."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import ai, ai_chat, db, jobs
from app.main import app
from tests.test_ai import _wipe

LIMIT = 1400  # the fake model's context window, in the same rough tokens the app estimates
SEEN_IDS: list[int] = []
STATS = {"ok": 0, "rejected": 0}


class SmallModel(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        size = len(json.dumps(body["messages"])) // 3
        if size > LIMIT:
            STATS["rejected"] += 1
            out = json.dumps({"error": {"message": f"request ({size} tokens) exceeds the available context size "
                                                   f"({LIMIT} tokens), try increasing it",
                                        "type": "invalid_request_error"}}).encode()
            code = 400
        else:
            STATS["ok"] += 1
            user = body["messages"][-1]["content"]
            SEEN_IDS.extend(int(line.split("\t")[0]) for line in user.splitlines() if line[:1].isdigit())
            out = json.dumps({"choices": [{"message": {"role": "assistant",
                                                       "content": '{"suggestions": []}'}}]}).encode()
            code = 200
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def clean():
    _wipe()
    yield
    _wipe()


@pytest.fixture
def small_llm():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), SmallModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_context_limit_from_error():
    f = ai.context_limit_from_error
    assert f('{"error":{"message":"request (7528 tokens) exceeds the available context size (4096 tokens), '
             'try increasing it"}}') == 4096
    assert f("This model's maximum context length is 8192 tokens. However, your messages resulted in 9001 tokens") == 8192
    assert f("Trying to keep the first 7528 tokens when context the overflows. However, the model is loaded "
             "with context length of only 4096 tokens") == 4096
    assert f("prompt is too long") == 0
    assert f("model not found") is None


def test_suggestions_split_to_fit(server, small_llm, clean):
    SEEN_IDS.clear()
    STATS.update(ok=0, rejected=0)
    with TestClient(app) as client:
        client.put("/api/settings", json={"ai_provider": "openai", "ai_base_url": small_llm, "ai_model": "tiny"})
        assert db.setting("ai_context_tokens") == 0
        sid = client.post("/api/sources", json={"name": "A", "type": "m3u", "url": f"{server}/a.m3u"}).json()["id"]
        assert jobs.refresh_source(sid)["ok"]
        sid2 = client.post("/api/sources", json={"name": "B", "type": "xtream", "url": server,
                                                 "username": "u", "password": "p"}).json()["id"]
        assert jobs.refresh_source(sid2)["ok"]
        jobs.rebuild_outputs()
        # long names so the first, unsized request is too big for the tiny model
        for c in db.q("SELECT id, name FROM channels"):
            db.run("UPDATE channels SET name=? WHERE id=?", (c["name"] + " " + "x" * 900, c["id"]))
        want = {c["id"] for c in ai._channels()}

        res = ai.generate("")
        assert STATS["rejected"] >= 1 and STATS["ok"] >= 2
        assert set(SEEN_IDS) == want  # every channel was still asked about
        assert db.setting("ai_context_tokens") == LIMIT  # learned and kept (survives restarts)
        assert res["context_tokens"] == LIMIT

        # next run is sized up front: no rejections
        STATS.update(ok=0, rejected=0)
        ai.generate("")
        assert STATS["rejected"] == 0

        # the learned size shows in Settings; saving the form unchanged keeps it
        st = client.get("/api/settings").json()
        assert st["ai_context_tokens"] == LIMIT
        client.put("/api/settings", json={k: st[k] for k in ("ai_provider", "ai_model", "ai_base_url",
                                                              "ai_context_tokens")})
        assert ai.context_tokens() == LIMIT
        # another model starts unknown again
        client.put("/api/settings", json={"ai_model": "bigger", "ai_context_tokens": LIMIT})
        assert ai.context_tokens() == 0


def test_chat_history_fits_window(clean):
    db.set_settings({"ai_context_tokens": 3000})
    prior = []
    for i in range(20):
        prior += [{"role": "user", "content": f"question {i} " + "y" * 600},
                  {"role": "assistant", "content": f"answer {i} " + "z" * 600}]
    cur = [{"role": "user", "content": "latest"}]
    sent = ai_chat._fit(prior, cur)
    assert sent[-1]["content"] == "latest" and len(sent) < len(prior) + 1
    assert sent[0]["role"] == "user" and sent[0]["content"].startswith("question")  # whole turns only
    budget = 3000 - ai_chat._fixed_tokens() - ai.output_tokens(4096)
    assert ai.est_tokens(json.dumps(sent)) <= budget
    assert 10 <= ai_chat._row_cap() < 200
    db.set_settings({"ai_context_tokens": 0})
    assert ai_chat._fit(prior, cur) == prior + cur and ai_chat._row_cap() == 200
