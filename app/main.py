import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
import base64
import logging
import secrets
from pathlib import Path
from typing import Any

import httpx
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, ai, ai_chat, categories, config, db, epg, jobs, merge, output, probe, public_epg, updates
from .parsers import DEFAULT_UA

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

STATIC = Path(__file__).parent / "static"
OUTPUT_PATHS = ("/playlist.m3u", "/epg.xml", "/play/", "/proxy/")

@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.init()
    if os.environ.get("DISABLE_JOBS") != "1":
        jobs.start()
    yield


app = FastAPI(title="IPTV Aggregator", version=__version__, lifespan=lifespan)


# ---------------------------------------------------------------- auth

@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if path.startswith(OUTPUT_PATHS):
        token = db.setting("output_token")
        if token and not secrets.compare_digest(request.query_params.get("token", ""), token):
            return PlainTextResponse("bad or missing token", status_code=401)
        return await call_next(request)
    if path == "/healthz":
        return await call_next(request)
    if path == "/" or path.startswith("/static/"):
        # always revalidate the UI files, so a new version shows without a hard refresh
        resp = await _check_admin(request, call_next)
        resp.headers["Cache-Control"] = "no-cache"
        return resp
    return await _check_admin(request, call_next)


async def _check_admin(request: Request, call_next):
    if config.ADMIN_PASSWORD:
        ok = False
        h = request.headers.get("authorization", "")
        if h.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                ok = secrets.compare_digest(pw, config.ADMIN_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="iptv-aggregator"'})
    return await call_next(request)


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---------------------------------------------------------------- UI

app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# ---------------------------------------------------------------- status

def _base_url(request: Request) -> str:
    return (db.setting("base_url") or str(request.base_url)).rstrip("/")


@app.get("/api/status")
def status(request: Request):
    base = _base_url(request)
    token = db.setting("output_token")
    tq = f"?token={token}" if token else ""
    counts = db.one(
        """SELECT (SELECT COUNT(*) FROM sources) AS sources,
                  (SELECT COUNT(*) FROM streams WHERE active=1) AS streams,
                  (SELECT COUNT(*) FROM streams WHERE active=1 AND status='ok') AS streams_ok,
                  (SELECT COUNT(*) FROM streams WHERE active=1 AND status='dead') AS streams_dead,
                  (SELECT COUNT(DISTINCT channel_id) FROM streams WHERE channel_id IS NOT NULL) AS channels,
                  (SELECT COUNT(*) FROM channels c WHERE enabled=1 AND EXISTS
                      (SELECT 1 FROM streams s WHERE s.channel_id=c.id)) AS channels_enabled,
                  (SELECT COUNT(*) FROM channels c WHERE enabled=1
                      AND EXISTS (SELECT 1 FROM channel_epg e WHERE e.channel_id=c.id) AND EXISTS
                      (SELECT 1 FROM streams s WHERE s.channel_id=c.id)) AS channels_with_epg,
                  (SELECT COUNT(*) FROM epg_sources) AS epg_sources"""
    )
    return {
        "version": __version__,
        "counts": counts,
        "job": {**jobs.state, "pending": jobs.pending()},
        "probe": probe.progress,
        "urls": {"playlist": f"{base}/playlist.m3u{tq}", "epg": f"{base}/epg.xml.gz{tq}"},
    }


@app.post("/api/jobs/{name}")
def run_job(name: str, scope: str = "enabled"):
    if name not in ("rebuild", "refresh_all", "test_streams"):
        raise HTTPException(404, "unknown job")
    args = (scope,) if name == "test_streams" else ()
    return {"queued": jobs.enqueue(name, *args)}


# ---------------------------------------------------------------- sources

SOURCE_FIELDS = ("name", "type", "url", "username", "password", "user_agent", "xtream_output",
                 "max_connections", "priority", "enabled", "refresh_hours", "new_groups_enabled")


def _source_out(s: dict) -> dict:
    s = dict(s)
    s["password"] = "********" if s.get("password") else ""
    return s


@app.get("/api/sources")
def list_sources():
    return [_source_out(s) for s in db.q("SELECT * FROM sources ORDER BY priority DESC, id")]


@app.post("/api/sources")
def create_source(data: dict = Body(...)):
    vals = {k: data[k] for k in SOURCE_FIELDS if k in data}
    if not vals.get("name") or not vals.get("url") or vals.get("type") not in ("m3u", "xtream"):
        raise HTTPException(400, "name, type (m3u|xtream) and url are required")
    cols = ",".join(vals)
    cur = db.run(f"INSERT INTO sources({cols}) VALUES({','.join('?' * len(vals))})", list(vals.values()))
    jobs.enqueue("refresh_source", cur.lastrowid)
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.post("/api/sources/upload")
async def upload_source(name: str = Form(...), file: UploadFile = File(...)):
    up = config.DATA_DIR / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    dest = up / f"{secrets.token_hex(6)}.m3u"
    dest.write_bytes(await file.read())
    cur = db.run("INSERT INTO sources(name, type, url, refresh_hours) VALUES(?, 'm3u', ?, 0)",
                 (name, f"file://{dest}"))
    jobs.enqueue("refresh_source", cur.lastrowid)
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.put("/api/sources/{sid}")
def update_source(sid: int, data: dict = Body(...)):
    vals = {k: data[k] for k in SOURCE_FIELDS if k in data}
    if vals.get("password") == "********":
        vals.pop("password")
    if vals:
        db.run(f"UPDATE sources SET {','.join(f'{k}=?' for k in vals)} WHERE id=?", [*vals.values(), sid])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/sources/{sid}")
def delete_source(sid: int):
    db.run("DELETE FROM sources WHERE id=?", (sid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/sources/{sid}/refresh")
def refresh_source(sid: int):
    jobs.enqueue("refresh_source", sid)
    jobs.enqueue("rebuild")
    return {"queued": True}


# ---------------------------------------------------------------- groups & filters

@app.get("/api/groups")
def list_groups(source_id: int | None = None, search: str = ""):
    sql = ("SELECT g.*, s.name AS source_name FROM groups g JOIN sources s ON s.id=g.source_id "
           "WHERE g.stream_count > 0")
    params: list[Any] = []
    if source_id:
        sql += " AND g.source_id=?"
        params.append(source_id)
    if search:
        sql += " AND g.name LIKE ?"
        params.append(f"%{search}%")
    rows = db.q(sql + " ORDER BY s.priority DESC, s.id, g.name", params)
    rules = categories.load()
    for r in rows:  # what each provider category becomes in the playlist
        out = rules.resolve(r["source_id"], r["name"])
        r["output_group"] = None if out is categories.DROP else out
        r["rule_id"] = rules.rule_for(r["source_id"], r["name"])
    return rows


@app.get("/api/category-rules")
def list_category_rules():
    return db.q("""SELECT r.*, s.name AS source_name FROM category_rules r
                   LEFT JOIN sources s ON s.id=r.source_id ORDER BY r.position, r.id""")


@app.post("/api/category-rules")
def add_category_rule(data: dict = Body(...)):
    try:
        v = categories.validate(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    pos = (db.one("SELECT MAX(position) AS m FROM category_rules")["m"] or 0) + 1
    if data.get("first"):
        pos = (db.one("SELECT MIN(position) AS m FROM category_rules")["m"] or 0) - 1
    cur = db.run("INSERT INTO category_rules(position, source_id, match_type, pattern, action, target_group) "
                 "VALUES(?,?,?,?,?,?)", (pos, v["source_id"], v["match_type"], v["pattern"], v["action"],
                                          v["target_group"]))
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.put("/api/category-rules/{rid}")
def update_category_rule(rid: int, data: dict = Body(...)):
    try:
        v = categories.validate(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.run("UPDATE category_rules SET source_id=?, match_type=?, pattern=?, action=?, target_group=? WHERE id=?",
           (v["source_id"], v["match_type"], v["pattern"], v["action"], v["target_group"], rid))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/category-rules/{rid}")
def delete_category_rule(rid: int):
    db.run("DELETE FROM category_rules WHERE id=?", (rid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/category-rules/reorder")
def reorder_category_rules(data: dict = Body(...)):
    ids = [int(i) for i in data.get("ids", [])]
    with db.transaction() as conn:
        conn.executemany("UPDATE category_rules SET position=? WHERE id=?", [(i, rid) for i, rid in enumerate(ids)])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.get("/api/category-suggestions")
def category_suggestions():
    return categories.suggestions()


@app.post("/api/category-suggestions/accept")
def accept_category_suggestion(data: dict = Body(...)):
    try:
        n = categories.accept(data.get("target_group", ""), list(data.get("categories", [])))
    except ValueError as e:
        raise HTTPException(400, str(e))
    jobs.enqueue("rebuild")
    return {"rules_added": n}


@app.get("/api/group-order")
def get_group_order():
    """Output groups in playlist order: ordered ones first, the rest alphabetically."""
    pos = categories.group_positions()
    names = [r["name"] for r in db.q(
        """SELECT DISTINCT group_title AS name FROM channels c
           WHERE EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)""")]
    names.sort(key=lambda n: (pos.get(n, 10**6), (n or "").lower()))
    return [{"name": n, "ordered": n in pos} for n in names]


@app.put("/api/group-order")
def put_group_order(data: dict = Body(...)):
    categories.set_group_order([str(n) for n in data.get("names", [])])
    jobs.enqueue("rebuild")
    return get_group_order()


@app.post("/api/groups/bulk")
def bulk_groups(data: dict = Body(...)):
    ids = [int(i) for i in data.get("ids", [])]
    if ids:
        db.run(f"UPDATE groups SET enabled=? WHERE id IN ({','.join('?' * len(ids))})",
               [1 if data.get("enabled") else 0, *ids])
    jobs.enqueue("rebuild")
    return {"updated": len(ids)}


@app.get("/api/filters")
def list_filters():
    return db.q("SELECT * FROM name_filters ORDER BY id")


@app.post("/api/filters")
def add_filter(data: dict = Body(...)):
    pattern = (data.get("pattern") or "").strip()
    try:
        re.compile(pattern)
    except re.error as e:
        raise HTTPException(400, f"bad regex: {e}")
    if not pattern:
        raise HTTPException(400, "pattern required")
    db.run("INSERT INTO name_filters(pattern) VALUES(?)", (pattern,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/filters/{fid}")
def delete_filter(fid: int):
    db.run("DELETE FROM name_filters WHERE id=?", (fid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


# ---------------------------------------------------------------- channels

@app.get("/api/channels")
def list_channels(search: str = "", group: str = "", enabled: str = "", health: str = "",
                  epg: str = "", page: int = 1, size: int = Query(100, le=1000)):
    where = ["EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)"]
    params: list[Any] = []
    if search:
        where.append("(c.name LIKE ? OR c.auto_name LIKE ?)")
        params += [f"%{search}%"] * 2
    if group:
        where.append("c.group_title=?")
        params.append(group)
    if enabled in ("0", "1"):
        where.append("c.enabled=?")
        params.append(int(enabled))
    if epg == "missing":
        where.append("NOT EXISTS (SELECT 1 FROM channel_epg e WHERE e.channel_id=c.id)")
    elif epg == "matched":
        where.append("EXISTS (SELECT 1 FROM channel_epg e WHERE e.channel_id=c.id)")
    agg = """(SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id) AS stream_count,
             (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS ok_count,
             (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='dead') AS dead_count,
             (SELECT MAX(height) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS best_height,
             (SELECT MAX(fps) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS best_fps"""
    base = f"SELECT c.*, {agg} FROM channels c WHERE {' AND '.join(where)}"
    if health == "ok":
        base = f"SELECT * FROM ({base}) WHERE ok_count>0"
    elif health == "dead":
        base = f"SELECT * FROM ({base}) WHERE dead_count=stream_count"
    elif health == "untested":
        base = f"SELECT * FROM ({base}) WHERE ok_count=0 AND dead_count<stream_count"
    total = db.one(f"SELECT COUNT(*) AS n FROM ({base})", params)["n"]
    rows = db.q(f"{base} ORDER BY COALESCE(number, 999999), group_title, name LIMIT ? OFFSET ?",
                [*params, size, (max(page, 1) - 1) * size])
    if rows:  # show the number each channel gets in the playlist, auto-numbered ones too
        numbers = {c["id"]: c["number"] for c in output.output_channels()}
        for r in rows:
            r["out_number"] = numbers.get(r["id"])
    return {"total": total, "page": page, "size": size, "items": rows}


@app.get("/api/channel-groups")
def channel_groups():
    return db.q("""SELECT group_title AS name, COUNT(*) AS count, SUM(enabled) AS enabled
                   FROM channels c WHERE EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)
                   GROUP BY group_title ORDER BY group_title""")


@app.get("/api/channels/{cid}")
def get_channel(cid: int):
    ch = db.one("SELECT * FROM channels WHERE id=?", (cid,))
    if not ch:
        raise HTTPException(404)
    sts = output.channel_streams(cid)
    for s in sts:
        s.pop("headers", None)
        s.pop("source_ua", None)
    ch["streams"] = sts
    ch["guides"] = _channel_guides(cid)
    return ch


@app.put("/api/channels/{cid}")
def update_channel(cid: int, data: dict = Body(...)):
    sets, params = [], []
    for f in ("name", "group_title", "logo"):
        if f in data:
            ov = "name_override" if f == "name" else f"{f.split('_')[0]}_override"
            if data[f] in (None, ""):
                # clearing a field goes back to the automatic value on next rebuild
                sets.append(f"{ov}=0")
            else:
                sets += [f"{f}=?", f"{ov}=1"]
                params.append(data[f])
    if "number" in data:
        sets.append("number=?")
        params.append(int(data["number"]) if data["number"] not in (None, "") else None)
    if "enabled" in data:
        sets.append("enabled=?")
        params.append(1 if data["enabled"] else 0)
    if "epg_channel_id" in data:  # older single-guide form, kept for API clients
        if data["epg_channel_id"]:
            _set_guides(cid, {"guides": [{"epg_source_id": data["epg_source_id"],
                                          "xml_id": data["epg_channel_id"]}]})
        elif data.get("epg_auto"):
            _set_guides(cid, {"auto": True})
        else:
            _set_guides(cid, {"guides": []})
    if sets:
        db.run(f"UPDATE channels SET {','.join(sets)} WHERE id=?", [*params, cid])
    jobs.enqueue("rebuild")
    return {"ok": True}


def _channel_guides(cid: int) -> list[dict]:
    rows = db.q(
        """SELECT e.rank, e.epg_source_id, e.xml_id, e.how, s.name AS source_name, s.enabled AS source_enabled,
                  x.display_names, x.icon
           FROM channel_epg e JOIN epg_sources s ON s.id=e.epg_source_id
           LEFT JOIN epg_channels x ON x.epg_source_id=e.epg_source_id AND x.xml_id=e.xml_id
           WHERE e.channel_id=? ORDER BY e.rank""", (cid,))
    for r in rows:
        r["display_names"] = json.loads(r["display_names"] or "[]")
    return rows


def _set_guides(cid: int, data: dict) -> None:
    if not db.one("SELECT id FROM channels WHERE id=?", (cid,)):
        raise HTTPException(404, "channel not found")
    if data.get("auto"):
        db.run("UPDATE channels SET epg_manual=0 WHERE id=?", (cid,))
        return
    if not isinstance(data.get("guides"), list):
        raise HTTPException(400, 'send {"guides": [...]} or {"auto": true}')
    guides, seen = [], set()
    for g in data["guides"]:
        key = (int(g["epg_source_id"]), str(g["xml_id"]))
        if key in seen:
            continue
        if not db.one("SELECT id FROM epg_sources WHERE id=?", (key[0],)):
            raise HTTPException(400, f"unknown guide source {key[0]}")
        seen.add(key)
        guides.append((*key, None))
    with db.transaction() as conn:
        conn.execute("UPDATE channels SET epg_manual=1 WHERE id=?", (cid,))
        db.set_channel_guides(conn, cid, guides)


def _listing_window(hours_past: float, hours_future: float):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=min(max(hours_past, 0), 48)), now + timedelta(hours=min(max(hours_future, 1), 24 * 14))


def _iso_programmes(progs: list[dict]) -> list[dict]:
    return [{**p, "start": p["start"].isoformat(), "stop": p["stop"].isoformat()} for p in progs]


@app.get("/api/channels/{cid}/listings")
def channel_listings(cid: int, hours_past: float = 2, hours_future: float = 24):
    """What each of the channel's guides lists for the window, and the merged result
    that goes into epg.xml, so guides can be compared side by side."""
    if not db.one("SELECT id FROM channels WHERE id=?", (cid,)):
        raise HTTPException(404)
    lo, hi = _listing_window(hours_past, hours_future)
    guides = [g for g in _channel_guides(cid) if g["source_enabled"]]
    r = epg.compare([(g["epg_source_id"], g["xml_id"]) for g in guides], lo, hi)
    return {
        "from": lo.isoformat(), "to": hi.isoformat(),
        "guides": [{"epg_source_id": g["epg_source_id"], "xml_id": g["xml_id"], "source_name": g["source_name"],
                    "programmes": _iso_programmes(p)} for g, p in zip(guides, r["guides"])],
        "merged": _iso_programmes(r["merged"]),
    }


@app.get("/api/epg-sources/{eid}/listings")
def guide_channel_listings(eid: int, xml_id: str, hours_past: float = 2, hours_future: float = 24):
    """Listings of any one guide channel, to preview it before adding it to a channel."""
    src = db.one("SELECT name FROM epg_sources WHERE id=?", (eid,))
    if not src:
        raise HTTPException(404)
    lo, hi = _listing_window(hours_past, hours_future)
    return {"epg_source_id": eid, "xml_id": xml_id, "source_name": src["name"],
            "programmes": _iso_programmes(epg.listings(eid, xml_id, lo, hi))}


@app.put("/api/channels/{cid}/epg")
def put_channel_guides(cid: int, data: dict = Body(...)):
    """{"guides": [{"epg_source_id", "xml_id"}, ...]} in rank order, [] for no guide,
    or {"auto": true} to go back to automatic matching."""
    _set_guides(cid, data)
    jobs.enqueue("rebuild")
    return {"guides": _channel_guides(cid)}


@app.post("/api/channels/bulk")
def bulk_channels(data: dict = Body(...)):
    ids = [int(i) for i in data.get("ids", [])]
    if data.get("all_in_group") is not None:
        ids = [r["id"] for r in db.q("SELECT id FROM channels WHERE group_title=?", (data["all_in_group"],))]
    if ids and "enabled" in data:
        db.run(f"UPDATE channels SET enabled=? WHERE id IN ({','.join('?' * len(ids))})",
               [1 if data["enabled"] else 0, *ids])
    if ids and data.get("group_title"):
        db.run(f"UPDATE channels SET group_title=?, group_override=1 WHERE id IN ({','.join('?' * len(ids))})",
               [data["group_title"], *ids])
    jobs.enqueue("rebuild")
    return {"updated": len(ids)}


@app.post("/api/channels/test")
def test_selected_channels(data: dict = Body(...)):
    ids = tuple(sorted({int(i) for i in data.get("ids", [])}))
    if not ids:
        raise HTTPException(400, "no channels selected")
    return {"queued": jobs.enqueue("test_channels", ids), "channels": len(ids),
            "streams": len(jobs.channel_stream_ids(ids))}


@app.post("/api/channels/{cid}/merge")
def merge_into(cid: int, data: dict = Body(...)):
    merge.merge_channels(cid, [int(i) for i in data.get("ids", [])])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/channels/{cid}/test")
def test_channel(cid: int):
    return {"queued": jobs.enqueue("test_channel", cid)}


@app.post("/api/channels/cleanup")
def cleanup_channels():
    return {"deleted": merge.delete_empty_channels()}


@app.post("/api/streams/{sid}/detach")
def detach(sid: int, data: dict = Body(default={})):
    cid = merge.detach_stream(sid, data.get("name"))
    jobs.enqueue("rebuild")
    return {"channel_id": cid}


@app.post("/api/streams/{sid}/move")
def move(sid: int, data: dict = Body(...)):
    merge.move_stream(sid, int(data["channel_id"]))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/streams/{sid}/unpin")
def unpin(sid: int):
    db.run("UPDATE streams SET pinned_channel_id=NULL WHERE id=?", (sid,))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/streams/{sid}/prefer")
def prefer(sid: int, data: dict = Body(...)):
    db.run("UPDATE streams SET preference=? WHERE id=?", (int(data.get("preference", 0)), sid))
    return {"ok": True}


@app.post("/api/streams/{sid}/test")
def test_one(sid: int):
    return probe.test_stream(sid)


# ---------------------------------------------------------------- EPG

EPG_FIELDS = ("name", "url", "priority", "enabled", "refresh_hours")


@app.get("/api/epg-sources")
def list_epg():
    rows = db.q("SELECT * FROM epg_sources ORDER BY priority DESC, id")
    for r in rows:
        if "password=" in r["url"]:
            r["url"] = re.sub(r"password=[^&]*", "password=********", r["url"])
    return rows


@app.post("/api/epg-sources")
def add_epg(data: dict = Body(...)):
    vals = {k: data[k] for k in EPG_FIELDS if k in data}
    if not vals.get("name") or not vals.get("url"):
        raise HTTPException(400, "name and url required")
    cur = db.run(f"INSERT INTO epg_sources({','.join(vals)}) VALUES({','.join('?' * len(vals))})",
                 list(vals.values()))
    jobs.enqueue("refresh_epg", cur.lastrowid)
    jobs.enqueue("rebuild")
    return {"id": cur.lastrowid}


@app.put("/api/epg-sources/order")
def order_epg(data: dict = Body(...)):
    """{"ids": [...]} top first -> priorities n..1, so the top guide wins ties."""
    ids = [int(i) for i in data.get("ids") or []]
    with db.transaction() as conn:
        for i, eid in enumerate(ids):
            conn.execute("UPDATE epg_sources SET priority=? WHERE id=?", (len(ids) - i, eid))
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.put("/api/epg-sources/{eid}")
def update_epg(eid: int, data: dict = Body(...)):
    vals = {k: data[k] for k in EPG_FIELDS if k in data}
    if "url" in vals and "********" in vals["url"]:
        vals.pop("url")
    if vals:
        db.run(f"UPDATE epg_sources SET {','.join(f'{k}=?' for k in vals)} WHERE id=?", [*vals.values(), eid])
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.delete("/api/epg-sources/{eid}")
def delete_epg(eid: int):
    with db.transaction() as conn:
        conn.execute("DELETE FROM epg_sources WHERE id=?", (eid,))
        db.sync_primary_guides(conn)
    epg.cache_path(eid).unlink(missing_ok=True)
    jobs.enqueue("rebuild")
    return {"ok": True}


@app.post("/api/epg-sources/{eid}/refresh")
def refresh_epg(eid: int):
    jobs.enqueue("refresh_epg", eid)
    jobs.enqueue("rebuild")
    return {"queued": True}


@app.get("/api/public-epg")
def list_public_catalogs():
    return [{"key": k, "title": c["title"], "homepage": c["homepage"], "note": c["note"],
             "refresh_hours": c["refresh_hours"]} for k, c in public_epg.CATALOGS.items()]


@app.get("/api/public-epg/{catalog}")
def public_catalog(catalog: str, refresh: bool = False):
    if catalog not in public_epg.CATALOGS:
        raise HTTPException(404, "unknown catalog")
    entries, error = public_epg.catalog(catalog, refresh)
    have = {r["url"] for r in db.q("SELECT url FROM epg_sources")}
    return {"entries": [{**e, "added": e["url"] in have} for e in entries], "error": error}


@app.post("/api/public-epg/{catalog}")
def add_public_guides(catalog: str, data: dict = Body(...)):
    """{"ids": [...], "priority": 0, "refresh_hours": 24} -> adds each guide not already added."""
    if catalog not in public_epg.CATALOGS:
        raise HTTPException(404, "unknown catalog")
    cat = public_epg.CATALOGS[catalog]
    wanted = {str(i) for i in data.get("ids") or []}
    entries, _ = public_epg.catalog(catalog)
    priority = int(data.get("priority") or 0)
    hours = float(data.get("refresh_hours") or cat["refresh_hours"])
    added = []
    with db.transaction() as conn:
        have = {r["url"] for r in conn.execute("SELECT url FROM epg_sources")}
        for e in entries:
            if e["id"] in wanted and e["url"] not in have:
                cur = conn.execute(
                    "INSERT INTO epg_sources(name, url, priority, refresh_hours) VALUES(?,?,?,?)",
                    (f"{cat['title']}: {e['name']}", e["url"], priority, hours))
                added.append(cur.lastrowid)
                have.add(e["url"])
    for eid in added:
        jobs.enqueue("refresh_epg", eid)
    if added:
        jobs.enqueue("rebuild")
    return {"added": len(added), "ids": added}


@app.get("/api/epg-channels")
def search_epg_channels(search: str = "", limit: int = 50):
    return db.q(
        """SELECT x.epg_source_id, x.xml_id, x.display_names, x.icon, s.name AS source_name
           FROM epg_channels x JOIN epg_sources s ON s.id=x.epg_source_id
           WHERE x.xml_id LIKE ? OR x.display_names LIKE ? ORDER BY s.priority DESC, x.xml_id LIMIT ?""",
        (f"%{search}%", f"%{search}%", limit),
    )


# ---------------------------------------------------------------- settings

@app.get("/api/settings")
def get_settings():
    out = {k: v for k, v in db.get_settings().items() if not k.startswith("_")}
    # the AI key is write-only: say whether one is stored, never send it back
    out["ai_api_key_set"] = bool(out.get("ai_api_key"))
    out["ai_api_key"] = ""
    return out


@app.put("/api/settings")
def put_settings(data: dict = Body(...)):
    if data.get("output_mode") not in (None, "redirect", "proxy", "direct"):
        raise HTTPException(400, "output_mode must be redirect, proxy or direct")
    if data.get("output_token") == "generate":
        data["output_token"] = secrets.token_urlsafe(16)
    if data.get("ai_provider") not in (None, "", "anthropic", "openai"):
        raise HTTPException(400, "ai_provider must be empty, anthropic or openai")
    if "ai_api_key" in data:
        key = (data.pop("ai_api_key") or "").strip()
        if key == "clear":
            data["ai_api_key"] = ""
        elif key:  # empty keeps the stored key
            data["ai_api_key"] = key
    data.pop("ai_api_key_set", None)
    # a different model or server has its own context window: forget the learned one
    cur = db.get_settings()
    if any(k in data and data[k] != cur.get(k) for k in ("ai_provider", "ai_model", "ai_base_url")) \
            and data.get("ai_context_tokens", cur["ai_context_tokens"]) == cur["ai_context_tokens"]:
        data["ai_context_tokens"] = 0
    ai_only = all(k.startswith("ai_") for k in data)
    db.set_settings(data)
    if ai_only:  # AI settings don't touch the playlist
        return get_settings()
    jobs.enqueue("rebuild")
    return get_settings()


# ---------------------------------------------------------------- AI assistant

def _ai_ready() -> None:
    if not ai.configured():
        raise HTTPException(400, "AI assistant is off: choose a provider in Settings → AI assistant")


@app.post("/api/ai/test")
def ai_test():
    _ai_ready()
    try:
        return ai.test_connection()
    except ai.AIError as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/ai/suggest")
def ai_suggest(data: dict = Body(default={})):
    """Queue a run that asks the model about every enabled channel."""
    _ai_ready()
    instruction = str(data.get("instruction") or "")[:1000]
    return {"queued": jobs.enqueue("ai_suggest", instruction)}


@app.get("/api/ai/suggestions")
def ai_suggestions(status: str = "pending"):
    return {"items": ai.list_suggestions(status), "progress": ai.progress,
            "configured": ai.configured()}


@app.post("/api/ai/suggestions/apply")
def ai_apply(data: dict = Body(...)):
    res = ai.apply([int(i) for i in data.get("ids", [])])
    if res["applied"]:
        jobs.enqueue("rebuild")
    return res


@app.post("/api/ai/suggestions/dismiss")
def ai_dismiss(data: dict = Body(...)):
    return {"dismissed": ai.dismiss([int(i) for i in data.get("ids", [])])}


@app.get("/api/ai/chat")
def ai_chat_history():
    return {**ai_chat.history(), "configured": ai.configured()}


@app.post("/api/ai/chat")
def ai_chat_send(data: dict = Body(...)):
    _ai_ready()
    msg = str(data.get("message") or "").strip()
    if not msg:
        raise HTTPException(400, "empty message")
    res = ai_chat.send(msg[:4000])
    if res["changed"]:
        jobs.enqueue("rebuild")
    return res


@app.delete("/api/ai/chat")
def ai_chat_reset():
    ai_chat.reset()
    return {"ok": True}


@app.post("/api/ai/chat/undo")
def ai_chat_undo():
    res = ai_chat.undo()
    if res["undone"]:
        jobs.enqueue("rebuild")
    return res


# ---------------------------------------------------------------- updates

@app.get("/api/update")
def update_info():
    """Running version, the last check (running one if due and enabled) and update progress."""
    check = updates.cached_check()
    if check is None and db.setting("update_check"):
        check = updates.check()
    return {"local": updates.local(), "check": check, "progress": updates.progress()}


@app.post("/api/update/check")
def update_check():
    updates.check(force=True)
    return update_info()


@app.post("/api/update")
def update_start():
    try:
        updates.request()
    except ValueError as e:
        raise HTTPException(409, str(e))
    return update_info()


# ---------------------------------------------------------------- outputs for the player

@app.get("/playlist.m3u")
@app.get("/playlist.m3u8")
def playlist(request: Request):
    text, _ = output.build_playlist(str(request.base_url), db.setting("output_token") or "")
    return Response(text, media_type="audio/x-mpegurl",
                    headers={"Content-Disposition": 'inline; filename="playlist.m3u"'})


def _epg_file(name: str):
    path = config.OUTPUT_DIR / name
    if not path.exists():
        epg.build(output.output_channels())
    return path


@app.get("/epg.xml")
def epg_xml():
    return FileResponse(_epg_file("epg.xml"), media_type="application/xml")


@app.get("/epg.xml.gz")
def epg_xml_gz():
    path = _epg_file("epg.xml")
    return FileResponse(str(path) + ".gz", media_type="application/gzip")


def _pick_streams(cid: int) -> list[dict]:
    sts = output.channel_streams(cid)
    if not sts:
        raise HTTPException(404, "channel has no streams")
    return sts


def _cid(name: str) -> int:
    try:
        return int(name.split(".", 1)[0])
    except ValueError:
        raise HTTPException(404, "unknown channel")


@app.get("/play/{name}")
def play(name: str):
    best = _pick_streams(_cid(name))[0]
    return RedirectResponse(best["url"], status_code=302)


@app.get("/proxy/{name}")
async def proxy(name: str):
    """Relay the stream and fail over to the next source if one drops."""
    sts = await asyncio.to_thread(_pick_streams, _cid(name))
    client = httpx.AsyncClient(follow_redirects=True, verify=False,
                               timeout=httpx.Timeout(15, read=20, connect=8))

    async def open_next(start: int):
        for i in range(start, len(sts)):
            s = sts[i]
            headers = output.stream_headers(s)
            headers.setdefault("User-Agent", DEFAULT_UA)
            try:
                req = client.build_request("GET", s["url"], headers=headers)
                resp = await client.send(req, stream=True)
                if resp.status_code != 200:
                    await resp.aclose()
                    continue
                return i, resp
            except httpx.HTTPError:
                continue
        return None, None

    idx, resp = await open_next(0)
    if resp is None:
        await client.aclose()
        raise HTTPException(502, "no working stream")
    ctype = resp.headers.get("content-type", "")
    if "mpegurl" in ctype.lower() or resp.url.path.lower().endswith(".m3u8"):
        # HLS playlists reference relative segments; hand the player the real URL instead
        url = str(resp.url)
        await resp.aclose()
        await client.aclose()
        return RedirectResponse(url, status_code=302)

    async def body():
        nonlocal idx, resp
        failovers = 0
        try:
            while resp is not None:
                try:
                    async for chunk in resp.aiter_raw(64 * 1024):
                        yield chunk
                    break  # upstream ended cleanly
                except httpx.HTTPError:
                    await resp.aclose()
                    failovers += 1
                    if failovers > 3:
                        break
                    idx, resp = await open_next((idx or 0) + 1)
        finally:
            if resp is not None:
                await resp.aclose()
            await client.aclose()

    return StreamingResponse(body(), media_type=ctype or "video/mp2t")
