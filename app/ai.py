"""AI assistant: ask Claude or a local / OpenAI-compatible model for suggestions to
hide, merge, regroup or rename channels. Nothing is applied until the user accepts."""
import json
import logging
import re
from typing import Any

import httpx

from . import db, merge

log = logging.getLogger(__name__)

ACTIONS = ("hide", "merge", "group", "rename")
DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
# models that accept the server-side refusal fallback parameter
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}

SYSTEM = """You help a person tidy the live TV channel list of their self-hosted IPTV aggregator.
Channels from several providers were merged automatically by name. You get the enabled channels
with id, name, group, stream count, best resolution and stream health.

Suggest changes, each with a short reason (under 15 words):
- "hide": junk or unwatchable channels: placeholders and separators (e.g. "#### SPORTS ####", "----"),
  test or info channels, channels whose streams are all dead, or anything the person's instruction asks to hide.
- "merge": two or more ids that are the same channel under different names (e.g. "CNN" and "CNN US HD").
  Never merge different feeds such as +1 timeshift, East/West, or different regional/local stations.
  List the id with the best name first.
- "group": move a channel to a better group. Prefer an existing group name. "value" is the group name.
- "rename": give a channel a clean name without quality tags, country prefixes or junk symbols,
  e.g. "US: ESPN FHD ᴿᴬᵂ" -> "ESPN". "value" is the new name. Skip if the name is already clean.

Be conservative: only suggest changes you are confident about. It is fine to return few or none.
Only use ids from the list. Reply with JSON only: {"suggestions": [{"action", "channel_ids", "value", "reason"}]}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "channel_ids": {"type": "array", "items": {"type": "integer"}},
                    "value": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["action", "channel_ids", "value", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["suggestions"],
    "additionalProperties": False,
}

progress: dict[str, Any] = {"running": False, "done": 0, "total": 0, "error": None, "added": 0}


class AIError(Exception):
    pass


# ---------------------------------------------------------------- providers

def configured() -> bool:
    return db.setting("ai_provider") in ("anthropic", "openai")


def _model() -> str:
    m = (db.setting("ai_model") or "").strip()
    if not m and db.setting("ai_provider") == "anthropic":
        return DEFAULT_CLAUDE_MODEL
    return m


def complete(system: str, user: str, max_tokens: int = 16000) -> str:
    """Send one request to the configured model and return its text reply."""
    provider = db.setting("ai_provider")
    model = _model()
    key = (db.setting("ai_api_key") or "").strip()
    if provider == "anthropic":
        return _claude(system, user, model, key, max_tokens)
    if provider == "openai":
        if not model:
            raise AIError("set a model name in Settings → AI assistant (e.g. llama3.1:8b)")
        return _openai(system, user, model, key, max_tokens)
    raise AIError("AI assistant is off: choose a provider in Settings → AI assistant")


def _claude(system: str, user: str, model: str, key: str, max_tokens: int) -> str:
    import anthropic

    base = (db.setting("ai_base_url") or "").strip() or None
    try:
        client = anthropic.Anthropic(api_key=key or None, base_url=base, timeout=300.0)
    except anthropic.AnthropicError as e:  # no key anywhere
        raise AIError(f"Claude: {e}") from e
    kwargs: dict[str, Any] = dict(
        model=model, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    )
    try:
        if model in _FALLBACK_MODELS:
            resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                               fallbacks="default", **kwargs)
        else:
            resp = client.messages.create(**kwargs)
    except anthropic.AuthenticationError as e:
        raise AIError("Claude rejected the API key") from e
    except anthropic.NotFoundError as e:
        raise AIError(f"Claude: unknown model {model}") from e
    except anthropic.RateLimitError as e:
        raise AIError("Claude: rate limited, try again in a minute") from e
    except anthropic.APIStatusError as e:
        raise AIError(f"Claude: {e.status_code} {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AIError(f"Claude: can't connect ({e})") from e
    if resp.stop_reason == "refusal":
        raise AIError("Claude declined this request")
    text = "".join(b.text for b in resp.content if b.type == "text")
    if resp.stop_reason == "max_tokens":
        log.warning("Claude reply hit max_tokens; lower AI batch size")
    return text


def _openai(system: str, user: str, model: str, key: str, max_tokens: int) -> str:
    base = ((db.setting("ai_base_url") or "").strip() or "http://localhost:11434/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    try:
        r = httpx.post(f"{base}/chat/completions", json=body, headers=headers, timeout=600)
    except httpx.HTTPError as e:
        raise AIError(f"can't reach {base}: {e}") from e
    if r.status_code >= 400:
        raise AIError(f"{base} answered {r.status_code}: {r.text[:300]}")
    try:
        return r.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise AIError(f"unexpected reply from {base}: {r.text[:300]}") from e


def test_connection() -> dict:
    text = complete("Reply with JSON only.", 'Reply with {"suggestions": []} and nothing else.', max_tokens=2000)
    return {"ok": True, "provider": db.setting("ai_provider"), "model": _model(), "reply": text[:200]}


# ---------------------------------------------------------------- suggestions

def _channels() -> list[dict]:
    return db.q(
        """SELECT c.id, c.name, c.group_title AS grp,
                  (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.active=1) AS streams,
                  (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS ok,
                  (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='dead') AS dead,
                  (SELECT MAX(height) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS height
           FROM channels c
           WHERE c.enabled=1 AND EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)
           ORDER BY c.group_title, c.name""")


def _line(c: dict) -> str:
    health = "ok" if c["ok"] else ("dead" if c["dead"] and c["dead"] >= c["streams"] else "untested")
    res = f"{c['height']}p" if c["height"] else "-"
    return f"{c['id']}\t{c['name']}\t{c['grp']}\t{c['streams']}\t{res}\t{health}"


def _parse(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text or "", re.S)  # small local models wrap JSON in prose
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return []
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    items = data.get("suggestions") if isinstance(data, dict) else None
    return [d for d in items if isinstance(d, dict)] if isinstance(items, list) else []


def validate(raw: list[dict], batch_ids: set[int]) -> tuple[list[dict], int]:
    """Keep well-formed suggestions about channels in the batch. Returns (kept, skipped)."""
    kept, seen, skipped = [], set(), 0
    for s in raw:
        action = str(s.get("action", "")).lower().strip()
        try:
            ids = [int(i) for i in (s.get("channel_ids") or [])]
        except (TypeError, ValueError):
            skipped += 1
            continue
        ids = list(dict.fromkeys(ids))  # de-duplicate, keep order
        value = str(s.get("value") or "").strip()[:200]
        reason = str(s.get("reason") or "").strip()[:300]
        ok = (action in ACTIONS and ids and set(ids) <= batch_ids
              and (action != "merge" or len(ids) >= 2)
              and (action not in ("group", "rename") or value)
              and (action == "merge" or len(ids) == 1 or action in ("hide", "group")))
        if not ok:
            skipped += 1
            continue
        if action in ("hide", "group") and len(ids) > 1:  # one row per channel, easier to review
            parts = [[i] for i in ids]
        else:
            parts = [ids]
        for p in parts:
            key = (action, tuple(p), value if action in ("group", "rename") else "")
            if key in seen:
                continue
            seen.add(key)
            kept.append({"action": action, "channel_ids": p, "value": "" if action in ("hide", "merge") else value,
                         "reason": reason})
    return kept, skipped


def generate(instruction: str = "") -> dict:
    """Ask the model about every enabled channel, in batches; replace pending suggestions."""
    chans = _channels()
    size = max(20, int(db.setting("ai_batch_size") or 300))
    batches = [chans[i:i + size] for i in range(0, len(chans), size)]
    groups = sorted({c["grp"] for c in chans if c["grp"]})
    progress.update(running=True, done=0, total=len(batches), error=None, added=0)
    db.run("DELETE FROM ai_suggestions WHERE status IN ('pending', 'stale')")
    added = skipped = 0
    try:
        for b in batches:
            user = ""
            if instruction.strip():
                user += f"Instruction from the person: {instruction.strip()[:1000]}\n\n"
            user += "Existing groups: " + ", ".join(groups[:400]) + "\n\n"
            user += "id\tname\tgroup\tstreams\tbest\thealth\n" + "\n".join(_line(c) for c in b)
            text = complete(SYSTEM, user)
            kept, sk = validate(_parse(text), {c["id"] for c in b})
            cur = {c["id"]: c for c in b}
            # drop no-op suggestions (rename to the same name, move to the group it is in)
            kept = [k for k in kept if not (
                (k["action"] == "rename" and k["value"] == cur[k["channel_ids"][0]]["name"])
                or (k["action"] == "group" and k["value"] == cur[k["channel_ids"][0]]["grp"]))]
            skipped += sk
            with db.transaction() as conn:
                conn.executemany(
                    "INSERT INTO ai_suggestions(action, channel_ids, value, reason) VALUES(?,?,?,?)",
                    [(k["action"], json.dumps(k["channel_ids"]), k["value"], k["reason"]) for k in kept])
            added += len(kept)
            progress.update(done=progress["done"] + 1, added=added)
        # keep the history short
        db.run("""DELETE FROM ai_suggestions WHERE status IN ('applied', 'dismissed') AND id NOT IN
                  (SELECT id FROM ai_suggestions WHERE status IN ('applied', 'dismissed') ORDER BY id DESC LIMIT 500)""")
    except AIError as e:
        progress["error"] = str(e)
        raise
    finally:
        progress["running"] = False
    return {"channels": len(chans), "batches": len(batches), "added": added, "skipped": skipped}


def list_suggestions(status: str = "pending") -> list[dict]:
    rows = db.q("SELECT * FROM ai_suggestions WHERE status=? ORDER BY action, id", (status,))
    ids = {i for r in rows for i in json.loads(r["channel_ids"])}
    names = {}
    if ids:
        names = {r["id"]: r for r in db.q(
            f"SELECT id, name, group_title FROM channels WHERE id IN ({','.join('?' * len(ids))})", list(ids))}
    for r in rows:
        r["channel_ids"] = json.loads(r["channel_ids"])
        r["channels"] = [{"id": i, "name": names[i]["name"] if i in names else None,
                          "group_title": names[i]["group_title"] if i in names else None}
                         for i in r["channel_ids"]]
    return rows


def apply(ids: list[int]) -> dict:
    """Apply pending suggestions by id. Returns counts; caller queues a rebuild."""
    applied = stale = 0
    for sid in ids:
        s = db.one("SELECT * FROM ai_suggestions WHERE id=? AND status='pending'", (sid,))
        if not s:
            continue
        cids = json.loads(s["channel_ids"])
        have = {r["id"] for r in db.q(
            f"SELECT id FROM channels WHERE id IN ({','.join('?' * len(cids))})", cids)}
        if have != set(cids):
            db.run("UPDATE ai_suggestions SET status='stale' WHERE id=?", (sid,))
            stale += 1
            continue
        a = s["action"]
        if a == "hide":
            db.run("UPDATE channels SET enabled=0 WHERE id=?", (cids[0],))
        elif a == "group":
            db.run("UPDATE channels SET group_title=?, group_override=1 WHERE id=?", (s["value"], cids[0]))
        elif a == "rename":
            db.run("UPDATE channels SET name=?, name_override=1 WHERE id=?", (s["value"], cids[0]))
        elif a == "merge":
            merge.merge_channels(cids[0], cids[1:])
        db.run("UPDATE ai_suggestions SET status='applied' WHERE id=?", (sid,))
        applied += 1
    return {"applied": applied, "stale": stale}


def dismiss(ids: list[int]) -> int:
    if not ids:
        return 0
    return db.run(f"UPDATE ai_suggestions SET status='dismissed' WHERE status='pending' AND id IN "
                  f"({','.join('?' * len(ids))})", ids).rowcount
