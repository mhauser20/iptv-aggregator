"""Ranked guide matches per channel and gap filling in the merged guide."""
import gzip
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from lxml import etree

from app import config, db, epg, jobs


def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "EPG_CACHE_DIR", tmp_path / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    db.close_thread_connection()
    db.init()


def test_old_single_match_migrates_to_rank_0(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    conn = db.connect()
    conn.execute("INSERT INTO epg_sources(id, name, url) VALUES(1, 'g', 'file:///x')")
    conn.execute("INSERT INTO channels(id, name, epg_source_id, epg_channel_id, epg_manual) "
                 "VALUES(7, 'CNN', 1, 'cnn.us', 1)")
    conn.execute("DELETE FROM channel_epg")  # as an old database would be
    db.init()
    rows = db.q("SELECT * FROM channel_epg")
    assert rows == [{"channel_id": 7, "rank": 0, "epg_source_id": 1, "xml_id": "cnn.us", "how": None}]

    # list edits keep the mirrored columns in sync with rank 0
    conn.execute("INSERT INTO epg_sources(id, name, url) VALUES(2, 'h', 'file:///y')")
    db.set_channel_guides(conn, 7, [(2, "CNN.h", "name"), (1, "cnn.us", "tvg")])
    ch = db.one("SELECT epg_source_id, epg_channel_id, epg_match FROM channels WHERE id=7")
    assert ch == {"epg_source_id": 2, "epg_channel_id": "CNN.h", "epg_match": "name"}
    db.close_thread_connection()


NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)


def _t(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).strftime("%Y%m%d%H%M%S +0000")


def _guide(src_id: int, channel: str, slots: list[tuple[float, float, str]], gz: bool = False) -> None:
    """Write a cached guide file for one guide channel: slots are (start h, stop h, title)."""
    config.EPG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    body = ['<?xml version="1.0"?><tv>', f'<channel id="{channel}"><display-name>{channel}</display-name></channel>']
    for a, b, title in slots:
        body.append(f'<programme start="{_t(a)}" stop="{_t(b)}" channel="{channel}"><title>{title}</title></programme>')
    body.append("</tv>")
    data = "".join(body).encode()
    epg.cache_path(src_id).write_bytes(gzip.compress(data) if gz else data)


def _setup_two_guides():
    conn = db.connect()
    conn.execute("INSERT INTO epg_sources(id, name, url, priority) VALUES(1, 'A', 'file:///a', 5)")
    conn.execute("INSERT INTO epg_sources(id, name, url, priority) VALUES(2, 'B', 'file:///b', 0)")
    conn.execute("INSERT INTO channels(id, name) VALUES(1, 'CNN')")
    db.set_channel_guides(conn, 1, [(1, "cnn.a", "tvg"), (2, "cnn.b", "name")])
    return [{"id": 1, "tvg_id": "cnn.out", "name": "CNN", "logo": ""}]


def _titles(path) -> list[tuple[str, str]]:
    root = etree.fromstring(path.read_bytes())
    return [(p.get("start")[:10], p.findtext("title")) for p in root.findall("programme")]


def test_auto_match_ranks_provider_guide_first(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    conn = db.connect()
    conn.execute("INSERT INTO sources(id, name, type, url) VALUES(1, 'P', 'm3u', 'http://x')")
    conn.execute("INSERT INTO channels(id, name) VALUES(1, 'CNN')")
    conn.execute("INSERT INTO streams(source_id, ext_id, name, tvg_id, url, channel_id) "
                 "VALUES(1, 'a', 'CNN', 'cnn.us', 'http://x/1', 1)")
    # the extra guide has higher priority, but the provider's own guide matched by tvg-id wins
    conn.execute("INSERT INTO epg_sources(id, name, url, priority) VALUES(1, 'extra', 'file:///e', 10)")
    conn.execute("INSERT INTO epg_sources(id, name, url, priority, origin_source_id) "
                 "VALUES(2, 'provider', 'file:///p', 0, 1)")
    conn.execute("INSERT INTO epg_sources(id, name, url, priority) VALUES(3, 'loose', 'file:///l', 20)")
    conn.execute("INSERT INTO epg_channels VALUES(1, 'CNN.extra', ?, '')", (json.dumps(["CNN"]),))
    conn.execute("INSERT INTO epg_channels VALUES(2, 'cnn.us', ?, '')", (json.dumps(["CNN"]),))
    conn.execute("INSERT INTO epg_channels VALUES(3, 'cnn.tv', ?, '')", (json.dumps(["CNN TV"]),))
    epg.auto_match()
    rows = db.q("SELECT rank, epg_source_id, xml_id, how FROM channel_epg ORDER BY rank")
    assert [(r["epg_source_id"], r["how"]) for r in rows] == [(2, "tvg"), (1, "name"), (3, "loose")]
    assert db.one("SELECT epg_channel_id, epg_match FROM channels") == {"epg_channel_id": "cnn.us", "epg_match": "tvg"}
    db.close_thread_connection()


def test_gap_filled_from_second_guide(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    chans = _setup_two_guides()
    # A covers the next 6 hours; B covers 12 hours with different titles, gz-compressed
    _guide(1, "cnn.a", [(0, 2, "A1"), (2, 4, "A2"), (4, 6, "A3")])
    _guide(2, "cnn.b", [(h, h + 3, f"B{h}") for h in range(0, 12, 3)], gz=True)
    res = epg.build(chans)
    out = config.OUTPUT_DIR / "epg.xml"
    titles = [t for _, t in _titles(out)]
    assert titles == ["A1", "A2", "A3", "B6", "B9"]
    assert res["gap_filled"] == 2
    root = etree.fromstring(out.read_bytes())
    assert {p.get("channel") for p in root.findall("programme")} == {"cnn.out"}
    assert gzip.decompress((config.OUTPUT_DIR / "epg.xml.gz").read_bytes()) == out.read_bytes()
    db.close_thread_connection()


def test_empty_first_guide_uses_next(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    chans = _setup_two_guides()
    _guide(1, "cnn.a", [(-100, -99, "ancient")])  # nothing in the window
    _guide(2, "cnn.b", [(0, 1, "B0"), (1, 2, "B1"), (1.5, 2.5, "B1b")])
    epg.build(chans)
    # the best guide with programmes is kept whole, even its own overlaps
    assert [t for _, t in _titles(config.OUTPUT_DIR / "epg.xml")] == ["B0", "B1", "B1b"]
    db.close_thread_connection()


def test_partial_overlap_dropped_not_trimmed(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    chans = _setup_two_guides()
    _guide(1, "cnn.a", [(0, 2, "A0"), (4, 6, "A4")])
    _guide(2, "cnn.b", [
        (1, 3, "overlaps A0"),
        (2, 4, "fits the gap"),
        (3.99, 4.5, "overlaps A4 by 30 min"),
        (6 - 1 / 120, 7, "starts 30s before A4 ends"),
    ])
    epg.build(chans)
    titles = [t for _, t in _titles(config.OUTPUT_DIR / "epg.xml")]
    assert titles == ["A0", "fits the gap", "A4", "starts 30s before A4 ends"]
    db.close_thread_connection()
