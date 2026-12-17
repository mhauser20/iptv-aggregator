"""Two providers (M3U + Xtream) with overlapping channels, run the whole pipeline."""
import gzip

from fastapi.testclient import TestClient
from lxml import etree

from app import config, db, jobs
from app.main import app


def _channels(client):
    return {c["name"]: c for c in client.get("/api/channels?size=500").json()["items"]}


def test_full_pipeline(server):
    with TestClient(app) as client:
        db.set_settings({"test_workers": 2, "test_timeout_seconds": 10})
        r = client.post("/api/sources", json={"name": "Provider A", "type": "m3u", "url": f"{server}/a.m3u",
                                              "priority": 1, "max_connections": 2})
        a_id = r.json()["id"]
        r = client.post("/api/sources", json={"name": "Provider B", "type": "xtream", "url": f"{server}/get.php?x=1",
                                              "username": "u", "password": "p"})
        b_id = r.json()["id"]
        # jobs thread is disabled in tests: run the pipeline inline
        assert jobs.refresh_source(a_id)["ok"]
        assert jobs.refresh_source(b_id)["ok"]

        # password is masked in the API
        assert all(s["password"] in ("", "********") for s in client.get("/api/sources").json())

        # drop a category and add a name filter
        groups = client.get("/api/groups").json()
        adult = [g["id"] for g in groups if g["name"] == "Adult"]
        client.post("/api/groups/bulk", json={"ids": adult, "enabled": False})
        client.post("/api/filters", json={"pattern": r"24/7"})
        # one News group for both providers' categories ("US News" from A, "NEWS" from B)
        client.post("/api/category-rules", json={"match_type": "regex", "pattern": r"^(us )?news$", "target_group": "News"})

        # provider guides were registered automatically, plus an extra one
        epgs = client.get("/api/epg-sources").json()
        assert len(epgs) == 2
        assert all("password=p" not in e["url"] for e in epgs)
        client.post("/api/epg-sources", json={"name": "Extra", "url": f"{server}/extra-guide.xml"})
        for e in client.get("/api/epg-sources").json():
            assert jobs.refresh_epg(e["id"])["ok"], e
        jobs.rebuild_outputs()

        ch = _channels(client)
        assert set(ch) == {"CNN", "Fox News", "BBC One", "ESPN"}, set(ch)
        assert ch["CNN"]["stream_count"] == 2      # merged across providers
        assert ch["Fox News"]["stream_count"] == 2
        assert ch["CNN"]["epg_channel_id"] in ("cnn.us", "CNN.us")
        assert ch["Fox News"]["epg_channel_id"] == "FoxNews.us"  # matched by display name
        assert ch["CNN"]["epg_match"] == "tvg" and ch["Fox News"]["epg_match"] == "loose"
        # ranked guide lists: CNN is in the provider guides (tvg-id) and the rank-0 entry is mirrored
        cnn_guides = db.q("SELECT rank, xml_id, how FROM channel_epg WHERE channel_id=? ORDER BY rank",
                          (ch["CNN"]["id"],))
        assert cnn_guides[0]["xml_id"] == ch["CNN"]["epg_channel_id"] and cnn_guides[0]["how"] == "tvg"
        assert len(cnn_guides) == 2  # provider A's guide and provider B's guide both list CNN
        assert client.get("/api/settings").json()["merge_by_epg"] is True
        assert "XXX Channel" not in ch
        assert ch["CNN"]["group_title"] == ch["Fox News"]["group_title"] == "News"

        # stream tests: resolution / fps, dead stream detected
        jobs.test_streams("all")
        cnn = client.get(f"/api/channels/{ch['CNN']['id']}").json()
        best = cnn["streams"][0]
        assert best["status"] == "ok" and best["height"] == 1080 and round(best["fps"]) == 25
        assert cnn["streams"][1]["height"] == 720
        fox = client.get(f"/api/channels/{ch['Fox News']['id']}").json()
        assert [s["status"] for s in fox["streams"]] == ["ok", "dead"]

        # playlist
        pl = client.get("/playlist.m3u").text
        assert pl.startswith("#EXTM3U url-tvg=")
        assert pl.count("#EXTINF") == 4
        assert 'tvg-chno="1"' in pl and 'tvg-type="live"' in pl

        # redirect goes to the 1080p provider-B stream for CNN
        r = client.get(f"/play/{ch['CNN']['id']}.ts", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"].endswith("/live/u/p/101.ts")
        # Fox: the dead provider-A link is ranked last
        r = client.get(f"/play/{ch['Fox News']['id']}.ts", follow_redirects=False)
        assert r.headers["location"].endswith("/live/u/p/102.ts")

        # proxy relays bytes
        r = client.get(f"/proxy/{ch['BBC One']['id']}.ts")
        assert r.status_code == 200 and len(r.content) > 100000

        # guide: only playlist channels, ids match the playlist, old programmes dropped
        xml = gzip.decompress(client.get("/epg.xml.gz").content)
        root = etree.fromstring(xml)
        ids = {c.get("id") for c in root.findall("channel")}
        assert len(ids) == 4
        progs = root.findall("programme")
        assert progs and {p.get("channel") for p in progs} <= ids
        assert not any(p.findtext("title") == "old" for p in progs)
        for line in pl.splitlines():
            if line.startswith("#EXTINF"):
                tid = line.split('tvg-id="')[1].split('"')[0]
                assert tid in ids

        # manual edits survive a rebuild
        client.put(f"/api/channels/{ch['CNN']['id']}", json={"name": "CNN US", "number": 50})
        jobs.rebuild_outputs()
        ch2 = _channels(client)
        assert "CNN US" in ch2 and ch2["CNN US"]["id"] == ch["CNN"]["id"] and ch2["CNN US"]["number"] == 50

        # split a stream out, then merge it back
        cnn = client.get(f"/api/channels/{ch['CNN']['id']}").json()
        sid = cnn["streams"][1]["id"]
        new_id = client.post(f"/api/streams/{sid}/detach", json={"name": "CNN Backup"}).json()["channel_id"]
        jobs.rebuild_outputs()
        ch3 = _channels(client)
        assert ch3["CNN US"]["stream_count"] == 1 and ch3["CNN Backup"]["stream_count"] == 1
        client.post(f"/api/channels/{ch['CNN']['id']}/merge", json={"ids": [new_id]})
        jobs.rebuild_outputs()
        ch4 = _channels(client)
        assert ch4["CNN US"]["stream_count"] == 2 and "CNN Backup" not in ch4

        # ranked guide list API: reorder, remove, back to automatic
        cid = ch["CNN"]["id"]
        guides = client.get(f"/api/channels/{cid}").json()["guides"]
        assert len(guides) == 2 and guides[0]["rank"] == 0 and guides[0]["source_name"]
        rev = [{"epg_source_id": g["epg_source_id"], "xml_id": g["xml_id"]} for g in reversed(guides)]
        r = client.put(f"/api/channels/{cid}/epg", json={"guides": rev})
        assert [g["xml_id"] for g in r.json()["guides"]] == [g["xml_id"] for g in reversed(guides)]
        jobs.rebuild_outputs()  # manual order survives automatic matching
        after = client.get(f"/api/channels/{cid}").json()
        assert [g["xml_id"] for g in after["guides"]] == [g["xml_id"] for g in reversed(guides)]
        assert after["epg_manual"] == 1 and after["epg_channel_id"] == rev[0]["xml_id"]
        assert client.put(f"/api/channels/{cid}/epg", json={"guides": rev[:1]}).json()["guides"][0]["xml_id"] == rev[0]["xml_id"]
        assert client.put(f"/api/channels/{cid}/epg", json={"guides": []}).json()["guides"] == []
        assert client.get("/api/channels?epg=missing&size=500").json()["total"] >= 1
        assert client.put(f"/api/channels/{cid}/epg", json={"guides": [{"epg_source_id": 9999, "xml_id": "x"}]}).status_code == 400
        client.put(f"/api/channels/{cid}/epg", json={"auto": True})
        jobs.rebuild_outputs()
        assert [g["xml_id"] for g in client.get(f"/api/channels/{cid}").json()["guides"]] == [g["xml_id"] for g in guides]

        # disabling a channel removes it from the playlist
        client.put(f"/api/channels/{ch['ESPN']['id']}", json={"enabled": False})
        assert client.get("/playlist.m3u").text.count("#EXTINF") == 3

        # token protects outputs
        client.put("/api/settings", json={"output_token": "secret"})
        assert client.get("/playlist.m3u").status_code == 401
        pl = client.get("/playlist.m3u?token=secret").text
        assert "token=secret" in pl
        client.put("/api/settings", json={"output_token": ""})

        # direct mode writes provider URLs
        client.put("/api/settings", json={"output_mode": "direct"})
        assert "/live/u/p/101.ts" in client.get("/playlist.m3u").text
        client.put("/api/settings", json={"output_mode": "redirect"})

        st = client.get("/api/status").json()
        assert st["counts"]["channels_with_epg"] >= 3
