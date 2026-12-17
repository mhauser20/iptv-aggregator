"""Merging channels that match the same guide channel (openspec change merge-by-guide)."""
import json
import sqlite3

import pytest

from app import config, db, epg, merge


@pytest.fixture
def fresh_db():
    db.init()
    with db.transaction() as conn:
        for t in ("streams", "channel_keys", "channels", "groups", "epg_channels",
                  "epg_sources", "sources", "name_filters", "settings"):
            conn.execute(f"DELETE FROM {t}")
    yield


def _seed(streams: list[tuple[str, str]], guide: dict[str, list[str]], **settings):
    """streams: (name, tvg_id); guide: xml_id -> display names."""
    db.set_settings(settings)
    src = db.run("INSERT INTO sources(name, type, url) VALUES('P', 'm3u', 'http://x')").lastrowid
    for i, (name, tvg) in enumerate(streams):
        db.run("INSERT INTO streams(source_id, ext_id, name, tvg_id, url) VALUES(?,?,?,?,?)",
               (src, str(i), name, tvg, f"http://x/{i}"))
    g = db.run("INSERT INTO epg_sources(name, url) VALUES('G', 'http://g')").lastrowid
    for xml_id, names in guide.items():
        db.run("INSERT INTO epg_channels(epg_source_id, xml_id, display_names) VALUES(?,?,?)",
               (g, xml_id, json.dumps(names)))


def _rebuild() -> dict:
    merge.rebuild_channels()
    epg.auto_match()
    return merge.merge_by_guide()


def _channels() -> dict[str, dict]:
    """channel name -> {id, streams: [stream names], enabled}"""
    out = {}
    for c in db.q("SELECT id, name, enabled FROM channels WHERE id IN "
                  "(SELECT channel_id FROM streams WHERE channel_id IS NOT NULL)"):
        names = sorted(s["name"] for s in db.q("SELECT name FROM streams WHERE channel_id=?", (c["id"],)))
        out[c["name"]] = {"id": c["id"], "streams": names, "enabled": c["enabled"]}
    return out


def test_migration_adds_epg_match(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE channels (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    conn.execute("INSERT INTO channels(name) VALUES('CNN')")
    conn.commit()
    conn.close()
    db.close_thread_connection()
    monkeypatch.setattr(config, "DB_PATH", path)
    try:
        db.init()
        db.init()  # idempotent
        assert db.q("SELECT name, epg_match FROM channels") == [{"name": "CNN", "epg_match": None}]
    finally:
        db.close_thread_connection()


def test_match_method_recorded(fresh_db):
    _seed([("CNN", "cnn.us"), ("Fox News", ""), ("Sky News TV", "")],
          {"cnn.us": ["CNN"], "fox.us": ["Fox News"], "sky.uk": ["Sky News Channel"]},
          merge_by_epg=False)
    _rebuild()
    got = {c["name"]: c["epg_match"] for c in db.q("SELECT name, epg_match FROM channels")}
    assert got == {"CNN": "tvg", "Fox News": "name", "Sky News TV": "loose"}


def test_different_names_same_guide_merge(fresh_db):
    _seed([("Fox News", ""), ("US: FNC HD", ""), ("CNN", "")],
          {"foxnews.us": ["Fox News Channel", "Fox News", "FNC"], "cnn.us": ["CNN"]})
    assert _rebuild() == {"merged": 1}
    ch = _channels()
    assert len(ch) == 2
    fox = next(c for c in ch.values() if "Fox News" in c["streams"])
    assert fox["streams"] == ["Fox News", "US: FNC HD"]


def test_merge_is_stable_and_split_sticks(fresh_db):
    _seed([("Fox News", ""), ("FNC", "")], {"foxnews.us": ["Fox News", "FNC"]})
    _rebuild()
    (first,) = _channels().values()
    assert _rebuild() == {"merged": 0}
    (again,) = _channels().values()
    assert again["id"] == first["id"] and len(again["streams"]) == 2

    sid = db.one("SELECT id FROM streams WHERE name='FNC'")["id"]
    merge.detach_stream(sid)
    _rebuild()
    _rebuild()
    assert sorted(len(c["streams"]) for c in _channels().values()) == [1, 1]


def test_setting_off(fresh_db):
    _seed([("Fox News", ""), ("FNC", "")], {"foxnews.us": ["Fox News", "FNC"]}, merge_by_epg=False)
    assert _rebuild() == {"merged": 0}
    assert len(_channels()) == 2


def test_loose_match_does_not_merge(fresh_db):
    _seed([("Fox News TV", ""), ("Fox News Network", "")], {"foxnews.us": ["Fox News Channel"]})
    _rebuild()
    assert {c["epg_match"] for c in db.q("SELECT epg_match FROM channels")} == {"loose"}
    assert len(_channels()) == 2


def test_manual_guide_choice_merges(fresh_db):
    _seed([("CNN", "cnn.us"), ("Cable News", "")], {"cnn.us": ["CNN"]})
    _rebuild()
    ch = _channels()
    assert len(ch) == 2
    src = db.one("SELECT id FROM epg_sources")["id"]
    db.run("UPDATE channels SET epg_source_id=?, epg_channel_id='cnn.us', epg_manual=1 WHERE id=?",
           (src, ch["Cable News"]["id"]))
    assert _rebuild() == {"merged": 1}
    (only,) = _channels().values()
    assert only["streams"] == ["CNN", "Cable News"]


@pytest.mark.parametrize("names", [("Channel 4", "Channel 4 +1"), ("ESPN", "ESPN West")])
def test_feeds_stay_apart(fresh_db, names):
    main, variant = names
    _seed([(main, ""), (variant, "g.1")], {"g.1": [main]}, merge_by_tvg_id=True)
    _rebuild()
    assert {c["epg_match"] for c in db.q("SELECT epg_match FROM channels")} == {"name", "tvg"}
    assert len(_channels()) == 2


def test_enabled_channel_survives(fresh_db):
    _seed([("Fox News", ""), ("FNC", "")], {"foxnews.us": ["Fox News", "FNC"]}, merge_by_epg=False)
    _rebuild()
    ch = _channels()
    db.run("UPDATE channels SET enabled=0 WHERE id=?", (min(c["id"] for c in ch.values()),))
    db.set_settings({"merge_by_epg": True})
    assert _rebuild() == {"merged": 1}
    (only,) = _channels().values()
    assert only["enabled"] == 1 and only["id"] == max(c["id"] for c in ch.values())
