"""Channel-name normalization used to decide which streams are the same channel.

"US: CNN HD", "|US| CNN FHD", "CNN (1080p)" and "cnn" all normalize to "cnn".
"""
import re
import unicodedata

# Country / language / region tags as providers write them in front of a name:
# "US:", "US |", "|US|", "[US]", "US -", "USA:", "UK ▎". Only known tags are
# stripped so "SKY: ..." or "ABC - ..." keep their meaning.
COUNTRY_TAGS = set("""
ad ae af ag al am ao ar at au az ba bb bd be bf bg bh bi bj bn bo br bs bt bw by bz ca cd cf cg
ch ci cl cm cn co cr cu cv cy cz de dj dk dm do dz ec ee eg er es et fi fj fr ga gb gd ge gh gm gn
gq gr gt gw gy hk hn hr ht hu id ie il in iq ir is it jm jo jp ke kg kh km kn kp kr kw kz la lb lc
li lk lr ls lt lu lv ly ma mc md me mg mk ml mm mn mo mr mt mu mv mw mx my mz na ne ng ni nl no np
nz om pa pe pg ph pk pl pr ps pt py qa ro rs ru rw sa sc sd se sg si sk sl sm sn so sr ss sv sy sz
td tg th tj tl tm tn tr tt tw tz ua ug uk us uy uz ve vn ye za zm zw
usa can gbr deu fra ita esp prt nld bel che aut pol swe nor dnk fin irl aus nzl ind pak bra arg mex
tur gre rus ukr rou bgr srb hrv bih alb mkd cze svk hun
arb ara latam lat exyu exyug yu afr asia eu euro int intl nordic scandi
en eng spa fre ger dut por
""".split())

_PREFIX_RE = re.compile(
    r"^\s*(?:[\[\(|]\s*)?([a-z]{2,6})(?:\s*[\]\)|])?\s*(?:[:|\-▎•»]+|(?<=[\]\)|]))\s*", re.I
)

# Quality / technical noise that doesn't change which channel it is.
_NOISE_WORDS = {
    "hd", "fhd", "uhd", "sd", "hq", "lq", "4k", "8k", "2k", "hdr", "hdr10",
    "hevc", "h264", "h265", "x264", "x265", "avc", "mpeg2", "aac", "ac3",
    "1080p", "1080i", "720p", "576p", "576i", "480p", "2160p", "50fps", "60fps", "25fps", "30fps",
    "backup", "bk", "raw", "multiaudio", "geoblocked",
}

_BRACKETED_RE = re.compile(r"[\[\(\{]([^\]\)\}]*)[\]\)\}]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9+]+")


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def strip_prefix(name: str) -> str:
    # strip repeatedly: "|EU| UK: BBC One" -> "BBC One"
    for _ in range(3):
        m = _PREFIX_RE.match(name)
        if not m or m.group(1).lower() not in COUNTRY_TAGS or len(name) <= m.end():
            break
        name = name[m.end():]
    return name


_LOOSE_WORDS = {"the", "channel", "tv", "television", "network", "east"}


def normalize(name: str, strip_country_prefix: bool = True, loose: bool = False) -> str:
    """loose=True also ignores words like "channel"/"tv"/"network"; used only as a
    fallback when matching guide channels, never for merging streams."""
    s = _strip_accents(name or "").strip()
    if strip_country_prefix:
        s = strip_prefix(s)
    s = s.lower()
    # Keep bracketed text unless it is only noise, e.g. "(East)" matters, "(HD)" doesn't.
    s = _BRACKETED_RE.sub(lambda m: " " + m.group(1) + " ", s)
    s = s.replace("&", " and ")
    s = re.sub(r"\+\s*(\d)", r" plus\1 ", s)  # "+1" timeshift channels stay distinct
    tokens = [t for t in _NON_ALNUM_RE.split(s) if t]
    strong = [t for t in tokens if t not in _NOISE_WORDS] or tokens
    if loose:
        strong = [t for t in strong if t not in _LOOSE_WORDS] or strong
    return "".join(strong)


def normalize_tvg_id(tvg_id: str) -> str:
    t = (tvg_id or "").strip().lower()
    if t in {"", "none", "null", "n/a", "na", "0", "-", "unknown", "no-epg", "noepg"}:
        return ""
    return t


def clean_display_name(name: str, strip_country_prefix: bool = True) -> str:
    """A tidy human name for a merged channel: drop prefix and quality tags."""
    s = (name or "").strip()
    if strip_country_prefix:
        s = strip_prefix(s)
    s = re.sub(
        r"[\s\-|]*[\[\(]?\b(?:F?HD|UHD|SD|4K|8K|HEVC|H\.?26[45]|1080[pi]|720p|2160p|50fps|60fps|HDR)\b[\]\)]?",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"\s{2,}", " ", s).strip(" -|:")
    return s or (name or "").strip()


def slug(name: str) -> str:
    s = _strip_accents(name).lower()
    s = re.sub(r"[^a-z0-9]+", ".", s).strip(".")
    return s or "channel"
