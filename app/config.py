import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "aggregator.db"
EPG_CACHE_DIR = DATA_DIR / "epg-cache"
OUTPUT_DIR = DATA_DIR / "output"

# Optional HTTP basic auth for the admin UI/API (user "admin").
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
FFPROBE = os.environ.get("FFPROBE", "ffprobe")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")


def ensure_dirs() -> None:
    for d in (DATA_DIR, EPG_CACHE_DIR, OUTPUT_DIR):
        d.mkdir(parents=True, exist_ok=True)
