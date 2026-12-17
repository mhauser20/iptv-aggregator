"""Stream health checks with ffprobe: is it up, and what resolution/fps/codec.

Providers cap concurrent connections per account, so each source has its own
limit (sources.max_connections) on top of the global worker count.
"""
import json
import logging
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from . import config, db
from .parsers import DEFAULT_UA
from .sources import now_iso

log = logging.getLogger(__name__)

_source_locks: dict[int, threading.Semaphore] = {}
_locks_guard = threading.Lock()
progress = {"running": False, "total": 0, "done": 0, "ok": 0, "dead": 0}


def _source_sem(source_id: int, limit: int) -> threading.Semaphore:
    with _locks_guard:
        sem = _source_locks.get(source_id)
        if sem is None or getattr(sem, "_limit", None) != limit:
            sem = threading.Semaphore(max(1, limit))
            sem._limit = limit  # type: ignore[attr-defined]
            _source_locks[source_id] = sem
        return sem


def _fps(rate: str | None) -> float | None:
    if not rate or rate in ("0/0", "0"):
        return None
    try:
        if "/" in rate:
            n, d = rate.split("/")
            return round(float(n) / float(d), 2) if float(d) else None
        return round(float(rate), 2)
    except ValueError:
        return None


def ffprobe(url: str, headers: dict, timeout: int) -> dict:
    hdrs = {k: v for k, v in (headers or {}).items() if k.lower() != "user-agent"}
    ua = next((v for k, v in (headers or {}).items() if k.lower() == "user-agent"), DEFAULT_UA)
    cmd = [
        config.FFPROBE, "-v", "error", "-hide_banner",
        "-print_format", "json", "-show_streams", "-show_format",
        "-analyzeduration", "5000000", "-probesize", "5000000",
        "-rw_timeout", str(timeout * 1_000_000),
        "-user_agent", ua,
    ]
    if hdrs:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())]
    cmd.append(url)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 10)
    except subprocess.TimeoutExpired:
        return {"status": "dead", "error": "timed out"}
    except FileNotFoundError:
        return {"status": "unknown", "error": "ffprobe not installed"}
    if p.returncode != 0:
        err = (p.stderr or "").strip().splitlines()
        return {"status": "dead", "error": (err[-1] if err else f"ffprobe exit {p.returncode}")[:300]}
    try:
        data = json.loads(p.stdout or "{}")
    except ValueError:
        return {"status": "dead", "error": "unreadable ffprobe output"}
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video and not audio:
        return {"status": "dead", "error": "no audio or video"}
    br = data.get("format", {}).get("bit_rate")
    return {
        "status": "ok",
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "fps": (_fps(video.get("avg_frame_rate")) or _fps(video.get("r_frame_rate"))) if video else None,
        "vcodec": video.get("codec_name") if video else None,
        "acodec": audio.get("codec_name") if audio else None,
        "bitrate": int(br) if br and str(br).isdigit() else None,
        "error": None,
    }


def test_stream(stream_id: int) -> dict:
    s = db.one(
        "SELECT s.*, src.max_connections, src.user_agent AS source_ua FROM streams s "
        "JOIN sources src ON src.id=s.source_id WHERE s.id=?",
        (stream_id,),
    )
    if not s:
        return {"status": "unknown", "error": "not found"}
    headers = json.loads(s["headers"] or "{}")
    if s["source_ua"] and not any(k.lower() == "user-agent" for k in headers):
        headers["User-Agent"] = s["source_ua"]
    timeout = int(db.setting("test_timeout_seconds") or 20)
    with _source_sem(s["source_id"], s["max_connections"] or 1):
        res = ffprobe(s["url"], headers, timeout)
    if res["status"] == "ok":
        db.run(
            """UPDATE streams SET status='ok', width=?, height=?, fps=?, vcodec=?, acodec=?,
               bitrate=?, checked_at=?, check_error=NULL, fail_count=0 WHERE id=?""",
            (res["width"], res["height"], res["fps"], res["vcodec"], res["acodec"],
             res["bitrate"], now_iso(), stream_id),
        )
    elif res["status"] == "dead":
        db.run(
            "UPDATE streams SET status='dead', checked_at=?, check_error=?, "
            "fail_count=fail_count+1 WHERE id=?",
            (now_iso(), res["error"], stream_id),
        )
    db.close_thread_connection()
    return res


def test_streams(stream_ids: list[int]) -> dict:
    workers = int(db.setting("test_workers") or 4)
    progress.update(running=True, total=len(stream_ids), done=0, ok=0, dead=0)
    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            for res in ex.map(test_stream, stream_ids):
                progress["done"] += 1
                if res["status"] == "ok":
                    progress["ok"] += 1
                elif res["status"] == "dead":
                    progress["dead"] += 1
    finally:
        progress["running"] = False
    return dict(progress)


def streams_to_test(scope: str = "enabled") -> list[int]:
    """scope: enabled (streams of enabled channels), all (every active stream), untested."""
    if scope == "all":
        sql = "SELECT s.id FROM streams s WHERE s.active=1 AND s.channel_id IS NOT NULL"
    elif scope == "untested":
        sql = ("SELECT s.id FROM streams s JOIN channels c ON c.id=s.channel_id "
               "WHERE s.active=1 AND c.enabled=1 AND s.checked_at IS NULL")
    else:
        sql = ("SELECT s.id FROM streams s JOIN channels c ON c.id=s.channel_id "
               "WHERE s.active=1 AND c.enabled=1")
    # spread load across sources so one provider isn't hammered back-to-back
    return [r["id"] for r in db.q(sql + " ORDER BY s.checked_at IS NOT NULL, s.checked_at, s.source_id")]
