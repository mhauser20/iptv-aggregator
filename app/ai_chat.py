"""AI chat: the configured model can look up channels and change them through tools.
Every change is logged with the old value so the last reply can be undone."""
import json
import logging
from typing import Any

import httpx

from . import ai, db

log = logging.getLogger(__name__)

MAX_ROUNDS = 12

SYSTEM = """You are the assistant inside a self-hosted IPTV aggregator. The person manages live TV channels
merged from several providers. Use the tools to look channels up and to change them when asked.

- Look before you act: search for the channels first, then change exactly the ones that match the request.
- set_enabled, set_group and rename_channel take effect immediately (the person can press Undo).
- Merges can't be undone here, so use suggest_merge; the person reviews it under AI suggestions.
- Different feeds (+1 timeshift, East/West, regional stations) are different channels: never merge them.
- If a request is ambiguous or would change a very large number of channels, ask first.
- Reply briefly in plain sentences and say what you changed."""

TOOLS: list[dict[str, Any]] = [
    {"name": "search_channels",
     "description": "Find channels. All filters are optional and combine. Returns id, name, group, enabled, "
                    "stream count, health (ok/dead/untested) and best resolution.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "case-insensitive text in the channel name"},
         "group": {"type": "string", "description": "exact group name"},
         "health": {"type": "string", "enum": ["ok", "dead", "untested"]},
         "enabled": {"type": "boolean"},
         "limit": {"type": "integer", "description": "max rows, up to 200 (default 100)"}},
         "required": []}},
    {"name": "list_groups",
     "description": "All channel groups with channel counts (total and enabled).",
     "input_schema": {"type": "object", "properties": {}, "required": []}},
    {"name": "set_enabled",
     "description": "Enable or disable (hide) channels. Disabled channels are left out of the playlist.",
     "input_schema": {"type": "object", "properties": {
         "channel_ids": {"type": "array", "items": {"type": "integer"}},
         "enabled": {"type": "boolean"}}, "required": ["channel_ids", "enabled"]}},
    {"name": "set_group",
     "description": "Move channels to a group (new or existing).",
     "input_schema": {"type": "object", "properties": {
         "channel_ids": {"type": "array", "items": {"type": "integer"}},
         "group": {"type": "string"}}, "required": ["channel_ids", "group"]}},
    {"name": "rename_channel",
     "description": "Rename one channel.",
     "input_schema": {"type": "object", "properties": {
         "channel_id": {"type": "integer"}, "name": {"type": "string"}},
         "required": ["channel_id", "name"]}},
    {"name": "suggest_merge",
     "description": "Propose merging channels that are the same channel. The first id keeps its name. "
                    "Added to the AI suggestions list for the person to accept; nothing is merged now.",
     "input_schema": {"type": "object", "properties": {
         "channel_ids": {"type": "array", "items": {"type": "integer"}},
         "reason": {"type": "string"}}, "required": ["channel_ids", "reason"]}},
]
WRITE_TOOLS = {"set_enabled", "set_group", "rename_channel"}


# ---------------------------------------------------------------- storage

def _load() -> dict:
    row = db.one("SELECT value FROM ai_chat WHERE id=1")
    if not row:
        return {"provider": None, "messages": [], "display": []}
    return json.loads(row["value"])


def _save(chat: dict) -> None:
    db.run("INSERT INTO ai_chat(id, value) VALUES(1, ?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
           (json.dumps(chat),))


def history() -> dict:
    chat = _load()
    last = db.one("SELECT MAX(turn) AS t FROM ai_changes")["t"]
    return {"display": chat["display"], "can_undo": last is not None}


def reset() -> None:
    db.run("DELETE FROM ai_chat")
    db.run("DELETE FROM ai_changes")


# ---------------------------------------------------------------- tools

class _Turn:
    def __init__(self, turn: int):
        self.turn = turn
        self.changed: set[int] = set()
        self.limit = int(db.setting("ai_chat_max_changes") or 500)
        self.log: list[str] = []


def _ids(v) -> list[int]:
    if not isinstance(v, list):
        raise ValueError("channel_ids must be a list of numbers")
    return list(dict.fromkeys(int(i) for i in v))


def _existing(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    return db.q(f"SELECT id, name, name_override, group_title, group_override, enabled FROM channels "
                f"WHERE id IN ({','.join('?' * len(ids))})", ids)


def _record(t: _Turn, rows: list[dict], field: str) -> None:
    for r in rows:
        if field == "enabled":
            old, ov = r["enabled"], None
        elif field == "name":
            old, ov = r["name"], r["name_override"]
        else:
            old, ov = r["group_title"], r["group_override"]
        db.run("INSERT INTO ai_changes(turn, channel_id, field, old_value, old_override) VALUES(?,?,?,?,?)",
               (t.turn, r["id"], field, json.dumps(old), ov))


def _budget(t: _Turn, ids: list[int]) -> list[int]:
    room = t.limit - len(t.changed)
    new = [i for i in ids if i not in t.changed]
    if len(new) > room:
        raise ValueError(f"change limit reached: one reply may change at most {t.limit} channels "
                         f"({len(t.changed)} so far). Ask the person to continue in another message.")
    return ids


def run_tool(t: _Turn, name: str, args: dict) -> Any:
    args = args or {}
    if name == "search_channels":
        where, params = ["EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)"], []
        if args.get("query"):
            where.append("c.name LIKE ?")
            params.append(f"%{args['query']}%")
        if args.get("group") is not None and args.get("group") != "":
            where.append("c.group_title=?")
            params.append(args["group"])
        if isinstance(args.get("enabled"), bool):
            where.append("c.enabled=?")
            params.append(int(args["enabled"]))
        rows = db.q(f"""SELECT c.id, c.name, c.group_title AS grp, c.enabled,
                  (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id) AS streams,
                  (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS ok,
                  (SELECT COUNT(*) FROM streams s WHERE s.channel_id=c.id AND s.status='dead') AS dead,
                  (SELECT MAX(height) FROM streams s WHERE s.channel_id=c.id AND s.status='ok') AS height
                  FROM channels c WHERE {' AND '.join(where)} ORDER BY c.group_title, c.name""", params)
        for r in rows:
            r["health"] = "ok" if r.pop("ok") else ("dead" if r["dead"] >= r["streams"] else "untested")
            r.pop("dead")
            r["enabled"] = bool(r["enabled"])
        if args.get("health") in ("ok", "dead", "untested"):
            rows = [r for r in rows if r["health"] == args["health"]]
        limit = max(1, min(int(args.get("limit") or 100), _row_cap()))
        return {"total": len(rows), "shown": min(len(rows), limit), "channels": rows[:limit]}
    if name == "list_groups":
        return db.q("""SELECT group_title AS name, COUNT(*) AS channels, SUM(enabled) AS enabled FROM channels c
                       WHERE EXISTS (SELECT 1 FROM streams s WHERE s.channel_id=c.id)
                       GROUP BY group_title ORDER BY group_title""")
    if name == "set_enabled":
        on = bool(args.get("enabled"))
        rows = [r for r in _existing(_ids(args.get("channel_ids"))) if bool(r["enabled"]) != on]
        _budget(t, [r["id"] for r in rows])
        _record(t, rows, "enabled")
        for r in rows:
            db.run("UPDATE channels SET enabled=? WHERE id=?", (int(on), r["id"]))
            t.changed.add(r["id"])
        if rows:
            t.log.append(f"{'Enabled' if on else 'Hid'} {len(rows)} channel{'s' * (len(rows) != 1)}: "
                         + ", ".join(r["name"] for r in rows[:8]) + (" …" if len(rows) > 8 else ""))
        return {"changed": len(rows)}
    if name == "set_group":
        group = str(args.get("group") or "").strip()
        if not group:
            raise ValueError("group must not be empty")
        rows = [r for r in _existing(_ids(args.get("channel_ids"))) if r["group_title"] != group]
        _budget(t, [r["id"] for r in rows])
        _record(t, rows, "group")
        for r in rows:
            db.run("UPDATE channels SET group_title=?, group_override=1 WHERE id=?", (group, r["id"]))
            t.changed.add(r["id"])
        if rows:
            t.log.append(f"Moved {len(rows)} to {group}: " + ", ".join(r["name"] for r in rows[:8])
                         + (" …" if len(rows) > 8 else ""))
        return {"changed": len(rows)}
    if name == "rename_channel":
        new = str(args.get("name") or "").strip()
        if not new:
            raise ValueError("name must not be empty")
        rows = _existing([int(args.get("channel_id"))])
        if not rows:
            raise ValueError("no such channel")
        if rows[0]["name"] == new:
            return {"changed": 0}
        _budget(t, [rows[0]["id"]])
        _record(t, rows, "name")
        db.run("UPDATE channels SET name=?, name_override=1 WHERE id=?", (new, rows[0]["id"]))
        t.changed.add(rows[0]["id"])
        t.log.append(f"Renamed {rows[0]['name']} → {new}")
        return {"changed": 1}
    if name == "suggest_merge":
        ids = _ids(args.get("channel_ids"))
        rows = {r["id"]: r for r in _existing(ids)}
        if len(ids) < 2 or set(ids) - set(rows):
            raise ValueError("need two or more existing channel ids")
        db.run("INSERT INTO ai_suggestions(action, channel_ids, value, reason) VALUES('merge', ?, '', ?)",
               (json.dumps(ids), str(args.get("reason") or "")[:300]))
        t.log.append("Suggested merging " + ", ".join(rows[i]["name"] for i in ids) + " (see AI suggestions)")
        return {"suggested": True, "note": "added to AI suggestions for the person to accept"}
    raise ValueError(f"unknown tool {name}")


def _row_cap() -> int:
    """Most search rows per tool result: ~35 tokens a row, leaving room for tools and history."""
    ctx = ai.context_tokens()
    return 200 if not ctx else max(10, min(200, (ctx - _fixed_tokens() - ai.output_tokens(4096)) // 2 // 35))


def _fixed_tokens() -> int:
    return ai.est_tokens(SYSTEM) + ai.est_tokens(json.dumps(TOOLS)) + 100


def _is_user_text(m: dict) -> bool:
    return m.get("role") == "user" and isinstance(m.get("content"), str)


def _fit(prior: list, cur: list) -> list:
    """Messages to send: the current exchange plus as much earlier conversation as fits the
    known context window. Earlier turns are dropped whole, oldest first."""
    ctx = ai.context_tokens()
    if not ctx:
        return prior + cur
    budget = ctx - _fixed_tokens() - ai.output_tokens(4096)
    need = ai.est_tokens(json.dumps(cur, default=str))
    start = 0
    while start < len(prior) and need + ai.est_tokens(json.dumps(prior[start:], default=str)) > budget:
        start += 1
        while start < len(prior) and not _is_user_text(prior[start]):
            start += 1
    return prior[start:] + cur


def _call(t: _Turn, name: str, args: Any) -> tuple[str, bool]:
    try:
        if isinstance(args, str):
            args = json.loads(args or "{}")
        return json.dumps(run_tool(t, name, args), default=str), False
    except (ValueError, TypeError, KeyError) as e:
        return json.dumps({"error": str(e)}), True


# ---------------------------------------------------------------- loops

def _claude_round(messages: list, model: str, key: str) -> tuple[dict, list[tuple[str, str, dict]], str]:
    import anthropic

    base = (db.setting("ai_base_url") or "").strip() or None
    client = anthropic.Anthropic(api_key=key or None, base_url=base, timeout=300.0)
    try:
        resp = client.messages.create(model=model, max_tokens=16000, system=SYSTEM, tools=TOOLS,
                                      messages=messages, output_config={"effort": "low"})
    except anthropic.AuthenticationError as e:
        raise ai.AIError("Claude rejected the API key") from e
    except anthropic.APIStatusError as e:
        raise ai.AIError(f"Claude: {e.status_code} {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise ai.AIError(f"Claude: can't connect ({e})") from e
    if resp.stop_reason == "refusal":
        raise ai.AIError("Claude declined this request")
    content = [b.model_dump(exclude_none=True) for b in resp.content]
    calls = [(b.id, b.name, b.input) for b in resp.content if b.type == "tool_use"]
    text = "".join(b.text for b in resp.content if b.type == "text")
    return {"role": "assistant", "content": content}, calls, text


def _openai_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["input_schema"]}} for t in TOOLS]


def _openai_round(messages: list, model: str, key: str) -> tuple[dict, list[tuple[str, str, Any]], str]:
    base = ((db.setting("ai_base_url") or "").strip() or "http://localhost:11434/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {"model": model, "messages": [{"role": "system", "content": SYSTEM}, *messages],
            "tools": _openai_tools(), "temperature": 0}
    if ai.context_tokens():
        body["max_tokens"] = ai.output_tokens(4096)
    try:
        r = httpx.post(f"{base}/chat/completions", json=body, headers=headers, timeout=600)
    except httpx.HTTPError as e:
        raise ai.AIError(f"can't reach {base}: {e}") from e
    if r.status_code >= 400:
        ctx = ai.context_limit_from_error(r.text) if r.status_code in (400, 413, 422, 500) else None
        if ctx is not None:
            raise ai.ContextTooSmall(f"{base} answered {r.status_code}: {r.text[:300]}", ctx)
        raise ai.AIError(f"{base} answered {r.status_code}: {r.text[:300]}")
    try:
        msg = r.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ai.AIError(f"unexpected reply from {base}: {r.text[:300]}") from e
    calls = []
    for i, c in enumerate(msg.get("tool_calls") or []):
        fn = c.get("function") or {}
        c.setdefault("id", f"call_{i}")
        c.setdefault("type", "function")
        calls.append((c["id"], fn.get("name"), fn.get("arguments") or "{}"))
    keep = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        keep["tool_calls"] = msg["tool_calls"]
    return keep, calls, msg.get("content") or ""


def send(message: str) -> dict:
    provider = db.setting("ai_provider")
    if provider not in ("anthropic", "openai"):
        raise ai.AIError("AI assistant is off: choose a provider in Settings → AI assistant")
    model = ai._model()
    if not model:
        raise ai.AIError("set a model name in Settings → AI assistant")
    key = (db.setting("ai_api_key") or "").strip()
    chat = _load()
    if chat["provider"] != provider:
        chat = {"provider": provider, "messages": [], "display": []}
    prior = chat["messages"]
    cur: list = [{"role": "user", "content": message}]
    turn = (db.one("SELECT MAX(turn) AS t FROM ai_changes")["t"] or 0) + 1
    t = _Turn(turn)
    text, error, shrinks = "", None, 0
    try:
        rounds = 0
        while rounds < MAX_ROUNDS:
            send_msgs = _fit(prior, cur)
            try:
                if provider == "anthropic":
                    reply, calls, text = _claude_round(send_msgs, model, key)
                else:
                    reply, calls, text = _openai_round(send_msgs, model, key)
            except ai.ContextTooSmall as e:
                # learn the window and retry with less history; give up if nothing changes
                before = ai.context_tokens()
                if ai.learn_context(e.ctx) == before or shrinks >= 3:
                    raise ai.AIError(
                        f"this request doesn't fit the model's context window ({ai.context_tokens()} tokens). "
                        "Start a new chat, ask about fewer channels, or give the model a bigger context "
                        "(Ollama: OLLAMA_CONTEXT_LENGTH=8192 or more).") from e
                shrinks += 1
                continue
            rounds += 1
            cur.append(reply)
            if not calls:
                break
            results = [(cid, *_call(t, name, args)) for cid, name, args in calls]
            if provider == "anthropic":
                cur.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": cid, "content": out, "is_error": err}
                    for cid, out, err in results]})
            else:
                cur.extend({"role": "tool", "tool_call_id": cid, "content": out} for cid, out, _ in results)
        else:
            text = (text + "\n\n" if text else "") + "(Stopped after too many steps. Ask me to continue.)"
    except ai.AIError as e:
        # drop the unfinished exchange so the next message starts clean; changes made stay undoable
        cur = []
        error = str(e)
    msgs = prior + cur
    chat["display"].append({"role": "user", "text": message})
    chat["display"].append({"role": "assistant", "text": text.strip() if not error else "",
                            "error": error, "changes": t.log, "turn": turn if t.changed else None})
    chat["messages"] = msgs if len(msgs) <= 200 else _trim(msgs)
    chat["display"] = chat["display"][-200:]
    _save(chat)
    return {"reply": text.strip(), "error": error, "changes": t.log, "changed": len(t.changed), **history()}


def _trim(msgs: list) -> list:
    """Keep the conversation bounded: start at a plain user message near the end."""
    cut = len(msgs) - 200
    while cut < len(msgs) and not (msgs[cut].get("role") == "user" and isinstance(msgs[cut].get("content"), str)):
        cut += 1
    return msgs[cut:]


def undo() -> dict:
    last = db.one("SELECT MAX(turn) AS t FROM ai_changes")["t"]
    if last is None:
        return {"undone": 0}
    rows = db.q("SELECT * FROM ai_changes WHERE turn=? ORDER BY id DESC", (last,))
    n = 0
    with db.transaction() as conn:
        for r in rows:
            old = json.loads(r["old_value"])
            if r["field"] == "enabled":
                cur = conn.execute("UPDATE channels SET enabled=? WHERE id=?", (old, r["channel_id"]))
            elif r["field"] == "name":
                cur = conn.execute("UPDATE channels SET name=?, name_override=? WHERE id=?",
                                   (old, r["old_override"], r["channel_id"]))
            else:
                cur = conn.execute("UPDATE channels SET group_title=?, group_override=? WHERE id=?",
                                   (old, r["old_override"], r["channel_id"]))
            n += cur.rowcount
        conn.execute("DELETE FROM ai_changes WHERE turn=?", (last,))
    chat = _load()
    for d in chat["display"]:
        if d.get("turn") == last:
            d["undone"] = True
    if chat["display"]:
        _save(chat)
    return {"undone": n, **history()}
