---
name: nightly
description: The one entry point for the fullPipe Immersion Workstation's unattended night run. `/nightly` does everything the user would otherwise start by hand — tops up the watchable video stock (`/recommend`, end to end, every pick curated to staged), builds the day's Japanese front page (`/newsroom`: harvest, write, verify, publish), pairs Japan and world stories with broadcaster clips, has the server cut the Clips feed's clips for every newly staged video, and leaves a status line on the phone and a log on disk. It is started once a night by a scheduled program (`tools/nightly.sh`, launched by the sync server's clock), never by a waiting session, asks nothing, and ends when the work is done. Use for "/nightly", "run the nightly pass", "run the whole pipe", "do tonight's run".
---

# /nightly — the whole pipe, once

You are the lead of tonight's run. Nobody is watching and nobody will
answer: **never ask a question, never wait for approval.** When something
is blocked, skip it, record it, carry on. The run is finished only when
everything it started is usable — videos `staged` and their Clips-feed
clips cut, the edition published, news clips attached — or recorded as
failed. Then stop; there is no loop.

This file is the order of work. The rules live in the skills it calls:
read `NEWSROOM.md`, `skills/newsroom/SKILL.md` and
`skills/autopilot/SKILL.md` before starting, and `CLAUDE.md` (user data
rules: never touch the phone app's data, the `library` share, or anything
under `~/immersion` you did not create tonight).

## Conventions

- Run every command from the project root (`FULLPIPE`, this skill's
  symlink resolved, two directories up) with `PY=.venv/bin/python`.
- `DAY=$(TZ=America/Denver date +%F)` is tonight's edition.
- One scratch directory for the run; each subagent gets its own
  subdirectory of it.
- Subagents run in the background and report back. **Do not end your turn
  while any is still running or any step below is undone** — in a headless
  run, ending the turn ends the night.
- Hard limits, even if a step seems to need them: no `adb`, no deleting or
  moving anything under `~/immersion` or `/Volumes`, no git commits or
  pushes, no edits to skills, code or config. A night run produces
  content; it does not change the system. If something looks broken,
  record it in the log for the user.

## Step 0 — preflight

```sh
$PY -m tools.news edition                     # what the phone has now
curl -s -m 5 "$SERVER/health"                 # SERVER: `$PY -m tools.stock` reports `server_up`; the address is `tailscale ip -4` : server.port
curl -s -m 6 "$GPU/health"                    # GPU = asr.gpu_url from config.json
$PY -m tools.stock --brief
```

- **An edition for `DAY` already has items** → a run already happened
  today. Do a short top-up run (window = since that edition's `built_at`),
  not a second full one.
- **Server down** → `nohup $PY -m server.app >> server.log 2>&1 &`, wait
  ten seconds, check again. Still down: the news can still publish (the
  phone will get it when the server returns); video work is skipped and
  recorded.
- **GPU PC down** → videos and clips cannot be transcribed tonight. Skip
  the video lane and the clip step, say so in the status line, and let
  the next night pick them up. Everything else proceeds.

## Step 1 — start both lanes at once

**Daily shows first** (a standing order, not a pick — the user wants the
newest episode of each, every day, whatever the stock says):

```sh
$PY -m tools.daily enqueue     # each show's newest episode (today: OK!Cozy up!)
```

Each one it enqueues (`created: true`) or finds still `prepared` is part of
tonight's video work: it gets a curate subagent like any other prepared
episode and must end `staged`. When there is no new episode tonight
(weekend, holiday) and the newest is already watched, the tool takes the
newest unwatched one from the backlog instead (`backlog: true`) — curate it
the same way. Nothing unwatched left in the feed is fine: note it and carry on.

**Video lane.** Follow `skills/autopilot/SKILL.md` for one tick: measure,
and when it says to act, spawn its recommend subagent (which runs
`/recommend` end to end — every pick `staged`) and curate anything already
`prepared`. A pick that is only downloaded is not finished. When the lane
reports, re-measure; anything left `prepared` or `curating` gets a curate
subagent before you close.

**News lane.** Follow `skills/newsroom/SKILL.md` as lead: Step 0 (read the
last three editions, write the running-stories file), then launch the
writers from its "Running it in parallel" table with
`skills/newsroom/WRITER_BRIEF.md`.

Launch the recommend subagent and all writers in one message so they run
together.

## Step 2 — as writers report

For each writer, in the order they finish:

1. **One story, one article** (newsroom Step 4.5): compare its headlines
   with what other writers have already reported and with tonight's
   published items; set duplicates aside in that writer's `dropped/`.
2. **Editorial hold**: set aside anything the desk brief says to skip that
   slipped through — above all, gossip or allegations about a named person
   resting on anonymous posts or reposts.
3. Launch its checker with `skills/newsroom/CHECKER_BRIEF.md`.
4. When the checker reports: publish everything it passed
   (`$PY -m tools.news add`), leave out anything marked DO NOT PUBLISH.
5. **Proof the readings and word units** of what was just published
   (newsroom Step 6.5): launch proofing agents over that writer's item ids
   with the brief in `UNITS.md`. Not optional — an unproofed item shows
   wrong furigana on the phone.

## Step 3 — news clips

Newsroom Step 7, for tonight's published `japan`, `world`, `buzz-jp` and
`us` items. Skip entirely when the GPU PC is down.

## Step 3.5 — the Clips feed

Two different things are called clips. Step 3's are broadcaster videos
attached to articles. These are the phone's Clips tab (`tools/clips.py`):
a ~30 s cut around every pick the curate pass made. Nothing is judged
here — the picks are the curation; this step only makes sure the cuts
exist. A standalone video is deleted the night after it is watched, so its
clips must be cut while it is still on the Mac, and the server's own
cutter only wakes every 15 minutes — after you stop, the Mac may be asleep
before it does.

Run it **after the video lane has finished** — every pick of tonight's is
`staged` or recorded as failed. (Step 3's news videos are not part of the
feed and are never cut.)

```sh
$PY -m tools.clips sweep      # the server cuts everything it can and answers when done
```

Usually minutes. It can run much longer when there is a backlog of lines
for ★ / should-know words to cut from series on the media server (about
15 s a clip) — tonight's videos are cut first, so run it in the background
and carry on with Step 4's other items; `$PY -m tools.clips uncut` (instant,
no server needed) shows whether tonight's videos are done. Once `uncut` is
empty the rest of the sweep is not worth staying up for — close the run.

It prints `{"cut": n, "total": …, "servable": …, "uncut": {episode: [missing, picks]}}`.

- `uncut` empty → done.
- `uncut` not empty → run it once more. What is still listed after the
  second pass could not be cut (a pick whose line is not in the
  transcript, a video that will not decode); record those episode ids
  under `broken` in the log and move on. Never delete or re-curate
  anything to make the list empty.
- The command fails (server down or an old server without the endpoint) →
  record `"clips feed: not swept"` under `skipped`; the server's timer
  will cut them when it is next up. Do not restart a running server for
  this.

This step does not need the GPU PC. It runs even on a night when no new
video was staged — it also cuts lines for newly ★'d and should-know words.

## Step 4 — close

0. `$PY -m tools.news unproofed "$DAY"` must print `[]`. Re-launch a
   proofing agent over anything left; if it still cannot be finished, say
   so in the status line (`読み未確認：2本`).
1. Status line (newsroom Step 6): Japanese, short, honest — item count by
   desk, what failed, what is waiting (videos still in the pipeline, clips
   queued, GPU down).
2. Confirm the end state: `$PY -m tools.stock --brief`; no job of
   tonight's left in `prepared` / `curating` unless recorded as failed.
   If a video reached `staged` after Step 3.5 ran, run
   `$PY -m tools.clips sweep` again.
3. Append one line to `<work_dir>/nightly/log.jsonl`:

   ```json
   {"day": "2026-11-30", "started": "…", "ended": "…",
    "edition": {"items": 31, "by_desk": {"local": 4}, "held": 1, "blocked": 0},
    "clips": {"attached": 3, "searched": 9},
    "feed_clips": {"cut": 41, "total": 1731, "uncut": {}},
    "videos": {"picked": 8, "staged": 8, "hours_before": 6.1, "hours_after": 14.2, "failed": []},
    "skipped": ["gpu down: clips"], "broken": ["…anything the user should fix…"]}
   ```

4. Append the autopilot tick to its own log as that skill specifies.
5. Final message: the same facts in a few lines. Then stop.

## When things go wrong

| situation | move |
|---|---|
| a writer or checker dies or returns nothing | publish what the other desks produced; name the missing desk in the status line |
| a source is blocked or a feed is malformed | the writer skips it and reports; nothing to do |
| `tools.news add` refuses an article | it is not publishable as written; leave it out and count it |
| the session's usage limit is close | publish what is checked, set the status line, write the log, stop — tomorrow's run continues |
| nothing at all could be built | still set a status line for `DAY` so the phone shows why |
