"""Guide listings shown side by side in the channel dialog."""
import gzip
from datetime import timedelta

from fastapi.testclient import TestClient

from app import config, epg
from app.main import app
from tests.test_epg_gap_filling import NOW, _fresh_db, _guide, _setup_two_guides, _t


def test_compare_shows_each_guide_and_the_merged_result(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    _setup_two_guides()
    _guide(1, "cnn.a", [(0, 1, "A news"), (1, 2, "A talk")])
    _guide(2, "cnn.b", [(0, 2, "B overlap"), (2, 3, "B late"), (30, 31, "B far")], gz=True)
    with TestClient(app) as c:
        r = c.get("/api/channels/1/listings").json()
    assert [g["xml_id"] for g in r["guides"]] == ["cnn.a", "cnn.b"]
    assert [p["title"] for p in r["guides"][0]["programmes"]] == ["A news", "A talk"]
    assert [p["title"] for p in r["guides"][1]["programmes"]] == ["B overlap", "B late"]  # B far is outside 24 h
    # same rule as epg.xml: A in full, B only where A leaves time free
    assert [(p["title"], p["rank"]) for p in r["merged"]] == [("A news", 0), ("A talk", 0), ("B late", 1)]


def test_preview_any_guide_channel(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    _setup_two_guides()
    _guide(2, "cnn.b", [(-1, 1, "Now on B")])
    with TestClient(app) as c:
        r = c.get("/api/epg-sources/2/listings", params={"xml_id": "cnn.b"}).json()
        assert c.get("/api/epg-sources/99/listings", params={"xml_id": "x"}).status_code == 404
    assert r["source_name"] == "B"
    assert [p["title"] for p in r["programmes"]] == ["Now on B"]


def test_scan_finds_only_the_wanted_channel_across_chunks(tmp_path, monkeypatch):
    """The raw-text search must not miss programmes split across read chunks,
    match a channel whose id merely starts the same, or pick up quoting variants wrongly."""
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(epg, "_CHUNK", 97)  # tiny chunks so elements straddle boundaries
    parts = ['<?xml version="1.0"?><tv><channel id="x&amp;y"><display-name>X</display-name></channel>']
    for h in range(10):
        parts.append(f'<programme start="{_t(h)}" stop="{_t(h + 1)}" channel="x&amp;y"><title>XY {h}</title>'
                     f'<desc>long text {"z" * 50}</desc></programme>')
        parts.append(f"<programme start='{_t(h)}' stop='{_t(h + 1)}' channel='x&amp;y2'><title>other {h}</title></programme>")
    parts.append(f"<programme channel='x&amp;y' start='{_t(10)}' stop='{_t(11)}'><title>single quoted</title></programme>")
    parts.append("</tv>")
    config.EPG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    epg.cache_path(5).write_bytes(gzip.compress("".join(parts).encode()))
    got = epg.listings(5, "x&y", NOW - timedelta(hours=1), NOW + timedelta(hours=24))
    assert [p["title"] for p in got] == [f"XY {h}" for h in range(10)] + ["single quoted"]


def test_build_output_unchanged_by_shared_merge(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    chans = _setup_two_guides()
    _guide(1, "cnn.a", [(0, 1, "A1")])
    _guide(2, "cnn.b", [(0, 1, "B1"), (1, 2, "B2")])
    stats = epg.build(chans)
    assert stats["programmes"] == 2 and stats["gap_filled"] == 1
