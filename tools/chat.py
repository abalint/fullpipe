#!/usr/bin/env python3
"""chat — the AI chat's conversations, stored and staged as readable text.

The dumb half of the phone's Chat tab. The sync server's runner
(server/chat.py) hands each turn to a headless Claude Code session; this
module keeps the conversation and stages what the agent wrote the way
tools.news stages an article, so the reply is tokenized, painted, tappable
and credited like any other text the app shows.

A conversation is one file, <work_dir>/chat/<id>.json:

    {
      "id": "…",                    # minted by the phone
      "episode_id": "chat_<id>",
      "session_id": "<uuid>",       # the agent's Claude Code session
      "session_started": true,      # false until its first turn has landed
      "title": "…",                 # the first message's first line
      "created_at": "…", "updated_at": "…",
      "rev": 7,                     # bumped on every change — the phone polls it
      "page_secs": 30.0, "block_count": 4,
      "messages": [
        {"id": "…", "role": "user", "text": "…", "at": "…",
         "state": "pending" | "answered" | "failed", "error": "…"},
        {"id": "…", "role": "assistant", "at": "…", "reply_to": ["…"],
         "fix": "…" | null,         # the user's message as a native would write it
         "text": "…",               # the reply
         "blocks": [{"role": "fix" | "reply", "index": 2, "lines": [[5, 6], [7]]}]}
      ]
    }

Only what the agent wrote is staged. Under <work_dir>/episodes/chat_<id>/:
    transcript.json   every assistant block's sentences, on the pseudo-clock
                      the news reader uses (block × BLOCK_SECS) — a `read`
                      sitting credits the blocks that were on screen
    chat.json         page_secs / block_count
    coverage.json     tools.coverage

The transcript only ever grows at the end, so sentence idxs and block slots
never move. Each turn re-runs coverage over the whole conversation and then
recounts the exposure rows written when it was shorter
(ledgerctl.backfill_occurrences), so a word that comes back in a later reply
is credited there too.

A conversation is not a queue job and mints no cards (jobqueue.is_text_kind).

CLI:
    python -m tools.chat list            conversations, newest first
    python -m tools.chat show ID         one conversation as text
"""

import argparse
import json
import os
import re
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools._staging import episode_dir, episodes_root, read_json, write_json  # noqa: E402
from tools.pages import split_sentences  # noqa: E402

ID_PREFIX = "chat_"
BLOCK_SECS = 30.0  # tools.news BLOCK_SECS — the reader's pseudo-seconds per block
MAX_MESSAGE_CHARS = 4000
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

# one writer at a time: request threads add messages, the runner adds replies
_lock = threading.RLock()


class ChatError(ValueError):
    """The request is not something a conversation can take."""


def is_chat_id(episode_id):
    return str(episode_id or "").startswith(ID_PREFIX)


def episode_id_of(cid):
    return f"{ID_PREFIX}{cid}"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def chat_root(cfg):
    return Path(cfg["work_dir"]).expanduser() / "chat"


def conv_path(cfg, cid):
    if not _ID_RE.match(str(cid or "")):
        raise ChatError("conversation id must be 6–64 letters, digits, - or _")
    return chat_root(cfg) / f"{cid}.json"


def load(cfg, cid):
    """The conversation, or None when there is none by that id."""
    p = conv_path(cfg, cid)
    with _lock:
        return read_json(p) if p.exists() else None


def _save(cfg, conv):
    conv["rev"] = int(conv.get("rev") or 0) + 1
    conv["updated_at"] = _now()
    p = conv_path(cfg, conv["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(conv, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)  # a reader never sees half a file
    return conv


def pending(conv):
    """The user's messages still waiting for an answer, oldest first."""
    return [m for m in conv["messages"] if m["role"] == "user" and m.get("state") == "pending"]


def summaries(cfg):
    """Every conversation, newest first: [{id, title, updated_at, created_at,
    messages, busy}]."""
    out = []
    root = chat_root(cfg)
    with _lock:
        for p in root.glob("*.json") if root.exists() else ():
            try:
                c = read_json(p)
            except (OSError, ValueError):
                continue
            out.append({"id": c["id"], "title": c.get("title") or "",
                        "created_at": c.get("created_at"), "updated_at": c.get("updated_at"),
                        "messages": len(c.get("messages") or []), "busy": bool(pending(c))})
    out.sort(key=lambda c: c["updated_at"] or "", reverse=True)
    return out


def _title(text):
    line = next((l.strip() for l in text.split("\n") if l.strip()), "")
    return line if len(line) <= 40 else line[:39] + "…"


def add_user_message(cfg, cid, mid, text, at=None):
    """Append one message the user sent (creating the conversation on its
    first). Idempotent on the phone-minted message id; re-sending a message
    whose turn failed puts it back in line. Returns (conversation, changed)."""
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise ChatError("empty message")
    if len(text) > MAX_MESSAGE_CHARS:
        raise ChatError(f"message is over {MAX_MESSAGE_CHARS} characters")
    if not _ID_RE.match(str(mid or "")):
        raise ChatError("message id must be 6–64 letters, digits, - or _")
    with _lock:
        conv = load(cfg, cid)
        if conv is None:
            now = _now()
            conv = {"id": cid, "episode_id": episode_id_of(cid),
                    "session_id": str(uuid.uuid4()), "session_started": False,
                    "title": _title(text), "created_at": now, "updated_at": now,
                    "rev": 0, "page_secs": BLOCK_SECS, "block_count": 0, "messages": []}
        prior = next((m for m in conv["messages"] if m["id"] == mid), None)
        if prior is not None:
            if prior["role"] != "user" or prior.get("state") != "failed":
                return conv, False
            prior["state"] = "pending"
            prior.pop("error", None)
            return _save(cfg, conv), True
        conv["messages"].append({"id": mid, "role": "user", "text": text,
                                 "at": at or _now(), "state": "pending"})
        return _save(cfg, conv), True


def fail(cfg, cid, ids, error):
    """The turn could not be answered: say so on the messages it covered
    (the phone offers to send them again)."""
    with _lock:
        conv = load(cfg, cid)
        if conv is None:
            return None
        for m in conv["messages"]:
            if m["id"] in ids and m.get("state") == "pending":
                m["state"] = "failed"
                m["error"] = str(error)[:300]
        return _save(cfg, conv)


def set_session(cfg, cid, session_id, started):
    with _lock:
        conv = load(cfg, cid)
        if conv is None:
            return None
        if conv.get("session_id") == session_id and bool(conv.get("session_started")) == started:
            return conv
        conv["session_id"] = session_id
        conv["session_started"] = bool(started)
        return _save(cfg, conv)


# --- what the agent wrote → text the reader can show -------------------------------

_FIX_RE = re.compile(r"<fix>(.*?)</fix>", re.S)
_REPLY_RE = re.compile(r"<reply>(.*?)(?:</reply>|\Z)", re.S)
_TAG_RE = re.compile(r"</?(?:fix|reply)>")


def _clean(text):
    """Plain text for the tokenizer: no markdown emphasis, and the ASCII
    ?/! a model types after Japanese become the full-width marks (which is
    also what ends a sentence for coverage)."""
    text = re.sub(r"\*\*|__|`", "", text or "")
    text = re.sub(r"(?<=[^\x00-\x7f])[?!]+",
                  lambda m: m.group(0).replace("?", "？").replace("!", "！"), text)
    lines = [l.rstrip() for l in text.strip().split("\n")]
    out = []
    for l in lines:  # at most one blank line between paragraphs
        if l or (out and out[-1]):
            out.append(l)
    return "\n".join(out).strip()


def parse_reply(raw):
    """The agent's turn → (fix, reply). The agent writes
    `<fix>…</fix><reply>…</reply>`, leaving the fix out when the user's
    Japanese needed none; a turn with no tags at all is taken as the reply."""
    raw = raw or ""
    m = _FIX_RE.search(raw)
    fix = _clean(m.group(1)) if m else ""
    r = _REPLY_RE.search(raw)
    reply = _clean(r.group(1)) if r else _clean(_TAG_RE.sub("", _FIX_RE.sub("", raw)))
    return (fix or None), reply


def _same(a, b):
    """Two messages that differ in nothing a reader would call a change."""
    norm = lambda s: re.sub(r"[\s。、．，.,！？!?…]+", "", s or "")
    return norm(a) == norm(b)


def build_blocks(conv):
    """Assistant messages → (sentences, per-message blocks). A block is one
    unit of the reader — the fix, or the reply — and its lines are runs of
    sentence idxs, exactly as a news block's are. Deterministic and
    append-only: an earlier message's blocks never change."""
    sentences, per_message, n_blocks = [], {}, 0
    for m in conv["messages"]:
        if m["role"] != "assistant":
            continue
        blocks = []
        for role, text in (("fix", m.get("fix") or ""), ("reply", m.get("text") or "")):
            lines = []
            for line in text.split("\n"):
                idxs = []
                for chunk in split_sentences(line.strip()):
                    idxs.append(len(sentences))
                    sentences.append((n_blocks, chunk))
                lines.append(idxs)
            if any(lines):
                blocks.append({"role": role, "index": n_blocks, "lines": lines})
                n_blocks += 1
        per_message[m["id"]] = blocks
    return sentences, per_message, n_blocks


def stage(cfg, conv):
    """Write the conversation's episode (transcript, coverage, exposure
    evidence) and stamp each assistant message's blocks onto `conv`."""
    from ledger import ledgerctl as lc
    from tools.coverage import run_coverage

    episode_id = conv["episode_id"]
    sentences, per_message, n_blocks = build_blocks(conv)
    for m in conv["messages"]:
        if m["role"] == "assistant":
            m["blocks"] = per_message.get(m["id"], [])
    conv["page_secs"] = BLOCK_SECS
    conv["block_count"] = n_blocks
    if not sentences:
        return None
    ep_dir = episode_dir(cfg, episode_id, create=True)
    write_json(ep_dir / "transcript.json", {
        "episode": {"id": episode_id, "title": f"Chat — {conv.get('title') or ''}".strip(" —"),
                    "uploader": "chat", "source": "chat", "kind": "chat"},
        "acquired_at": _now(),
        "punctuation_restored": False,
        "sentences": [
            {"idx": i, "start": b * BLOCK_SECS, "end": (b + 1) * BLOCK_SECS, "text": t}
            for i, (b, t) in enumerate(sentences)],
    })
    write_json(ep_dir / "chat.json", {
        "episode_id": episode_id, "page_secs": BLOCK_SECS,
        "block_count": n_blocks, "duration": n_blocks * BLOCK_SECS})
    conn = lc.open_db(cfg["ledger_db"])
    try:
        cov = run_coverage(cfg, episode_id, conn=conn)
        # the rows written when the conversation was shorter: recount them
        lc.backfill_occurrences(conn, episodes_root(cfg), only=episode_id)
    finally:
        conn.close()
    return cov


def add_reply(cfg, cid, reply_to, fix, reply):
    """Append the agent's turn — answering the user messages `reply_to` —
    stage it, and mark those messages answered. The conversation file is
    written last, so by the time the phone sees the reply its tokens exist."""
    reply = _clean(reply)
    if not reply:
        raise ChatError("the agent wrote nothing")
    with _lock:
        conv = load(cfg, cid)
        if conv is None:
            raise KeyError(cid)
        asked = "\n\n".join(m["text"] for m in conv["messages"] if m["id"] in reply_to)
        fix = _clean(fix) if fix else ""
        if not fix or _same(fix, asked):
            fix = None  # nothing to correct
        conv["messages"].append({"id": uuid.uuid4().hex[:16], "role": "assistant",
                                 "at": _now(), "reply_to": list(reply_to),
                                 "fix": fix, "text": reply, "blocks": []})
        for m in conv["messages"]:
            if m["id"] in reply_to:
                m["state"] = "answered"
                m.pop("error", None)
        stage(cfg, conv)
        return _save(cfg, conv)


def history_text(conv, limit=40):
    """The conversation so far as plain text — handed to a fresh agent
    session when the old one cannot be resumed."""
    rows = []
    for m in conv["messages"][-limit:]:
        if m["role"] == "user":
            if m.get("state") == "answered":
                rows.append(f"USER: {m['text']}")
        else:
            rows.append(f"YOU: {m.get('text') or ''}")
    return "\n".join(rows)


def public(conv):
    """The conversation as the phone gets it (no agent session details)."""
    out = {k: v for k, v in conv.items() if k not in ("session_id", "session_started")}
    out["busy"] = bool(pending(conv))
    return out


def main(argv=None):
    from lib_config import load_config
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("show")
    p.add_argument("id")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    if args.cmd == "list":
        print(json.dumps(summaries(cfg), ensure_ascii=False, indent=2))
        return 0
    conv = load(cfg, args.id)
    if conv is None:
        print(f"no conversation {args.id}", file=sys.stderr)
        return 2
    for m in conv["messages"]:
        if m["role"] == "user":
            print(f"> {m['text']}" + ("" if m.get("state") == "answered" else f"  [{m.get('state')}]"))
        else:
            if m.get("fix"):
                print(f"  ✎ {m['fix']}")
            print(f"  {m['text']}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
