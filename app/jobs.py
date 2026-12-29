"""Background work: one job at a time, plus a scheduler that queues due refreshes."""
import logging
import queue
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import ai, db, epg, merge, output, plex, probe, sources

log = logging.getLogger(__name__)

_queue: "queue.Queue[tuple[str, tuple]]" = queue.Queue()
_queued: set[tuple[str, tuple]] = set()
_lock = threading.Lock()
state = {"current": None, "started": None, "last": None, "log": []}


def _note(msg: str) -> None:
    log.info(msg)
    state["log"] = (state["log"] + [f"{datetime.now().strftime('%H:%M:%S')} {msg}"])[-50:]


def rebuild_outputs() -> dict:
    """Merge channels, match EPG and write the guide file. Cheap enough to run often."""
    r = merge.rebuild_channels()
    m = epg.auto_match()
    g = merge.merge_by_guide()
    chans = output.output_channels()
    b = epg.build(chans)
    _note(f"channels {r['channels']} (new {r['created']}, merged by guide {g['merged']}), EPG matched {m['matched']}, "
          f"guide {b['programmes']} programmes")
    if db.setting("plex_enabled"):
        plex.refresh(chans)
        enqueue("plex_sync")
    return {"merge": r, "epg_match": m, "guide_merge": g, "epg": b}


def refresh_source(source_id: int) -> dict:
    res = sources.refresh_source(source_id)
    _note(f"source {source_id}: " + (f"{res['streams']} streams" if res["ok"] else f"failed: {res['error']}"))
    return res


def refresh_epg(epg_id: int) -> dict:
    res = epg.refresh_epg_source(epg_id)
    _note(f"guide {epg_id}: " + (f"{res['channels']} channels, {res['programmes']} programmes"
                                if res["ok"] else f"failed: {res['error']}"))
    return res


def refresh_all() -> None:
    for s in db.q("SELECT id FROM sources WHERE enabled=1"):
        refresh_source(s["id"])
    merge.rebuild_channels()
    for e in db.q("SELECT id FROM epg_sources WHERE enabled=1"):
        refresh_epg(e["id"])
    rebuild_outputs()


def test_streams(scope: str = "enabled") -> None:
    ids = probe.streams_to_test(scope)
    _note(f"testing {len(ids)} streams")
    try:
        res = probe.test_streams(ids)
    finally:
        # written when the run ends, so a run cut off by a restart is started again
        _mark("last_test")
    _note(f"tests done: {res['ok']} ok, {res['dead']} dead")
    rebuild_outputs()


def test_channel(channel_id: int) -> None:
    ids = [r["id"] for r in db.q("SELECT id FROM streams WHERE channel_id=? AND active=1", (channel_id,))]
    probe.test_streams(ids)
    _note(f"tested channel {channel_id}: {len(ids)} streams")


def channel_stream_ids(channel_ids) -> list[int]:
    """Active streams of the given channels, least recently checked first."""
    if not channel_ids:
        return []
    marks = ",".join("?" * len(channel_ids))
    return [r["id"] for r in db.q(
        f"SELECT id FROM streams WHERE active=1 AND channel_id IN ({marks}) "
        "ORDER BY checked_at IS NOT NULL, checked_at, source_id", list(channel_ids))]


def test_channels(channel_ids: tuple[int, ...]) -> None:
    ids = channel_stream_ids(channel_ids)
    _note(f"testing {len(ids)} streams of {len(channel_ids)} selected channels")
    res = probe.test_streams(ids)
    _note(f"selected channels tested: {res['ok']} ok, {res['dead']} dead")
    rebuild_outputs()


def ai_suggest(instruction: str = "") -> None:
    _note("asking the AI assistant for channel suggestions")
    try:
        res = ai.generate(instruction)
    except ai.AIError as e:
        _note(f"AI suggestions failed: {e}")
        return
    _note(f"AI suggestions: {res['added']} for {res['channels']} channels"
          + (f" ({res['skipped']} invalid skipped)" if res["skipped"] else ""))


def plex_sync() -> None:
    res = plex.sync()
    if res and "error" in res:
        _note(f"Plex sync failed: {res['error']}")
    elif res and res["pushed"]:
        _note(f"Plex updated: {res['added']} channels added, {res['removed']} removed")


JOBS = {
    "plex_sync": plex_sync,
    "ai_suggest": ai_suggest,
    "rebuild": rebuild_outputs,
    "refresh_source": refresh_source,
    "refresh_epg": refresh_epg,
    "refresh_all": refresh_all,
    "test_streams": test_streams,
    "test_channel": test_channel,
    "test_channels": test_channels,
}


def enqueue(name: str, *args) -> bool:
    key = (name, args)
    with _lock:
        if key in _queued:
            return False
        _queued.add(key)
    _queue.put(key)
    return True


def pending() -> list[str]:
    with _lock:
        return [n for n, _ in _queued]


def _worker() -> None:
    while True:
        name, args = _queue.get()
        state["current"], state["started"] = name, time.time()
        try:
            JOBS[name](*args)
        except Exception:
            _note(f"{name} crashed: {traceback.format_exc().splitlines()[-1]}")
            log.exception("job %s failed", name)
        finally:
            with _lock:
                _queued.discard((name, args))
            state["current"], state["last"] = None, name
            if _queue.empty():
                state["started"] = None


def _mark(key: str) -> None:
    db.run("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           ("_" + key, f'"{sources.now_iso()}"'))


def _last(key: str) -> datetime | None:
    row = db.one("SELECT value FROM settings WHERE key=?", ("_" + key,))
    return _ts(row["value"].strip('"')) if row else None


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _due(last: str | None, hours: float) -> bool:
    t = _ts(last)
    if t is None:
        return True  # never refreshed (e.g. first refresh cut off by a restart)
    if not hours or hours <= 0:
        return False
    return datetime.now(timezone.utc) - t >= timedelta(hours=hours)


def schedule_due() -> None:
    """Queue every refresh and stream test that is due. Runs every minute and right after startup."""
    changed = False
    for s in db.q("SELECT id, last_refresh, refresh_hours FROM sources WHERE enabled=1"):
        if _due(s["last_refresh"], s["refresh_hours"]):
            changed |= enqueue("refresh_source", s["id"])
    for e in db.q("SELECT id, last_refresh, refresh_hours FROM epg_sources WHERE enabled=1"):
        if _due(e["last_refresh"], e["refresh_hours"]):
            changed |= enqueue("refresh_epg", e["id"])
    if changed:
        enqueue("rebuild")
    if plex.due():
        enqueue("plex_sync")
    hours = float(db.setting("test_interval_hours") or 0)
    last = _last("last_test")
    if hours > 0 and (last is None or datetime.now(timezone.utc) - last >= timedelta(hours=hours)):
        enqueue("test_streams", "enabled")  # de-duplicated while queued or running


def _scheduler() -> None:
    time.sleep(5)
    while True:
        try:
            schedule_due()
        except Exception:
            log.exception("scheduler tick failed")
        time.sleep(60)


def start() -> None:
    threading.Thread(target=_worker, name="jobs", daemon=True).start()
    threading.Thread(target=_scheduler, name="scheduler", daemon=True).start()
