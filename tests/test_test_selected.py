"""Test selected channels from the Channels tab: only their streams are probed."""
from fastapi.testclient import TestClient

from app import db, jobs, probe
from app.main import app


def test_test_selected_channels(server, monkeypatch):
    probed = []

    def fake_ffprobe(url, headers, timeout):
        probed.append(url)
        return {"status": "ok", "width": 1920, "height": 1080, "fps": 50.0, "vcodec": "h264",
                "acodec": "aac", "bitrate": None, "error": None}

    monkeypatch.setattr(probe, "ffprobe", fake_ffprobe)
    with TestClient(app) as client:
        sid = client.post("/api/sources", json={"name": "A", "type": "m3u", "url": f"{server}/a.m3u"}).json()["id"]
        assert jobs.refresh_source(sid)["ok"]
        jobs.rebuild_outputs()
        chans = client.get("/api/channels?size=500").json()["items"]
        picked = chans[:2]
        ids = [c["id"] for c in picked]

        assert client.post("/api/channels/test", json={"ids": []}).status_code == 400
        r = client.post("/api/channels/test", json={"ids": ids}).json()
        want = sum(c["stream_count"] for c in picked)
        assert r["queued"] and r["channels"] == 2 and r["streams"] == want
        # the same selection is not queued twice while waiting
        assert client.post("/api/channels/test", json={"ids": ids[::-1]}).json()["queued"] is False

        # jobs thread is disabled in tests: run the job inline
        jobs.test_channels(tuple(sorted(ids)))
        assert len(probed) == want
        tested = {r["channel_id"] for r in db.q("SELECT channel_id FROM streams WHERE status='ok'")}
        assert tested == set(ids)
        after = {c["id"]: c for c in client.get("/api/channels?size=500").json()["items"]}
        assert all(after[i]["best_height"] == 1080 for i in ids)
