"""Watching channels in the web UI.

A *feed* is one channel being fetched from its provider: a thread that runs ffmpeg, which writes short
HLS files a browser can play. A *session* is one browser tile watching a feed. Sessions of the same
channel share a feed, so they use one provider connection. A feed ends with its last session.
"""
import hashlib
import logging
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import config, connections, db, output
from .parsers import DEFAULT_UA

log = logging.getLogger(__name__)

SESSION_TIMEOUT = 90   # hidden browser pages may run timers only once a minute
START_TIMEOUT = 30     # seconds until the first picture
STALL_TIMEOUT = 20     # seconds without new video before switching
STEADY_AFTER = 60      # seconds of playback after which earlier failures are forgotten
SCHEMES = {"http", "https", "rtmp", "rtmps", "rtsp", "rtp", "udp", "srt"}
SEGMENT = re.compile(r"\d{1,9}\.ts")
SHM = Path("/dev/shm")
SHM_NEEDED = 256 * 1024 * 1024

_lock = threading.RLock()
_feeds: dict[tuple, "Feed"] = {}
_sessions: dict[str, "Session"] = {}
_conversions = 0
_root: Path | None = None

_IN = re.compile(r"Stream #0:(\d+)\S*: Video: (.*)")
_MAPPED = re.compile(r"Stream #0:(\d+) -> #0:\d+ \((copy|.+ -> h264.*)\)")
_LINK = re.compile(r"\S+://\S+")
_ERROR = re.compile(r"Server returned|HTTP error|refused|timed out|Invalid data|No route|resolve|Input/output error|"
                    r"Immediate exit|unreachable|handshake|does not contain any stream|Unknown encoder|Error", re.I)


# ---------------------------------------------------------------- files

def _prefix() -> str:
    # tells this install's leftovers apart from another one's on the same machine
    return "iptvagg-" + hashlib.sha1(str(config.DATA_DIR).encode()).hexdigest()[:10] + "-"


def _new_dir() -> Path:
    global _root
    with _lock:
        if _root is None or not _root.is_dir():
            base = config.DATA_DIR / "live"
            try:
                if shutil.disk_usage(SHM).free >= SHM_NEEDED:
                    base = SHM  # memory: spares the disk from constant writing
            except OSError:
                pass
            base.mkdir(parents=True, exist_ok=True)
            _root = Path(tempfile.mkdtemp(prefix=_prefix(), dir=base))
        return Path(tempfile.mkdtemp(dir=_root))


def clean_leftovers() -> None:
    """Remove files of a run that was cut off. Only at start, before anything plays."""
    global _root
    for base in (SHM, config.DATA_DIR / "live"):
        for d in base.glob(_prefix() + "*"):
            shutil.rmtree(d, ignore_errors=True)
    _root = None


# ---------------------------------------------------------------- ffmpeg

def plays_in_browser(vcodec: str | None) -> bool:
    """True when the video can be copied, going by the codec recorded in the last test (unknown: try)."""
    return vcodec in (None, "", "h264")


def _copyable(video: str) -> bool:
    """The same from ffmpeg's own description, e.g. `h264 (High), yuv420p(tv, bt709), 1920x1080`."""
    return video.startswith("h264") and re.search(r"\byuvj?420p\b", video) is not None


def command(url: str, headers: dict, convert: bool, height: int, folder: Path) -> list[str]:
    cmd = [config.FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info",
           "-fflags", "+genpts+discardcorrupt", "-analyzeduration", "4000000", "-probesize", "5000000"]
    if urlsplit(url).scheme.lower() in ("http", "https"):
        ua = next((v for k, v in headers.items() if k.lower() == "user-agent"), DEFAULT_UA)
        rest = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if k.lower() != "user-agent")
        cmd += ["-rw_timeout", str(STALL_TIMEOUT * 1_000_000), "-user_agent", ua]
        if rest:
            cmd += ["-headers", rest]
    cmd += ["-i", url, "-sn", "-dn"]
    if convert:
        cmd += ["-vf", f"yadif=deint=interlaced,scale=-2:'min({height},ih)',format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "5M", "-bufsize", "10M",
                "-force_key_frames", "expr:gte(t,n_forced*2)"]
    else:
        cmd += ["-c:v", "copy"]
    return cmd + ["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "128k", "-af", "aresample=async=1000",
                  "-max_muxing_queue_size", "2048",
                  "-f", "hls", "-hls_time", "2", "-hls_list_size", "8", "-hls_delete_threshold", "2",
                  "-hls_flags", "delete_segments+append_list+discont_start+omit_endlist+temp_file",
                  "-hls_segment_filename", str(folder / "%d.ts"), str(folder / "live.m3u8")]


class Run:
    """One ffmpeg process and what it says about itself."""

    def __init__(self, cmd: list[str]):
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, text=True, errors="replace")
        self.video: dict[str, str] = {}
        self.wrong_choice: bool | None = None  # known once ffmpeg has chosen its video
        self.error = ""
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        in_input = True
        for line in self.proc.stderr:  # type: ignore[union-attr]
            line = line.strip()
            if line.startswith("Output #"):
                in_input = False
            if in_input and (m := _IN.search(line)):
                self.video[m[1]] = m[2]
            elif self.wrong_choice is None and (m := _MAPPED.search(line)) and m[1] in self.video:
                self.wrong_choice = (m[2] == "copy") != _copyable(self.video[m[1]])
            elif _ERROR.search(line):
                self.error = _reason(line)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self) -> None:
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(1)  # nothing is lost by killing it, and the next channel waits for this
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc.wait()
        self._reader.join(2)


def _reason(line: str) -> str:
    """ffmpeg's error without links (they hold the provider login) and without its own prefixes."""
    line = re.sub(r"^(\[[^\]]*\]\s*)+", "", line)
    line = _LINK.sub("the stream", line)
    return line.strip(" :.")[:160]


# ---------------------------------------------------------------- feeds

class Feed:
    def __init__(self, channel: dict, stream_id: int | None):
        self.channel, self.stream_id = channel, stream_id
        self.state, self.message = "starting", "Connecting"  # starting | playing | reconnecting | failed
        self.stream: dict | None = None
        self.converting = False
        self.folder = _new_dir()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._main, daemon=True, name=f"player-{channel['id']}")

    # -- what to play

    def _candidates(self) -> list[dict]:
        rows = output.channel_streams(self.channel["id"])
        if self.stream_id:
            return [s for s in rows if s["id"] == self.stream_id]
        # `rows` is already in the normal order; sorting keeps it within equal keys
        return sorted(rows, key=lambda s: (-(s["preference"] or 0), s["status"] == "dead",
                                           not plays_in_browser(s["vcodec"])))

    def _main(self) -> None:
        try:
            self._loop()
        except Exception:
            log.exception("player: channel %s", self.channel["id"])
            self._fail("Something went wrong on the server. Its log has the details.")
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)
            db.close_thread_connection()

    def _fail(self, message: str) -> None:
        self.state, self.message = "failed", message

    def _loop(self) -> None:
        failures, i, retried = 0, 0, False
        reasons: dict[int, str] = {}
        while not self.stopping.is_set():
            streams = self._candidates()
            if not streams:
                return self._fail("This channel has no stream to play.")
            s = streams[i % len(streams)]
            opened, played, reason = self._play(s)
            if self.stopping.is_set():
                return
            reasons[s["id"]] = f"{s['source_name']}: {reason}"
            if opened:
                log.info("player: %s from %s ended after %.0f s: %s", self.channel["name"], s["source_name"],
                         played, reason)
                self.state, self.message = "reconnecting", "The stream dropped. Reconnecting"
            if played >= STEADY_AFTER:
                failures, retried = 0, False
            if opened and not retried:
                retried = True  # a short hiccup: the same stream once more
            else:
                i, retried = i + 1, False
            failures += 1
            if failures >= (len(streams) if not opened and self.state == "starting" else max(4, len(streams) + 1)):
                return self._fail(". ".join(dict.fromkeys(reasons.values())) + ".")
            self.stopping.wait(min(failures, 4) * 0.5)

    # -- playing one stream; each returns (opened, seconds played, why it ended)

    def _play(self, s: dict) -> tuple[bool, float, str]:
        if urlsplit(s["url"]).scheme.lower() not in SCHEMES:
            return False, 0, "not a network stream"
        src = db.one("SELECT max_connections FROM sources WHERE id=?", (s["source_id"],))
        limit = max(1, (src or {}).get("max_connections") or 1)
        if not connections.take_for_viewer(s["source_id"], limit, self.stopping):
            return False, 0, (f"all {limit} connections are in use" if limit > 1 else "its 1 connection is in use") + \
                " (Max connections, on the Sources tab)"
        try:
            convert = not plays_in_browser(s["vcodec"])
            result = self._run(s, convert)
            if result is None and not self.stopping.is_set():  # the recorded codec was wrong
                result = self._run(s, not convert)
            return result or (False, 0, "its video can't be played")
        finally:
            connections.release_viewer(s["source_id"])

    def _run(self, s: dict, convert: bool) -> tuple[bool, float, str] | None:
        """None when ffmpeg finds that the video needs the other treatment."""
        if convert and not _take_conversion():
            return False, 0, "its video has to be converted, and the most conversions allowed in Settings " \
                             "are already running"
        run = None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)  # should something have cleaned it up
            height = int(db.setting("player_convert_height") or 720)
            run = Run(command(s["url"], output.stream_headers(s), convert, height, self.folder))
            return self._watch(run, s, convert)
        except FileNotFoundError:
            return False, 0, "ffmpeg is not installed"
        finally:
            if run:
                run.stop()
            if convert:
                _give_conversion()

    def _watch(self, run: Run, s: dict, convert: bool) -> tuple[bool, float, str] | None:
        playlist = self.folder / "live.m3u8"
        before = _written(playlist)
        t0 = changed = time.monotonic()
        seen, opened_at = before, None
        while not self.stopping.wait(0.25):
            alive, now, state = run.alive(), time.monotonic(), _written(playlist)
            if run.wrong_choice:
                return None
            if state != seen:
                seen, changed = state, now
            if opened_at is None and seen != before and (_segments(playlist) >= 2 or not alive):
                opened_at = now
                self.stream, self.converting = s, convert
                self.state, self.message = "playing", ""
            if not alive:
                run.stop()  # reads the rest of what it said
                why = run.error or "the stream ended"
                return opened_at is not None, now - (opened_at or now), why
            if opened_at is None and now - t0 > START_TIMEOUT:
                return False, 0, run.error or f"no video within {START_TIMEOUT} seconds"
            if opened_at is not None and now - changed > STALL_TIMEOUT:
                return True, changed - opened_at, "the stream stopped sending"
        return opened_at is not None, 0, "stopped"


def _written(playlist: Path) -> int:
    try:
        return playlist.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _segments(playlist: Path) -> int:
    try:
        return playlist.read_text().count("#EXTINF")
    except FileNotFoundError:
        return 0


def _take_conversion() -> bool:
    global _conversions
    most = int(db.setting("player_max_conversions") or 0)
    with _lock:
        if _conversions >= most:
            return False
        _conversions += 1
        return True


def _give_conversion() -> None:
    global _conversions
    with _lock:
        _conversions -= 1


# ---------------------------------------------------------------- sessions

class Session:
    def __init__(self, feed: Feed):
        self.id, self.feed, self.seen = secrets.token_urlsafe(12), feed, time.monotonic()

    def info(self) -> dict:
        feed = self.feed
        s = feed.stream or {}
        return {
            "id": self.id, "channel_id": feed.channel["id"], "stream_id": feed.stream_id,
            "name": feed.channel["name"], "state": feed.state, "message": feed.message,
            "playing": {"stream_id": s["id"], "source_name": s["source_name"], "stream_name": s["name"],
                        "height": s["height"], "vcodec": s["vcodec"], "converted": feed.converting} if s else None,
            "playlist": f"/api/player/sessions/{self.id}/live.m3u8",
        }


def start(channel_id: int, stream_id: int | None = None) -> dict | None:
    """A new session, or None when the channel (or its stream) doesn't exist."""
    channel = db.one("SELECT id, name FROM channels WHERE id=?", (channel_id,))
    if not channel or stream_id and not db.one("SELECT id FROM streams WHERE id=? AND channel_id=?",
                                               (stream_id, channel_id)):
        return None
    key = (channel_id, stream_id or None)
    with _lock:
        feed = _feeds.get(key)
        if feed is None or feed.stopping.is_set() or feed.state == "failed":
            feed = _feeds[key] = Feed(channel, stream_id or None)
            feed.thread.start()
        session = Session(feed)
        _sessions[session.id] = session
    _ensure_sweeper()
    return session.info()


def get(session_id: str) -> Session | None:
    with _lock:
        session = _sessions.get(session_id)
        if session:
            session.seen = time.monotonic()
        return session


def list_sessions() -> list[dict]:
    with _lock:
        return [s.info() for s in _sessions.values()]


def read_file(session_id: str, name: str) -> bytes | None:
    """The playlist or a piece of video, or None."""
    session = get(session_id)
    if not session or not (name == "live.m3u8" or SEGMENT.fullmatch(name)):
        return None
    try:
        return (session.feed.folder / name).read_bytes()
    except OSError:
        return None


def stop(session_id: str) -> bool:
    """Ends the session. When it was the feed's last one, returns after the provider connection is closed,
    so that the next channel can use it."""
    with _lock:
        session = _sessions.pop(session_id, None)
        if session is None:
            return False
        feed = session.feed
        if any(s.feed is feed for s in _sessions.values()):
            return True
        feed.stopping.set()
        for key in [k for k, f in _feeds.items() if f is feed]:
            del _feeds[key]
    feed.thread.join(8)
    return True


def stop_all() -> None:
    with _lock:
        feeds = {s.feed for s in _sessions.values()} | set(_feeds.values())
        _sessions.clear()
        _feeds.clear()
        for f in feeds:
            f.stopping.set()
    for f in feeds:
        f.thread.join(8)
    if _root:
        shutil.rmtree(_root, ignore_errors=True)


_sweeper: threading.Thread | None = None


def _ensure_sweeper() -> None:
    global _sweeper
    with _lock:
        if _sweeper is None or not _sweeper.is_alive():
            _sweeper = threading.Thread(target=_sweep, daemon=True, name="player-sweeper")
            _sweeper.start()


def _sweep() -> None:
    """Ends sessions of browsers that went away without a word. Runs only while there are sessions."""
    global _sweeper
    while True:
        time.sleep(min(5, SESSION_TIMEOUT / 4))
        with _lock:
            silent = [i for i, s in _sessions.items() if time.monotonic() - s.seen > SESSION_TIMEOUT]
            if not _sessions:
                _sweeper = None
                return
        for i in silent:
            stop(i)


# ---------------------------------------------------------------- remembered view

DEFAULT_VIEW = {"layout": 1, "channels": [], "sound": 0, "volume": 1.0}


def _view_key(user_id: int | None) -> str:
    return "_player_view" if user_id is None else f"_player_view:{user_id}"


def view(user_id: int | None = None, only_enabled: bool = False) -> dict:
    """While login is on each user has their own. It starts as the one that was shared before."""
    saved = db.setting(_view_key(user_id)) or db.setting("_player_view") or {}
    out = {**DEFAULT_VIEW, **saved}
    ids = [c for c in out["channels"] if c]
    names = {r["id"]: r["name"] for r in db.q(
        f"SELECT id, name FROM channels WHERE id IN ({','.join('?' * len(ids))}) AND enabled>=?",
        [*ids, int(only_enabled)])} if ids else {}
    # a channel that was merged away or deleted leaves its tile empty
    out["channels"] = [{"id": c, "name": names[c]} if c in names else None for c in out["channels"]]
    return out


def save_view(layout: int, channels: list[int | None], sound: int, volume: float,
              user_id: int | None = None) -> None:
    value = {"layout": layout, "channels": [c or None for c in channels][:layout],
             "sound": sound if 0 <= sound < layout else 0, "volume": min(1.0, max(0.0, volume))}
    db.save_internal(_view_key(user_id), value)
