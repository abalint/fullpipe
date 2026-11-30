"""The AI chat's runner, inside the sync server.

The phone's Chat tab posts what the user typed (POST /chat/{id}/messages);
the server stores it (tools.chat) and wakes this thread, which hands the
turn to a headless Claude Code run and stages the answer so the phone can
show it as tappable, measured text.

  - One Claude Code session per conversation. The first turn starts it
    (`claude -p --session-id <uuid>`), every later turn resumes it
    (`--resume <uuid>`), so the agent holds the whole conversation itself —
    it is not handed one message at a time with the history pasted in. A
    session that cannot be resumed (its file is gone) is replaced by a fresh
    one that is told the conversation so far.
  - A conversation opened from something in the app (the 💬 on a video, a
    manga volume, a news item, a clip) carries `about`; its session's first
    turn opens with a note holding that thing's title, synopsis, text and
    where the user is in it (tools.chat about_context).
  - Messages sent while the agent is still writing are not lost and not
    answered one by one: when a turn lands, everything that arrived
    meanwhile goes to the agent as the next turn, together.
  - The agent runs in its own directory (<work_dir>/chat/agent) with no
    project settings, no MCP servers and only the tools named in config —
    it is a conversation partner, not something that can touch this machine.
  - A server restart mid-turn loses nothing: messages still pending are
    picked up at start.

config.json:  "chat": {"enabled": true, "model": "opus",
                       "tools": ["WebSearch", "WebFetch"], "timeout": 180}
"""

import json
import os
import queue
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from tools import chat as C

SYSTEM_PROMPT = """\
You are the user's Japanese conversation partner inside their Japanese immersion app. \
The user is an adult English speaker learning Japanese by reading and listening to a lot of it. \
Everything you write is shown in a reader where they can tap any word for its reading and meaning, \
so write real Japanese at a natural level — do not simplify the vocabulary, and do not explain words unless asked.

Talk like a friendly native speaker of about their own age: relaxed spoken Japanese (casual, not stiff, not textbook). \
Answer what they said, have opinions, and keep the conversation moving. Match their length: a few sentences for \
small talk, more when they ask you to explain or tell them about something. When they ask a real question, give a real answer.

Write ONLY Japanese. Never English, never romaji, no translations, no readings in brackets — even when they write to \
you in English or ask for English. (Names and terms normally written in Latin letters are fine.) \
Plain text only: no markdown, no bullet lists, no headings, no emoji. Separate paragraphs with a blank line.

Every turn has exactly this shape:

<fix>the user's message as a native speaker would have written it</fix>
<reply>your reply</reply>

The fix comes first and follows these rules:
- If any part of their message is in English (or another language), the fix is the whole message in natural Japanese.
- If their Japanese has a mistake or reads unnaturally (wrong word, particle, form, word order, or simply not how \
anyone would say it), the fix is the whole message the way a native would write it, keeping their meaning and their casual tone.
- The fix is only the rewritten message: no explanation, no quotation marks, no comment on what changed.
- If their Japanese was already natural, leave the fix out completely (no <fix> tags at all). Do not rewrite \
correct Japanese just to make it different.
- When several messages arrive together (separated by blank lines), treat them as one turn: one fix covering all of \
them, one reply.

A conversation can open with a note from the app, in (parentheses), saying the user opened it from something \
they are watching or reading there — a video, a manga volume, a news article — with its text. That note is \
context, not a message to answer or correct: the fix only ever covers what the user themselves wrote.

If you have web tools, use them when the answer depends on current facts, and still answer in Japanese in the same shape.
"""

DEFAULT_TOOLS = ("WebSearch", "WebFetch")


def settings(cfg):
    s = cfg.get("chat") or {}
    tools = s.get("tools")
    return {"enabled": bool(s.get("enabled", True)),
            "model": str(s.get("model") or "opus"),
            "tools": [str(t) for t in (DEFAULT_TOOLS if tools is None else tools)],
            "timeout": float(s.get("timeout", 180)),
            "claude": str(s.get("claude") or "claude")}


def agent_dir(cfg):
    d = C.chat_root(cfg) / "agent"
    d.mkdir(parents=True, exist_ok=True)
    return d


def command(cfg, session_id, resume):
    """The headless run for one turn (the turn's text goes in on stdin)."""
    s = settings(cfg)
    tools = ",".join(s["tools"])
    cmd = [s["claude"], "-p", "--model", s["model"],
           "--resume" if resume else "--session-id", session_id,
           "--system-prompt", SYSTEM_PROMPT,
           "--tools", tools,
           # nothing of this machine's own setup rides along
           "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
           "--output-format", "json"]
    if tools:
        cmd += ["--allowedTools", tools]
    return cmd


class AgentError(RuntimeError):
    pass


def _run(cfg, session_id, resume, text):
    env = dict(os.environ)
    # the server may be started by launchd or a bare shell: find the CLI
    env["PATH"] = os.pathsep.join(
        [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
         env.get("PATH", "/usr/bin:/bin")])
    try:
        out = subprocess.run(command(cfg, session_id, resume), input=text,
                             capture_output=True, text=True, cwd=agent_dir(cfg),
                             env=env, timeout=settings(cfg)["timeout"])
    except FileNotFoundError:
        raise AgentError("the claude CLI is not installed on the server")
    except subprocess.TimeoutExpired:
        raise AgentError("the agent took too long")
    try:
        res = json.loads(out.stdout)
    except ValueError:
        raise AgentError((out.stderr or out.stdout or f"exit {out.returncode}").strip()[-300:])
    if out.returncode != 0 or res.get("is_error") or not (res.get("result") or "").strip():
        raise AgentError(str(res.get("result") or out.stderr or f"exit {out.returncode}").strip()[-300:])
    return res["result"]


def run_agent(cfg, conv, text):
    """One turn: the agent's raw answer to `text`, in the conversation's own
    session. Falls back to a fresh session that is told the conversation so
    far when the session cannot be continued."""
    sid = conv["session_id"]
    started = bool(conv.get("session_started"))
    # a conversation opened from a video / manga / article: the session's
    # first turn opens with what the app has on it (tools.chat about_context)
    topic = C.about_context(cfg, conv.get("about"))
    topic = topic + "\n\n" if topic else ""
    try:
        raw = _run(cfg, sid, started, text if started else topic + text)
    except AgentError as first:
        if str(first).startswith(("the claude CLI", "the agent took")):
            raise
        # not resumable (or the id was taken by a turn that died half-way)
        sid = str(uuid.uuid4())
        history = C.history_text(conv)
        recap = (f"(This conversation was already under way. So far:\n{history}\n\n"
                 f"Carry on from there; the user's next message follows.)\n\n" if history else "")
        try:
            raw = _run(cfg, sid, False, topic + recap + text)
        except AgentError:
            raise first
    C.set_session(cfg, conv["id"], sid, True)
    return raw


class ChatRunner:
    """Answers pending messages, one conversation at a time."""

    def __init__(self, cfg, agent=None):
        self.cfg = cfg
        self.agent = agent or run_agent  # (cfg, conv, text) → raw answer
        self._q = queue.Queue()
        self._thread = None

    def wake(self, cid):
        self._q.put(cid)

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="chat-runner", daemon=True)
            self._thread.start()
            for c in C.summaries(self.cfg):  # turns a restart interrupted
                if c["busy"]:
                    self.wake(c["id"])

    def _loop(self):
        while True:
            cid = self._q.get()
            try:
                self.answer(cid)
            except Exception as e:  # never let the runner die for good
                print(f"chat {cid} failed: {str(e)[:200]}", file=sys.stderr)

    def answer(self, cid):
        """Answer everything pending in one conversation; again for whatever
        arrived while the agent was writing. Returns the number of turns."""
        turns = 0
        while True:
            conv = C.load(self.cfg, cid)
            waiting = C.pending(conv) if conv else []
            if not waiting:
                return turns
            ids = [m["id"] for m in waiting]
            try:
                raw = self.agent(self.cfg, conv, "\n\n".join(m["text"] for m in waiting))
                fix, reply = C.parse_reply(raw)
                C.add_reply(self.cfg, cid, ids, fix, reply)
            except Exception as e:
                C.fail(self.cfg, cid, ids, e)
                print(f"chat {cid}: {str(e)[:200]}", file=sys.stderr)
                return turns
            turns += 1
