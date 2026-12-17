"""XMLTV guide sources: download, index, match to channels, and build one merged guide."""
import gzip
import json
import logging
import shutil
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from lxml import etree

from . import config, db
from .normalize import normalize, normalize_tvg_id
from .parsers import DEFAULT_UA
from .sources import now_iso

log = logging.getLogger(__name__)


def cache_path(epg_source_id: int) -> Path:
    return config.EPG_CACHE_DIR / f"{epg_source_id}.xml"


def _open_xml(path: Path):
    with open(path, "rb") as f:
        magic = f.read(2)
    return gzip.open(path, "rb") if magic == b"\x1f\x8b" else open(path, "rb")


def download(epg_source_id: int) -> None:
    src = db.one("SELECT * FROM epg_sources WHERE id=?", (epg_source_id,))
    if not src:
        raise ValueError("EPG source not found")
    config.ensure_dirs()
    tmp = cache_path(epg_source_id).with_suffix(".tmp")
    url = src["url"]
    if url.startswith("file://"):
        shutil.copyfile(url[7:], tmp)
    else:
        with httpx.Client(headers={"User-Agent": DEFAULT_UA}, follow_redirects=True, verify=False,
                          timeout=httpx.Timeout(600, connect=20)) as c:
            with c.stream("GET", url) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_raw():
                        f.write(chunk)
    # httpx iter_raw keeps Content-Encoding: gzip bodies compressed; _open_xml sniffs either way
    tmp.replace(cache_path(epg_source_id))


def index(epg_source_id: int) -> dict:
    path = cache_path(epg_source_id)
    channels = []
    programmes = 0
    with _open_xml(path) as f:
        for _, el in etree.iterparse(f, events=("end",), tag=("channel", "programme"),
                                     recover=True, huge_tree=True):
            if el.tag == "channel":
                names = [d.text.strip() for d in el.findall("display-name") if d.text]
                icon = el.find("icon")
                channels.append((el.get("id") or "", names, icon.get("src", "") if icon is not None else ""))
            else:
                programmes += 1
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]
    with db.transaction() as conn:
        conn.execute("DELETE FROM epg_channels WHERE epg_source_id=?", (epg_source_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO epg_channels(epg_source_id, xml_id, display_names, icon) VALUES(?,?,?,?)",
            [(epg_source_id, cid, json.dumps(names), icon) for cid, names, icon in channels if cid],
        )
        conn.execute(
            "UPDATE epg_sources SET channel_count=?, programme_count=?, last_refresh=?, last_error=NULL WHERE id=?",
            (len(channels), programmes, now_iso(), epg_source_id),
        )
    return {"channels": len(channels), "programmes": programmes}


def refresh_epg_source(epg_source_id: int) -> dict:
    try:
        download(epg_source_id)
        return {"ok": True, **index(epg_source_id)}
    except Exception as e:
        log.warning("EPG source %s failed: %s", epg_source_id, e)
        db.run("UPDATE epg_sources SET last_error=?, last_refresh=? WHERE id=?",
               (str(e)[:500], now_iso(), epg_source_id))
        return {"ok": False, "error": str(e)}


def auto_match() -> dict:
    """Give every channel without a manual EPG choice the best guide channel.

    Order: exact tvg-id from any of the channel's streams (guide sources from the
    same provider first, then by priority), then normalized display-name.
    """
    strip = bool(db.setting("strip_country_prefix"))
    srcs = db.q("SELECT id, priority, origin_source_id FROM epg_sources WHERE enabled=1 "
                "ORDER BY priority DESC, id")
    if not srcs:
        return {"matched": 0}
    order = {s["id"]: i for i, s in enumerate(srcs)}
    by_id: dict[str, list[tuple[int, str]]] = defaultdict(list)
    by_name: dict[str, list[tuple[int, str]]] = defaultdict(list)
    by_loose: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for r in db.q("SELECT e.epg_source_id, e.xml_id, e.display_names FROM epg_channels e "
                  "JOIN epg_sources s ON s.id=e.epg_source_id WHERE s.enabled=1"):
        item = (r["epg_source_id"], r["xml_id"])
        by_id[r["xml_id"].strip().lower()].append(item)
        for n in json.loads(r["display_names"]):
            k = normalize(n, strip)
            if k:
                by_name[k].append(item)
            k = normalize(n, strip, loose=True)
            if k:
                by_loose[k].append(item)
    for lst in list(by_id.values()) + list(by_name.values()) + list(by_loose.values()):
        lst.sort(key=lambda it: order.get(it[0], 999))

    origin = {s["id"]: s["origin_source_id"] for s in srcs}
    streams_by_channel: dict[int, list[dict]] = defaultdict(list)
    for s in db.q("SELECT channel_id, source_id, tvg_id, name FROM streams "
                  "WHERE channel_id IS NOT NULL AND active=1"):
        streams_by_channel[s["channel_id"]].append(s)

    updates = []
    matched = 0
    for ch in db.q("SELECT id, name FROM channels WHERE epg_manual=0"):
        best = None
        how = None
        cands = []
        for s in streams_by_channel.get(ch["id"], []):
            t = normalize_tvg_id(s["tvg_id"])
            for it in by_id.get(t, []) if t else []:
                # prefer the guide that came with the same provider as the tvg-id
                cands.append((0 if origin.get(it[0]) == s["source_id"] else 1, order[it[0]], it))
        if cands:
            best, how = min(cands)[2], "tvg"
        else:
            raw = [ch["name"]] + [s["name"] for s in streams_by_channel.get(ch["id"], [])]
            for index_, loose in ((by_name, False), (by_loose, True)):
                for n in {normalize(x, strip, loose=loose) for x in raw}:
                    if index_.get(n):
                        it = index_[n][0]
                        if best is None or order[it[0]] < order[best[0]]:
                            best = it
                if best:
                    how = "loose" if loose else "name"
                    break
        if best:
            matched += 1
        updates.append((best[0] if best else None, best[1] if best else None, how, ch["id"]))
    with db.transaction() as conn:
        conn.executemany("UPDATE channels SET epg_source_id=?, epg_channel_id=?, epg_match=? WHERE id=?",
                         updates)
    return {"matched": matched, "channels": len(updates)}


def _parse_xmltv_time(s: str) -> datetime | None:
    s = (s or "").strip()
    try:
        base = datetime.strptime(s[:14], "%Y%m%d%H%M%S")
    except ValueError:
        return None
    tz = s[14:].strip()
    if tz and (tz[0] in "+-") and len(tz) >= 5:
        sign = 1 if tz[0] == "+" else -1
        off = timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5])) * sign
        return (base - off).replace(tzinfo=timezone.utc)
    return base.replace(tzinfo=timezone.utc)


def build(output_channels: list[dict], out_path: Path | None = None) -> dict:
    """Write the merged guide for the channels in the output playlist.

    output_channels: dicts with id, tvg_id (id written to the playlist), name, logo,
    epg_source_id, epg_channel_id.
    """
    config.ensure_dirs()
    out_path = out_path or (config.OUTPUT_DIR / "epg.xml")
    days_past = float(db.setting("epg_days_past") or 1)
    days_future = float(db.setting("epg_days_future") or 7)
    now = datetime.now(timezone.utc)
    lo, hi = now - timedelta(days=days_past), now + timedelta(days=days_future)

    wanted: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for ch in output_channels:
        if ch.get("epg_source_id") and ch.get("epg_channel_id"):
            wanted[ch["epg_source_id"]][ch["epg_channel_id"]].append(ch["tvg_id"])

    tmp = out_path.with_suffix(".tmp")
    written = 0
    with open(tmp, "wb") as out:
        out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n'
                  b'<tv generator-info-name="iptv-aggregator">\n')
        for ch in output_channels:
            el = etree.Element("channel", id=ch["tvg_id"])
            etree.SubElement(el, "display-name").text = ch["name"]
            if ch.get("logo"):
                etree.SubElement(el, "icon", src=ch["logo"])
            out.write(etree.tostring(el, encoding="UTF-8") + b"\n")
        for src_id, idmap in wanted.items():
            path = cache_path(src_id)
            if not path.exists():
                continue
            try:
                with _open_xml(path) as f:
                    for _, el in etree.iterparse(f, events=("end",), tag="programme",
                                                 recover=True, huge_tree=True):
                        targets = idmap.get(el.get("channel", ""))
                        if targets:
                            start = _parse_xmltv_time(el.get("start"))
                            stop = _parse_xmltv_time(el.get("stop")) or start
                            if start and stop and stop >= lo and start <= hi:
                                el.tail = None
                                for t in targets:
                                    el.set("channel", t)
                                    out.write(etree.tostring(el, encoding="UTF-8") + b"\n")
                                    written += 1
                        el.clear()
                        while el.getprevious() is not None:
                            del el.getparent()[0]
            except etree.XMLSyntaxError as e:
                log.warning("EPG source %s unreadable: %s", src_id, e)
        out.write(b"</tv>\n")
    tmp.replace(out_path)
    with open(out_path, "rb") as fi, gzip.open(str(out_path) + ".gz.tmp", "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo)
    Path(str(out_path) + ".gz.tmp").replace(str(out_path) + ".gz")
    return {"channels": len(output_channels), "programmes": written}
