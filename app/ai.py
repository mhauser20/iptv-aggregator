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


class ContextTooSmall(AIError):
    """The request didn't fit the model's context window."""

    def __init__(self, msg: str, ctx: int | None):
        super().__init__(msg)
        self.ctx = ctx


# ---------------------------------------------------------------- context size

# phrases servers use for the context limit, e.g.
#   llama.cpp / Ollama: "request (7528 tokens) exceeds the available context size (4096 tokens)"
#   OpenAI:             "This model's maximum context length is 8192 tokens"
#   LM Studio:          "the model is loaded with context length of only 4096 tokens"
_CTX_PATTERNS = [
    re.compile(r"context (?:size|length|window)[^0-9]{0,40}?(\d{3,7})", re.I),
    re.compile(r"(\d{3,7})\s*tokens?\)?\s*(?:context|ctx)", re.I),
    re.compile(r"n_ctx\D{0,10}(\d{3,7})", re.I),
]
_CTX_WORDS = re.compile(r"context|n_ctx|too long|too many tokens", re.I)


def context_limit_from_error(text: str) -> int | None:
    """The model's context size if `text` is a 'prompt too long' error; 0 if it is one without a number."""
    if not text or not _CTX_WORDS.search(text):
        return None
    for pat in _CTX_PATTERNS:
        m = pat.search(text)
        if m:
            return int(m.group(1))
    return 0


def context_tokens() -> int:
    """Known context window of the configured model, 0 if unknown (large models)."""
    try:
        return max(0, int(db.setting("ai_context_tokens") or 0))
    except (TypeError, ValueError):
        return 0


def learn_context(ctx: int | None) -> int:
    """Remember a smaller context window reported by the server. Returns the size now in use."""
    cur = context_tokens()
    if not ctx:  # error without a number: shrink what we assume by half
        ctx = (cur or 8192) // 2
    if cur == 0 or ctx < cur:
        db.set_settings({"ai_context_tokens": int(ctx)})
        log.info("AI model context window set to %s tokens", ctx)
    return context_tokens()


def est_tokens(text: str) -> int:
    """Rough token count. Channel lists are full of short words and symbols, so ~3 chars per token."""
    return len(text) // 3 + 1


def output_tokens(default: int) -> int:
    """Room to leave for the reply: the default, or a third of a small context window."""
    ctx = context_tokens()
    return min(default, max(256, ctx // 3)) if ctx else default


# ---------------------------------------------------------------- providers

def configured() -> bool:
    return db.setting("ai_provider") in ("anthropic", "openai")


def _model() -> str:
    m = (db.setting("ai_model") or "").strip()
    if not m and db.setting("ai_provider") == "anthropic":
        return DEFAULT_CLAUDE_MODEL
    return m


def complete(system: str, user: str, max_tokens: int | None = None) -> str:
    """Send one request to the configured model and return its text reply."""
    provider = db.setting("ai_provider")
    if max_tokens is None:
        max_tokens = output_tokens(16000 if provider == "anthropic" else 4096)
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
        ctx = context_limit_from_error(str(e.message)) if e.status_code in (400, 413) else None
        if ctx is not None:
            raise ContextTooSmall(f"Claude: {e.status_code} {e.message}", ctx) from e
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
        ctx = context_limit_from_error(r.text) if r.status_code in (400, 413, 422, 500) else None
        if ctx is not None:
            raise ContextTooSmall(f"{base} answered {r.status_code}: {r.text[:300]}", ctx)
        raise AIError(f"{base} answered {r.status_code}: {r.text[:300]}")
    try:
        return r.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise AIError(f"unexpected reply from {base}: {r.text[:300]}") from e


def test_connection() -> dict:
    text = complete("Reply with JSON only.", 'Reply with {"suggestions": []} and nothing else.',
                    max_tokens=output_tokens(2000))
    return {"ok": True, "provider": db.setting("ai_provider"), "model": _model(), "reply": text[:200],
            "context_tokens": context_tokens()}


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


_HEADER = "id\tname\tgroup\tstreams\tbest\thealth\n"


def _prompt(instruction: str, groups: list[str], rows: list[dict], budget: int | None) -> str:
    """User message for one batch. With a token budget the groups list is cut to fit."""
    head = f"Instruction from the person: {instruction.strip()[:1000]}\n\n" if instruction.strip() else ""
    body = _HEADER + "\n".join(_line(c) for c in rows)
    glist = groups[:400]
    if budget is not None:
        room = budget - est_tokens(head + body) - 20
        while glist and est_tokens(", ".join(glist)) > max(0, room):
            glist = glist[: len(glist) // 2] if len(glist) > 1 else []
    gtext = ("Existing groups: " + ", ".join(glist) + "\n\n") if glist else ""
    return head + gtext + body


def _input_budget() -> int | None:
    """Tokens available for the user message, or None when the context window is not known."""
    ctx = context_tokens()
    if not ctx:
        return None
    return ctx - output_tokens(16000 if db.setting("ai_provider") == "anthropic" else 4096) \
        - est_tokens(SYSTEM) - 64  # chat template overhead


def _batches(chans: list[dict], instruction: str) -> list[list[dict]]:
    """Split channels into batches of at most ai_batch_size that fit the known context window."""
    size = max(5, int(db.setting("ai_batch_size") or 300))
    budget = _input_budget()
    fixed = est_tokens(_HEADER) + (est_tokens(instruction[:1000]) + 10 if instruction.strip() else 0)
    out, cur, used = [], [], fixed
    for c in chans:
        t = est_tokens(_line(c)) + 1
        if cur and (len(cur) >= size or (budget is not None and used + t > budget * 0.8)):
            out.append(cur)
            cur, used = [], fixed
        cur.append(c)
        used += t
    if cur:
        out.append(cur)
    return out


def _ask_batch(instruction: str, groups: list[str], rows: list[dict]) -> list[tuple[list[dict], str]]:
    """Ask about one batch; if it is too big for the model, learn the limit and split it."""
    for _ in range(6):
        budget = _input_budget()
        try:
            return [(rows, complete(SYSTEM, _prompt(instruction, groups, rows, budget)))]
        except ContextTooSmall as e:
            before = context_tokens()
            now = learn_context(e.ctx)
            if len(rows) > 1:
                half = len(rows) // 2
                return _ask_batch(instruction, groups, rows[:half]) + _ask_batch(instruction, groups, rows[half:])
            if now == before:  # one channel still doesn't fit and nothing was learned
                raise AIError(f"the model's context window ({now} tokens) is too small even for one channel. "
                              "Give the model a bigger context (Ollama: OLLAMA_CONTEXT_LENGTH=8192 or more).") from e
    raise AIError("the model's context window is too small")


def generate(instruction: str = "") -> dict:
    """Ask the model about every enabled channel, in batches; replace pending suggestions."""
    chans = _channels()
    batches = _batches(chans, instruction)
    groups = sorted({c["grp"] for c in chans if c["grp"]})
    progress.update(running=True, done=0, total=len(batches), error=None, added=0)
    db.run("DELETE FROM ai_suggestions WHERE status IN ('pending', 'stale')")
    added = skipped = 0
    try:
        for b in batches:
            for rows, text in _ask_batch(instruction, groups, b):
                kept, sk = validate(_parse(text), {c["id"] for c in rows})
                cur = {c["id"]: c for c in rows}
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
                progress.update(added=added)
            progress.update(done=progress["done"] + 1)
        # keep the history short
        db.run("""DELETE FROM ai_suggestions WHERE status IN ('applied', 'dismissed') AND id NOT IN
                  (SELECT id FROM ai_suggestions WHERE status IN ('applied', 'dismissed') ORDER BY id DESC LIMIT 500)""")
    except AIError as e:
        progress["error"] = str(e)
        raise
    finally:
        progress["running"] = False
    return {"channels": len(chans), "batches": len(batches), "added": added, "skipped": skipped,
            "context_tokens": context_tokens()}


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
