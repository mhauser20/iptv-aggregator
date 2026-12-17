"""Category rules, suggestions and group order (openspec change unified-categories)."""
import pytest
from fastapi.testclient import TestClient

from app import categories, config, db, merge, output


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "EPG_CACHE_DIR", tmp_path / "epg-cache")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    db.close_thread_connection()
    db.init()
    yield
    db.close_thread_connection()


def _rule(pattern, target="", match_type="exact", action="map", source_id=None, position=0):
    db.run("INSERT INTO category_rules(position, source_id, match_type, pattern, action, target_group) "
           "VALUES(?,?,?,?,?,?)", (position, source_id, match_type, pattern, action, target))


def _seed(streams):
    """streams: (source name, category, channel name)"""
    ids = {}
    for i, (src, cat, name) in enumerate(streams):
        if src not in ids:
            ids[src] = db.run("INSERT INTO sources(name, type, url) VALUES(?, 'm3u', 'http://x')", (src,)).lastrowid
        db.run("INSERT INTO streams(source_id, ext_id, name, group_title, url) VALUES(?,?,?,?,?)",
               (ids[src], str(i), name, cat, f"http://x/{i}"))
        db.run("INSERT OR IGNORE INTO groups(source_id, name, stream_count) VALUES(?,?,0)", (ids[src], cat))
        db.run("UPDATE groups SET stream_count=stream_count+1 WHERE source_id=? AND name=?", (ids[src], cat))
    return ids


def _groups():
    return {c["name"]: c["group_title"] for c in db.q("SELECT name, group_title FROM channels")}


def test_exact_regex_source_and_order(fresh):
    ids = _seed([("A", "US Sports", "ESPN"), ("B", "SPORTS", "Sky Sports"), ("A", "|US| NEWS", "CNN"),
                 ("B", "US News", "BBC News"), ("A", "Kids", "Nick"), ("B", "Kids", "Cartoon Network")])
    _rule("US Sports", "Sports", position=1)
    _rule("SPORTS", "Sports", source_id=ids["B"], position=2)
    _rule(r"^(\|?us\|?\s*)?news$", "News", match_type="regex", position=3)
    _rule(r"news", "Never used", match_type="regex", position=4)  # later rule loses
    _rule("Kids", "Children", source_id=ids["A"], position=5)  # only source A
    merge.rebuild_channels()
    g = _groups()
    assert g["ESPN"] == g["Sky Sports"] == "Sports"
    assert g["CNN"] == g["BBC News"] == "News"
    assert g["Nick"] == "Children" and g["Cartoon Network"] == "Kids"


def test_drop_rule_and_new_channels_follow_rules(fresh):
    ids = _seed([("A", "Adult", "XXX"), ("A", "SPORTS", "ESPN")])
    _rule("Adult", action="drop")
    _rule("SPORTS", "Sports")
    merge.rebuild_channels()
    assert _groups() == {"ESPN": "Sports"}
    # a later refresh adds a channel to SPORTS: it lands in Sports with no manual edit
    db.run("INSERT INTO streams(source_id, ext_id, name, group_title, url) VALUES(?, 'n', 'Fox Sports', 'SPORTS', 'http://x/n')",
           (ids["A"],))
    merge.rebuild_channels()
    assert _groups()["Fox Sports"] == "Sports"


def test_channel_override_wins(fresh):
    _seed([("A", "SPORTS", "ESPN")])
    _rule("SPORTS", "Sports")
    merge.rebuild_channels()
    db.run("UPDATE channels SET group_title='Favourites', group_override=1")
    merge.rebuild_channels()
    assert _groups() == {"ESPN": "Favourites"}


def test_suggestions(fresh):
    _seed([("A", "SPORTS", "a"), ("B", "US Sports", "b"), ("C", "|US| SPORTS HD", "c"), ("D", "Sports ᴴᴰ", "d"),
           ("A", "News", "e"), ("B", "Movies", "f")])
    (s,) = categories.suggestions()
    assert s["target_group"] == "Sports"
    assert s["categories"] == sorted(["SPORTS", "US Sports", "|US| SPORTS HD", "Sports ᴴᴰ"])
    categories.accept(s["target_group"], s["categories"])
    assert categories.suggestions() == []  # covered by rules now
    merge.rebuild_channels()
    assert set(_groups().values()) == {"Sports", "News", "Movies"}


def test_suggestions_keep_countries_apart_when_prefix_kept(fresh):
    _seed([("A", "US Sports", "a"), ("B", "UK Sports", "b")])
    assert [s["categories"] for s in categories.suggestions()] == [["UK Sports", "US Sports"]]
    db.set_settings({"strip_country_prefix": False})
    assert categories.suggestions() == []


def test_group_order_drives_numbers_and_playlist(fresh):
    _seed([("A", "Sports", "ESPN"), ("A", "News", "CNN"), ("A", "Kids", "Nick")])
    merge.rebuild_channels()
    nums = lambda: {c["name"]: c["number"] for c in output.output_channels()}
    assert nums() == {"Nick": 1, "CNN": 2, "ESPN": 3}  # alphabetical by group
    categories.set_group_order(["Sports", "News"])
    assert nums() == {"ESPN": 1, "CNN": 2, "Nick": 3}  # ordered groups first, rest after
    text, _ = output.build_playlist("http://h")
    names = [l.rsplit(",", 1)[1] for l in text.splitlines() if l.startswith("#EXTINF")]
    assert names == ["ESPN", "CNN", "Nick"]


def test_api(fresh):
    from app.main import app
    _seed([("A", "SPORTS", "ESPN"), ("B", "US Sports", "Fox Sports"), ("A", "News", "CNN")])
    with TestClient(app) as c:
        assert c.post("/api/category-rules", json={"match_type": "regex", "pattern": "(", "target_group": "x"}).status_code == 400
        assert c.post("/api/category-rules", json={"pattern": "News"}).status_code == 400  # map needs a target
        sug = c.get("/api/category-suggestions").json()
        assert sug[0]["target_group"] == "Sports"
        assert c.post("/api/category-suggestions/accept", json=sug[0]).json()["rules_added"] == 2
        r1 = c.post("/api/category-rules", json={"pattern": "News", "target_group": "Headlines"}).json()["id"]
        r2 = c.post("/api/category-rules", json={"pattern": "News", "action": "drop"}).json()["id"]
        groups = {g["name"]: g for g in c.get("/api/groups").json()}
        assert groups["News"]["output_group"] == "Headlines" and groups["SPORTS"]["output_group"] == "Sports"
        rules = [r["id"] for r in c.get("/api/category-rules").json()]
        c.post("/api/category-rules/reorder", json={"ids": [r2] + [i for i in rules if i != r2]})
        assert {g["name"]: g for g in c.get("/api/groups").json()}["News"]["output_group"] is None  # dropped
        c.delete(f"/api/category-rules/{r2}")
        c.put(f"/api/category-rules/{r1}", json={"pattern": "News", "target_group": "Top Stories"})
        merge.rebuild_channels()
        order = c.put("/api/group-order", json={"names": ["Top Stories"]}).json()
        assert [g["name"] for g in order] == ["Top Stories", "Sports"] and order[0]["ordered"]


def test_init_on_existing_database_keeps_data(fresh):
    _seed([("A", "SPORTS", "ESPN")])
    db.run("DROP TABLE category_rules")
    db.run("DROP TABLE group_order")
    db.init()
    assert db.one("SELECT COUNT(*) AS n FROM streams")["n"] == 1
    assert db.q("SELECT * FROM category_rules") == [] and db.q("SELECT * FROM group_order") == []
