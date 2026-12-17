"""Category rules: map every provider's category names onto one set of output
groups, suggest groupings, and keep the user's group order."""
import re
import unicodedata
from collections import defaultdict

from . import db
from .normalize import COUNTRY_TAGS, _strip_accents, clean_display_name, normalize

DROP = object()  # sentinel: streams in this category are left out


class Rules:
    def __init__(self, rows: list[dict]):
        self.rules = []
        for r in rows:
            if r["match_type"] == "regex":
                try:
                    rx = re.compile(r["pattern"], re.I)
                except re.error:
                    continue
                test = rx.search
            else:
                pat = r["pattern"]
                test = (lambda name, pat=pat: name == pat)
            self.rules.append((r["source_id"], test, DROP if r["action"] == "drop" else r["target_group"], r["id"]))
        self._cache: dict[tuple[int, str], object] = {}

    def resolve(self, source_id: int, category: str):
        """Output group for a provider category, or DROP."""
        key = (source_id, category or "")
        if key not in self._cache:
            out = category or ""
            for src, test, target, _ in self.rules:
                if (src is None or src == source_id) and test(category or ""):
                    out = target
                    break
            self._cache[key] = out
        return self._cache[key]

    def rule_for(self, source_id: int, category: str) -> int | None:
        for src, test, _, rid in self.rules:
            if (src is None or src == source_id) and test(category or ""):
                return rid
        return None


def load() -> Rules:
    return Rules(db.q("SELECT * FROM category_rules ORDER BY position, id"))


def validate(data: dict) -> dict:
    match_type = data.get("match_type", "exact")
    action = data.get("action", "map")
    pattern = (data.get("pattern") or "").strip() if match_type == "regex" else (data.get("pattern") or "")
    target = (data.get("target_group") or "").strip()
    if match_type not in ("exact", "regex") or action not in ("map", "drop"):
        raise ValueError("match_type must be exact or regex, action map or drop")
    if not pattern and match_type == "regex":
        raise ValueError("pattern required")
    if match_type == "regex":
        try:
            re.compile(pattern)
        except re.error as e:
            raise ValueError(f"bad regex: {e}")
    if action == "map" and not target:
        raise ValueError("target_group required for a map rule")
    src = data.get("source_id") or None
    return {"match_type": match_type, "action": action, "pattern": pattern,
            "target_group": target if action == "map" else "", "source_id": int(src) if src else None}


# ---------------------------------------------------------------- suggestions

def _tokens(name: str) -> list[str]:
    return re.findall(r"[a-z0-9+]+", _strip_accents(name).lower())


def suggestion_key(name: str, strip_country_prefix: bool) -> str:
    key = normalize(name, strip_country_prefix)
    if strip_country_prefix:
        # categories often write the country as a plain first word: "US Sports"
        toks = _tokens(clean_display_name(name, True))
        while len(toks) > 1 and toks[0] in COUNTRY_TAGS:
            toks = toks[1:]
        key = normalize(" ".join(toks), True) or key
    return key


def display_name(names: list[str], strip_country_prefix: bool) -> str:
    cleaned = []
    for n in names:
        c = clean_display_name(unicodedata.normalize("NFKC", n), strip_country_prefix)
        c = re.sub(r"[^\w\s&+'/-]", "", c, flags=re.UNICODE).strip()
        if strip_country_prefix:
            parts = c.split()
            while len(parts) > 1 and parts[0].lower() in COUNTRY_TAGS:
                parts = parts[1:]
            c = " ".join(parts)
        if c:
            cleaned.append(c)
    if not cleaned:
        return names[0]
    best = max(cleaned, key=lambda c: (sum(ch.islower() for ch in c), -len(c)))
    return best.title() if best.isupper() else best


def suggestions() -> list[dict]:
    """Groups of provider categories (not yet covered by a rule) that look like the same thing."""
    strip = bool(db.setting("strip_country_prefix"))
    rules = load()
    by_key: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for g in db.q("SELECT source_id, name, stream_count FROM groups WHERE stream_count > 0 AND enabled = 1"):
        if not g["name"] or rules.rule_for(g["source_id"], g["name"]) is not None:
            continue
        k = suggestion_key(g["name"], strip)
        if k:
            by_key[k][g["name"]] += g["stream_count"]
    out = []
    for k, cats in by_key.items():
        if len(cats) < 2:
            continue
        names = sorted(cats)
        out.append({"key": k, "target_group": display_name(names, strip), "categories": names,
                    "streams": sum(cats.values())})
    out.sort(key=lambda s: -s["streams"])
    return out


def accept(target_group: str, categories: list[str]) -> int:
    target_group = target_group.strip()
    if not target_group or not categories:
        raise ValueError("target_group and categories required")
    pos = (db.one("SELECT MAX(position) AS m FROM category_rules")["m"] or 0) + 1
    with db.transaction() as conn:
        for i, c in enumerate(dict.fromkeys(categories)):
            conn.execute(
                "INSERT INTO category_rules(position, match_type, pattern, action, target_group) "
                "VALUES(?, 'exact', ?, 'map', ?)", (pos + i, c, target_group))
    return len(categories)


# ---------------------------------------------------------------- group order

def group_positions() -> dict[str, int]:
    return {r["name"]: r["position"] for r in db.q("SELECT name, position FROM group_order")}


def set_group_order(names: list[str]) -> None:
    with db.transaction() as conn:
        conn.execute("DELETE FROM group_order")
        conn.executemany("INSERT OR IGNORE INTO group_order(name, position) VALUES(?, ?)",
                         [(n, i) for i, n in enumerate(names)])
