"""Dragging guide sources on the Guide tab stores their order as priorities."""
from fastapi.testclient import TestClient

from app import config, db, jobs


def test_order_sets_priorities_and_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "EPG_CACHE_DIR", tmp_path / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    queued = []
    monkeypatch.setattr(jobs, "enqueue", lambda name, *a: queued.append(name) or True)
    db.close_thread_connection()
    from app.main import app
    with TestClient(app) as c:
        ids = [c.post("/api/epg-sources", json={"name": n, "url": f"file:///{n}", "priority": p}).json()["id"]
               for n, p in (("A", 5), ("B", 3), ("C", 0))]
        queued.clear()
        # drag C to the top, A to the bottom
        assert c.put("/api/epg-sources/order", json={"ids": [ids[2], ids[1], ids[0]]}).json() == {"ok": True}
        assert "rebuild" in queued
        assert [(e["name"], e["priority"]) for e in c.get("/api/epg-sources").json()] == \
            [("C", 3), ("B", 2), ("A", 1)]
        # the single-guide priority input still works
        assert c.put(f"/api/epg-sources/{ids[0]}", json={"priority": 9}).json() == {"ok": True}
    db.close_thread_connection()
    with TestClient(app) as c:  # restart
        assert [e["name"] for e in c.get("/api/epg-sources").json()] == ["A", "C", "B"]
    db.close_thread_connection()
