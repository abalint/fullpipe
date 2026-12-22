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
      "about": {"episode_id": "…", "kind": "video" | "manga" | "news" | "page",
                "title": "…", "at": 754.2},   # what the conversation was opened
                                    # from (a 💬 on a video, a manga volume, a
                                    # news item…) — absent on a plain chat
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
    messages, busy, about}] — `about` the title of what it was opened from."""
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
                        "messages": len(c.get("messages") or []), "busy": bool(pending(c)),
                        "about": (c.get("about") or {}).get("title")})
    out.sort(key=lambda c: c["updated_at"] or "", reverse=True)
    return out


def _title(text):
    line = next((l.strip() for l in text.split("\n") if l.strip()), "")
    return line if len(line) <= 40 else line[:39] + "…"


def add_user_message(cfg, cid, mid, text, at=None, about=None):
    """Append one message the user sent (creating the conversation on its
    first). Idempotent on the phone-minted message id; re-sending a message
    whose turn failed puts it back in line. `about` — what the conversation
    was opened from — is taken on the first message only. Returns
    (conversation, changed)."""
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
            topic = resolve_about(cfg, about)
            if topic:
                conv["about"] = topic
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


# --- what the conversation is about ------------------------------------------------
#
# A 💬 on a video, a manga volume, a news item or a clip opens a conversation
# *about* it: the phone sends {episode_id, at?, title?} with the first message,
# the conversation keeps it, and the agent's first turn opens with a note
# holding what the app has on it — title, synopsis, the text itself (subtitles,
# bubbles, the article) and where the user is in it.

ABOUT_MAX_CHARS = 30000  # of the artifact's own text, around where the user is
_EPISODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")


def about_kind(episode_id):
    for prefix, kind in (("manga_", "manga"), ("news_", "news"), ("page_", "page"),
                         ("game_", "game")):
        if episode_id.startswith(prefix):
            return kind
    return "video"


def _about_transcript(cfg, episode_id):
    p = episode_dir(cfg, episode_id) / "transcript.json"
    try:
        return read_json(p) if p.exists() else None
    except (OSError, ValueError):
        return None


def resolve_about(cfg, about):
    """What the phone sent → the `about` a conversation keeps: {episode_id,
    kind, title, at?}. None when it names nothing usable (a conversation is
    never about another conversation)."""
    if not isinstance(about, dict):
        return None
    episode_id = str(about.get("episode_id") or "")
    if not _EPISODE_ID_RE.match(episode_id) or is_chat_id(episode_id):
        return None
    t = _about_transcript(cfg, episode_id)
    title = ((t or {}).get("episode") or {}).get("title") or about.get("title") or episode_id
    out = {"episode_id": episode_id, "kind": about_kind(episode_id), "title": str(title)[:200]}
    try:
        at = float(about.get("at"))
        if at >= 0 and at == at and at != float("inf"):
            out["at"] = round(at, 1)
    except (TypeError, ValueError):
        pass
    return out


def _clock(secs):
    secs = int(secs)
    h, m, s = secs // 3600, secs // 60 % 60, secs % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _about_window(sentences, here, budget):
    """The run of sentences to hand over when the whole text is over budget:
    mostly what led up to `here` (the sentence the user is at), a little of
    what follows; from the top when there is no position."""
    sizes = [len(s.get("text") or "") + 1 for s in sentences]
    if sum(sizes) <= budget:
        return 0, len(sentences)
    if here is None:
        lo = hi = 0
    else:
        lo = hi = here
        ahead = budget * 0.25
        while hi < len(sentences) and ahead - sizes[hi] >= 0:
            ahead -= sizes[hi]
            hi += 1
    left = budget - sum(sizes[lo:hi])
    while lo > 0 and left - sizes[lo - 1] >= 0:
        lo -= 1
        left -= sizes[lo]
    while hi < len(sentences) and left - sizes[hi] >= 0:
        left -= sizes[hi]
        hi += 1
    return lo, hi


_ABOUT_WORDS = {
    "video": ("a video they are watching", "watched", "Its subtitles, with the time each line is said"),
    "manga": ("a manga volume they are reading", "read", "Its text, bubble by bubble, under each page"),
    "news": ("an article they are reading in the app's news pages", "read", "The article"),
    "page": ("a discussion thread they are reading", "read", "The thread"),
    "game": ("a visual novel they are playing", "read", "Its script, screen by screen"),
}


def about_context(cfg, about, max_chars=ABOUT_MAX_CHARS):
    """The note that opens the agent's first turn of a conversation about
    something in the app, or "" for a plain conversation. Built from what is
    on disk now; an artifact whose files are gone still gets its title."""
    if not about:
        return ""
    episode_id, kind = about["episode_id"], about.get("kind") or "video"
    what, done, text_label = _ABOUT_WORDS.get(kind, _ABOUT_WORDS["video"])
    t = _about_transcript(cfg, episode_id) or {}
    ep = t.get("episode") or {}
    sentences = [s for s in t.get("sentences") or [] if (s.get("text") or "").strip()]
    at = about.get("at")
    page_secs = 30.0

    rows = [f"Title: {about.get('title') or ep.get('title') or episode_id}"]
    uploader = str(ep.get("uploader") or "")
    if uploader and kind == "video":
        rows.append(f"Channel / series: {uploader}" + (f", episode {ep['ep_no']}" if ep.get("ep_no") else ""))
    if str(ep.get("source") or "").startswith("http"):
        rows.append(f"Source: {ep['source']}")
    ep_dir = episode_dir(cfg, episode_id)
    for name in ("curate.json", "manga.json", "news.json"):
        try:
            doc = read_json(ep_dir / name) if (ep_dir / name).exists() else {}
        except (OSError, ValueError):
            doc = {}
        if name == "curate.json" and doc.get("synopsis"):
            rows.append(f"Synopsis (the app's own notes, in English): {doc['synopsis']}")
        if name == "manga.json" and doc.get("page_secs"):
            page_secs = float(doc["page_secs"])
        if name == "news.json":
            urls = [s.get("url") for s in doc.get("sources") or [] if s.get("url")]
            if urls:
                rows.append("Written from: " + ", ".join(urls[:6]))

    # where the user is: the first sentence that has not gone by yet
    here = None
    if at is not None and kind in ("video", "manga") and sentences:
        if kind == "manga":
            page = int(at // page_secs)
            here = next((i for i, s in enumerate(sentences) if s["start"] // page_secs >= page), len(sentences))
            rows.append(f"Where they are: page {page + 1} (marked ▶ below)")
        else:
            here = next((i for i, s in enumerate(sentences) if s["end"] > at), len(sentences))
            rows.append(f"Where they are: about {_clock(at)} in (marked ▶ below)")

    body = []
    if sentences:
        lo, hi = _about_window(sentences, here, max_chars)
        if lo > 0:
            body.append("[… the earlier part is left out …]")
        page = None
        for i in range(lo, hi):
            s = sentences[i]
            if i == here:
                body.append("▶ the user is here")
            if kind == "manga":
                p = int(s["start"] // page_secs)
                if p != page:
                    page = p
                    body.append(f"[page {p + 1}]")
                body.append(s["text"])
            elif kind == "video":
                body.append(f"[{_clock(s['start'])}] {s['text']}")
            else:
                body.append(s["text"])
        if here is not None and here >= hi == len(sentences):
            body.append("▶ the user is here (the end)")
        if hi < len(sentences):
            body.append("[… the rest is left out …]")

    note = [f"(A note from the app, not from the user — they do not see it. The user opened this "
            f"conversation from {what}, to talk about it with you.", "", *rows]
    if body:
        note += ["", f"{text_label}:", *body]
    else:
        note += ["", "The app has no text for it on hand; go by the title, and look it up if you have web tools."]
    note += ["",
             f"Talk about it the way a friend who has {done} it too would: what happens in it, what "
             "someone meant, a line they did not follow, what you made of it. "
             + ("They may not have got past the ▶ mark, so do not give away what comes after it unless they ask. "
                if here is not None and here < len(sentences) else "")
             + ("Go by the text above rather than by memory when the two differ, and say so plainly when "
                "something they ask about is not in it. " if body else "")
             + "The rules do not change: Japanese only, and the same "
             "<fix>/<reply> shape. The user's message follows.)"]
    return "\n".join(note)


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
