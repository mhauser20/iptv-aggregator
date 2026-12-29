"""What Plex sees: an HDHomeRun-style TV tuner with its own channel numbers and guide.

The lineup is worked out after each rebuild and stored, so the lineup, the guide file and the
channel map that plex.py sends always belong together.
"""
import asyncio
import hashlib
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from lxml import etree
from starlette.responses import StreamingResponse

from . import config, connections, db, output
from .parsers import DEFAULT_UA

log = logging.getLogger(__name__)

MAX_CHANNELS = 700  # the channel map is one request, and longer addresses are refused
PLACEHOLDER = timedelta(hours=4)
START_TIMEOUT = 15  # seconds without video before the next stream is tried
CHUNK = 64 * 1024
watching = 0  # streams open now; changed on the event loop only


# ---------------------------------------------------------------- lineup

def _choose(chans: list[dict], active: set[int]) -> tuple[list[dict], int]:
    """The channels to send, and how many the limit left out. Ones already in Plex go first."""
    groups = set(db.setting("plex_groups") or [])
    if groups:
        chans = [c for c in chans if (c["group_title"] or "Uncategorized") in groups]
    limit = min(MAX_CHANNELS, max(1, int(db.setting("plex_max_channels") or 480)))
    ranked = sorted(chans, key=lambda c: (c["id"] not in active, c["number"]))
    return ranked[:limit], max(0, len(ranked) - limit)


def _number(chosen: list[dict], numbers: dict[int, int]) -> dict[int, int]:
    """Give every chosen channel a number. Known ones stay; numbers set by hand win."""
    numbers = dict(numbers)
    owner = {n: cid for cid, n in numbers.items()}
    by_hand = {r["id"]: r["number"] for r in db.q("SELECT id, number FROM channels WHERE number > 0")}
    claimed: set[int] = set()
    for c in chosen:
        n = by_hand.get(c["id"])
        if not n or n in claimed:
            continue
        claimed.add(n)
        if owner.get(n) != c["id"]:
            if n in owner:
                del numbers[owner[n]]
            owner.pop(numbers.get(c["id"]), None)
            numbers[c["id"]], owner[n] = n, c["id"]
    for c in chosen:
        if c["id"] not in numbers:
            n = c["number"]
            while n in owner:
                n += 1
            numbers[c["id"]], owner[n] = n, c["id"]
    return numbers


def refresh(chans: list[dict]) -> dict:
    """Update the stored lineup and the guide file from the playlist's channels."""
    rows = db.q("SELECT * FROM plex_channels")
    chosen, left_out = _choose(chans, {r["channel_id"] for r in rows if r["active"]})
    numbers = _number(chosen, {r["channel_id"]: r["number"] for r in rows})
    ids = {c["id"] for c in chosen}
    with db.transaction() as conn:
        conn.execute("DELETE FROM plex_channels")
        conn.executemany("INSERT INTO plex_channels(channel_id, number, active) VALUES(?,?,?)",
                         [(cid, n, int(cid in ids)) for cid, n in numbers.items()])
    changed = _write_guide(sorted(({**c, "number": numbers[c["id"]]} for c in chosen), key=lambda c: c["number"]))
    return {"channels": len(chosen), "left_out": left_out, "guide_changed": changed}


def numbers() -> list[int]:
    return [r["number"] for r in db.q("SELECT number FROM plex_channels WHERE active=1 ORDER BY number")]


def tuner_count() -> int:
    fixed = int(db.setting("plex_tuners") or 0)
    if fixed > 0:
        return fixed
    return max(1, db.one("SELECT COALESCE(SUM(MAX(1, COALESCE(max_connections, 1))), 0) AS n "
                         "FROM sources WHERE enabled=1")["n"])


def discover(base: str, device_id: str) -> dict:
    return {"FriendlyName": "IPTV Aggregator", "Manufacturer": "Silicondust", "ModelNumber": "HDTC-2US",
            "FirmwareName": "hdhomeruntc_atsc", "FirmwareVersion": "20200101", "DeviceID": device_id,
            "DeviceAuth": "iptv-aggregator", "BaseURL": base, "LineupURL": f"{base}/lineup.json",
            "TunerCount": tuner_count()}


def device_xml(base: str, device_id: str) -> bytes:
    root = etree.Element("root", xmlns="urn:schemas-upnp-org:device-1-0")
    ver = etree.SubElement(root, "specVersion")
    etree.SubElement(ver, "major").text, etree.SubElement(ver, "minor").text = "1", "0"
    etree.SubElement(root, "URLBase").text = base
    dev = etree.SubElement(root, "device")
    for tag, text in (("deviceType", "urn:schemas-upnp-org:device:MediaServer:1"),
                      ("friendlyName", "IPTV Aggregator"), ("manufacturer", "Silicondust"),
                      ("modelName", "HDTC-2US"), ("modelNumber", "HDTC-2US"), ("serialNumber", device_id),
                      ("UDN", f"uuid:{device_id}")):
        etree.SubElement(dev, tag).text = text
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def lineup(base: str) -> list[dict]:
    rows = db.q("""SELECT p.number, c.name, (SELECT MAX(s.height) FROM streams s
                          WHERE s.channel_id=c.id AND s.active=1) AS height
                   FROM plex_channels p JOIN channels c ON c.id=p.channel_id WHERE p.active=1 ORDER BY p.number""")
    return [{"GuideNumber": str(r["number"]), "GuideName": r["name"], "URL": f"{base}/auto/v{r['number']}",
             **({"HD": 1} if (r["height"] or 0) >= 700 else {})} for r in rows]


# ---------------------------------------------------------------- guide

def guide_path():
    return config.OUTPUT_DIR / "plex.xml"


def _digest(xml: bytes) -> bytes:
    return hashlib.blake2b(xml, digest_size=8).digest()


def _write_guide(chans: list[dict]) -> bool:
    """Write plex.xml from the finished epg.xml. True when it has something that the last one didn't;
    programmes that only expired don't count."""
    number = {c["tvg_id"]: str(c["number"]) for c in chans}
    path, index = guide_path(), config.OUTPUT_DIR / "plex.idx"
    seen: set[bytes] = set()
    has_guide: set[str] = set()
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as out:
        out.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="iptv-aggregator">\n')
        for c in chans:
            el = etree.Element("channel", id=str(c["number"]))
            for name in (c["name"], str(c["number"])):
                etree.SubElement(el, "display-name").text = name
            if c.get("logo"):
                etree.SubElement(el, "icon", src=c["logo"])
            xml = etree.tostring(el, encoding="UTF-8")
            seen.add(_digest(xml))
            out.write(xml + b"\n")
        with open(config.OUTPUT_DIR / "epg.xml", "rb") as src:
            for _, el in etree.iterparse(src, events=("end",), tag="programme", huge_tree=True):
                n = number.get(el.get("channel"))
                if n:
                    el.set("channel", n)
                    el.tail = None
                    xml = etree.tostring(el, encoding="UTF-8")
                    has_guide.add(n)
                    seen.add(_digest(xml))
                    out.write(xml + b"\n")
                el.clear()
                while el.getprevious() is not None:
                    del el.getparent()[0]
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        first = now - timedelta(hours=now.hour % 4)
        blocks = int(max(1.0, float(db.setting("epg_days_future") or 7)) * 24 // 4)
        for c in chans:
            if str(c["number"]) in has_guide:
                continue
            for i in range(blocks):
                start = first + i * PLACEHOLDER
                el = etree.Element("programme", start=f"{start:%Y%m%d%H%M%S} +0000",
                                   stop=f"{start + PLACEHOLDER:%Y%m%d%H%M%S} +0000", channel=str(c["number"]))
                etree.SubElement(el, "title").text = c["name"]
                etree.SubElement(el, "desc").text = "No guide data for this channel."
                out.write(etree.tostring(el, encoding="UTF-8") + b"\n")
        out.write(b"</tv>\n")
    old = index.read_bytes() if index.exists() else b""
    before = {old[i:i + 8] for i in range(0, len(old), 8)}
    tmp.replace(path)  # in one step: Plex must never read half a guide
    index.write_bytes(b"".join(seen))
    return not seen <= before


# ---------------------------------------------------------------- watching

def _sources(number: int) -> tuple[list[dict], dict[int, int]]:
    row = db.one("SELECT channel_id FROM plex_channels WHERE number=? AND active=1", (number,))
    limits = {r["id"]: r["max_connections"] for r in db.q("SELECT id, max_connections FROM sources")}
    return (output.channel_streams(row["channel_id"]) if row else []), limits


class Relay:
    """One viewer: an ffmpeg process that repackages the channel as MPEG-TS, and its provider connection."""

    def __init__(self, streams: list[dict], limits: dict[int, int]):
        self.streams, self.limits = streams, limits
        self.next = 0
        self.proc: asyncio.subprocess.Process | None = None
        self.source: int | None = None
        self.busy = False  # the last round found a source without a free connection

    async def _take(self, source_id: int) -> bool:
        cancelled = threading.Event()
        taking = asyncio.ensure_future(asyncio.to_thread(
            connections.take_for_viewer, source_id, self.limits.get(source_id), cancelled))
        try:
            return await asyncio.shield(taking)
        except asyncio.CancelledError:
            cancelled.set()
            taking.add_done_callback(lambda t: t.result() and connections.release_viewer(source_id))
            raise

    async def _start(self, s: dict) -> None:
        headers = output.stream_headers(s)
        ua = next((v for k, v in headers.items() if k.lower() == "user-agent"), DEFAULT_UA)
        rest = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if k.lower() != "user-agent")
        http = s["url"].lower().startswith(("http://", "https://"))
        self.proc = await asyncio.create_subprocess_exec(
            config.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-fflags", "+genpts",
            "-analyzeduration", "3000000", "-probesize", "5000000",
            *(("-rw_timeout", "15000000", "-user_agent", ua) if http else ()),
            *(("-headers", rest) if http and rest else ()),
            "-i", s["url"], "-map", "0:v:0?", "-map", "0:a?", "-c", "copy", "-ignore_unknown",
            "-f", "mpegts", "pipe:1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

    async def _read(self) -> bytes:
        try:
            return await asyncio.wait_for(self.proc.stdout.read(CHUNK), START_TIMEOUT)
        except asyncio.TimeoutError:
            return b""

    async def stop(self) -> None:
        proc, self.proc = self.proc, None
        source, self.source = self.source, None
        try:
            if proc:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                await proc.wait()
        finally:
            if source is not None:
                connections.release_viewer(source)

    async def open(self) -> bytes:
        """Try each stream once, starting after the last one used. Returns its first data, or nothing."""
        self.busy = False
        for _ in self.streams:
            s = self.streams[self.next % len(self.streams)]
            self.next += 1
            if not await self._take(s["source_id"]):
                self.busy = True
                continue
            self.source = s["source_id"]
            await self._start(s)
            if data := await self._read():
                return data
            log.warning("Plex: stream %s gave no video, trying the next one", s["id"])
            await self.stop()
        return b""

    async def body(self, data: bytes):
        short = 0
        while data:
            began = time.monotonic()
            while data:
                yield data
                data = await self._read()
            await self.stop()
            # a stream that keeps ending at once must not loop forever
            short = short + 1 if time.monotonic() - began < 10 else 0
            if short < 3:
                data = await self.open()


class TunerResponse(StreamingResponse):
    """Stops ffmpeg and frees the connection however the answer ends, even before the first byte."""

    def __init__(self, relay: Relay, first: bytes):
        super().__init__(relay.body(first), media_type="video/mp2t", headers={"Cache-Control": "no-store"})
        self.relay = relay

    async def __call__(self, scope, receive, send):
        global watching
        watching += 1
        try:
            await super().__call__(scope, receive, send)
        finally:
            watching -= 1
            await asyncio.shield(self.relay.stop())


async def watch(number: int) -> tuple[TunerResponse | None, str]:
    """(answer, "") or (None, HDHomeRun's error text)."""
    streams, limits = await asyncio.to_thread(_sources, number)
    if not streams:
        return None, "801 Unknown Channel"
    relay = Relay(streams, limits)
    try:
        first = await relay.open()
    except BaseException:
        await asyncio.shield(relay.stop())
        raise
    if first:
        return TunerResponse(relay, first), ""
    return None, "805 All Tuners In Use" if relay.busy else "807 No Video Data"
