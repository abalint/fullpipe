# Newsroom — a one-subscriber Japanese information environment

Status: premise and shape agreed 2026-11-28. Build in progress — see
**Phases** at the bottom for what exists. Sections marked *provisional* are
the implementation plan, not yet code.

## Premise

Every piece of information the user takes in by choice comes through the
app, in Japanese, chosen for them, and measured by the existing ledger.

- **The AI layer is permanent, not a bridge.** Some of what the user needs
  (Denver local news, AI research news, their game communities) will never
  exist in Japanese. Something has to create it, at any fluency.
- **Two separate dials.**
  - *Language level* — created text is written against the known-word
    ledger and rises with it until it is ordinary adult Japanese.
  - *Native vs created* — never reaches zero. Native content sits beside
    created content in every topic from the start.
- **The point is Japanese, and a normal adult life inside it.** The user
  must not lose information they need by leaving English.

**The front page is everything, not a newspaper** (user, 2026-11-29). It
is where the user reads the internet: current events, pop culture, what
people are just talking about, comic books, game news — drawn from X (via
Yahoo!リアルタイム and Togetter), 5ch, the Japanese blogs, Hacker News, the
press. Reddit is dropped for good (user, 2026-11-29). The talk desks are
judged by "are people talking about it?", harvested every run, and the
edition is ordered mixed across desks rather than news-first. The
standalone 5ch thread reader is gone; a thread worth reading is an item
on the page. Details: `skills/newsroom/DESKS.md`.

## Desks

The things the user currently leaves Japanese for. Each desk is a brief
(a section of `skills/newsroom/DESKS.md`), not a skill.

| Desk | Source side | Form |
|---|---|---|
| Local (Denver / Colorado) | English only | created |
| Issues that affect the user (policy, money, things to act on) | English | created |
| Maths and science | English + Japanese | created + native |
| AI developments | English + Japanese | created + native |
| Zeitgeist, US (national and culture press, Hacker News — Reddit is closed to scripts, see below) | English | created |
| Zeitgeist, Japan (what the Japanese internet is talking about) | Japanese | native + context note |
| Pop culture, both countries | both | both |
| Consumer tech, Apple and Samsung first *(added 2026-11-30)* | Japanese-rich + English | native + created |
| Gaming news at large and upcoming releases *(added 2026-11-30)* | Japanese-rich + English | native + created |
| Communities: Pokémon, Elden Ring, handhelds, GTA6 | Japanese-rich | native pass-through |
| Communities: Crimson Desert, Hitman | mixed | native press + created |
| Communities: comic books, Old School RuneScape, Guild Wars | English only | created |

**Reddit cannot be a source** (found 2026-11-28): every unauthenticated
route is blocked and the public API is closing. The plan to mirror
/popular and the user's subreddits is replaced by the press each one drew
on and each game's own official feed. What is lost is Reddit's comments;
Hacker News is the only open English discussion source.
`skills/newsroom/SOURCES.md` lists what was verified readable.

The Japan zeitgeist desk is the "don't know what I don't know" desk: it is
filled taste-blind, like the explore lane in /recommend.

## Item kinds, by cost

- **Pass-through** — native Japanese text, one-line "why this matters" note.
  The bulk of the feed.
- **Written** — a Japanese article written from English sources.
- **Deep** — an article paired with a video or a longer idea piece.
- **Opinion digest** — for a big topic: the facts, then the main camps of
  opinion, each with a few real comments. Japanese comments appear as
  written; English ones are translated and **labelled as translated**, so
  the reader always knows which Japanese is native.

No English synopsis anywhere. Summaries are simple Japanese. No Anki cards.
Per-item processing is: summary, core-vocabulary highlight, correct word
units. (The word-unit parser is being rebuilt separately by the user; the
newsroom stores raw text and computes units at prepare time so a new parser
can be swapped in without rewriting content.)

**Readings and word units are proofed, not trusted** (2026-11-29, UNITS.md).
The furigana over a word and the reading in its popup must be right, and no
parser gets a news page's homographs, names and counters right on its own.
So every published item gets a proof pass by an agent (`tools.units`, the
layer manga volumes use too): corrections are stored beside the article as
patches over the parser's draft, keyed by sentence text, and the edition
row says whether the item is `proofed`. A new parser changes the draft the
patches sit on; the ones that still fit keep working, the rest fall back to
unproofed and are redone.

## Obligations

1. **Coverage.** The local / issues / AI / science desks are not
   taste-ranked. If it matters, it appears.
2. **Accuracy.** The newsroom is the user's only source for things they act
   on. Every created piece stays within its sources, links them, and is
   checked by a second agent against them before publishing. Urgent items
   are marked urgent.
3. **Level.** Created text tracks the known-word set, exported fresh each
   run.

## Presentation

No choice friction: the only choice is the mode. Inside a mode everything
is decided.

- **Channels**, each with exactly one thing up next: Radio (news bulletins,
  podcasts) · Drama · Anime · YouTube · Front page (reading) · Manga/books.
  Nothing ends; the next item starts. Skip is the only control and is a
  signal.
- **The app opens on the channel that fits the hour.** The user's pattern:
  audio first thing, video and reading through the day, audio again at the
  end of the day. Other channels stay one tap away.
- **The front page is a headline list** (old-reddit style): a headline in
  simple Japanese; tapping expands in place to summary → body → reactions →
  related video.
- **One story, several forms.** A Japan/world story can be a native audio
  bulletin in the morning and a native TV clip later. Created desks have no
  broadcast: they are text only, read at midday, and lead the front page.

### Audio rules (decided)

- Morning and evening audio is **native only**. Nothing created is voiced:
  ElevenLabs credit is reserved for manga and the user's other uses.
- Morning lineup: an easy native podcast at 80 %+ comprehension, then
  native news bulletins.
- Evening lineup: mostly the audio of what was read and watched that day.
- The user does not read transcripts for audio. Audio items get the light
  pass only (transcript → known-word share → listening credit), no curation.
- "80 % comprehension" has no direct measure. Known-word share is the
  stand-in; the threshold is found by trial from skips and abandons. No
  post-listening tests.

## Running it

- **A run ends with everything usable.** Videos are curated to `staged`,
  not left `prepared`; clips are attached; the edition is published. There
  is no "download only" outcome the user wants (2026-11-29).
- **Once a day, unattended.** Built overnight after 01:00 Denver time (the
  Opus session allowance reset), finished before the user is up. The same
  run does the /recommend top-up the user now starts by hand.
- Started by the Mac's scheduler as a headless Claude Code run, not a cloud
  agent (the ledger, Pi and phone sync are on the home network) and not a
  loop in an open session.
- Prerequisites: the Documents permission grant for background jobs (the
  same wall that keeps the sync server hand-started), a scheduled wake,
  pre-approved commands with nothing destructive among them.
- If the GPU PC is off, items needing speech recognition wait a night; the
  rest of the run carries on.
- The first row of each morning's front page is a status line: built,
  failed, waiting.

### The nightly run, as built (2026-11-29)

- **One entry point:** the `/nightly` skill (`skills/nightly/`) — video
  top-up via `/recommend` end to end, the edition via `/newsroom`, news
  clips, the Clips feed's cuts for the newly staged videos
  (`tools.clips sweep`), status line, `~/immersion/nightly/log.jsonl`.
- **Started by a program, not a waiting session:** the sync server's own
  clock (`server/nightly.py`; config `nightly: {enabled, at, catch_up_hours}`,
  default 22:00) runs `tools/nightly.sh` once a day, detached, so a server
  restart does not end the night. A time missed while the Mac slept is
  caught up for up to 8 hours. `GET /nightly` reports it, `POST /nightly/run`
  starts one now. (The launchd plist is only for a machine where the server
  is not kept running — never both.) The script starts the sync server if it is down, runs one headless
  `claude -p "/nightly" --permission-mode auto` under `caffeinate`, and
  exits when it does. The launch denies `adb`, git writes, `sudo`,
  `launchctl` and deletions under `~/immersion` and `/Volumes` for that run
  only. A transcript of each night is `~/immersion/nightly/<day>.jsonl`.
  If the run dies with nothing published, the script writes the edition's
  status line itself.
- **Never run for a whole night yet.** A skill was confirmed to run
  headless; a full night with background subagents has not been watched.
  The server's clock needs no Full Disk Access grant (the hand-started
  server already reads `~/Documents`). A sleeping Mac runs late, on wake,
  unless it is woken: `sudo pmset repeat wakeorpoweron MTWRFSU 21:55:00`.
- Writer and checker briefs are files (`skills/newsroom/WRITER_BRIEF.md`,
  `CHECKER_BRIEF.md`); a `world` desk was added.

## Learning from behaviour (started 2026-11-29)

**2026-12-10 — the picker now runs on it.** Until this date the behaviour
below was only *read* by the judge, through `engage recent` and the prose
digest in `taste.md`; picks were made in two lanes with a quota and
"standing lanes" per stated interest. That is gone. `tools/mix.py` turns
every sent video into a reward (thumb, replay, finish, drop, delete), files
it under genre / format / channel / audio-or-video / how it was found /
look-alike titles with a 21-day half-life, and draws each slate by Thompson
sampling with diminishing returns per kind and channel (unwatched stock
counts as already taken) over an audio shelf and a video shelf. The judge
in `/recommend` only vouches for quality and labels. New material comes
first from the related rail of liked videos (a sideways step); on the
record so far a new channel found that way was rejected 0 of 9 times, one
found by keyword search 43 % of 123. `python -m tools.mix state` shows what
it believes; `backtest` checks it against what then happened.

The user's requirement for recommendations, in his words: an endless stream
of enjoyable content, imperceptible to him, that learns from constant
activity and keeps experimenting with lanes — not rules about kinds ("no
travel vlogs" is wrong: sometimes, not all the time), not mass appeal in
place of niche discovery, and no reading of star averages as verdicts.

- **Recording** (built): `behavior_events` in the ledger. `choice` — when a
  video starts, the phone silently sends every ready, unwatched video that
  was on offer (`POST /events`, mobile `choice.ts`); `removed` — a delete
  leaves a tombstone of what the episode was and how far it got, so a
  delete without watching survives the ledger unwind. Where a video is
  dropped and how much is scrubbed past were already in the play ranges.
- **Outcomes and models** (built): `tools/engage.py` derives per-episode
  outcomes (started, completion, abandoned-at, skipped, plays, replayed,
  picked / passed-over, removed-unwatched) and fits small models from what
  is known before watching — including "how long since the last one like
  this", so satiation is learned, not coded. Stored in `models`
  (`engage_finished`, `engage_replayed`).
- **2026-11-28/29 is not signal.** The user emptied the queue on the 29th
  for the switch-over, not as a verdict; delete records backfilled for it
  were removed. A bulk action is not taste — ask before learning from one.
- **Where it stands:** on 318 started episodes, *replayed* is predictable
  (0.76 on later episodes it never saw; 0.50 is chance); *finished* is not
  (0.52) — he finishes 77 % of what he starts, so it carries little
  contrast. Choice data starts from zero today. The models steer nothing
  yet.
- **Rating** is thumbs now (👎👎 👎 👍 👍👍, stored as 1/2/4/5; an old ★3
  shows as no thumb) — optional, a clean explicit signal when given.
- **One way of playing** (built 2026-11-29): whatever ends rolls on to
  what follows — the next episode of a box set, or for a standalone video
  the next ready one on the phone in the server's order (`GET /upnext`,
  `tools.engage.upnext`: a randomised ranking from the model's odds, so a
  better bet comes earlier but nothing is ranked out; reshuffled daily).
  A ⏩ button skips to the next at any moment. The lists are never
  reordered or locked — the user picks freely; this only decides what
  autoplay and skip roll on to. Picks, roll-ons and skips are all recorded
  (`choice` with `via`, `skip` with how far in).
- **Done videos clear overnight** (built 2026-11-29, mobile `cleanup.ts`):
  finished or skipped, last touched before today's 04:00, not on the
  Listen shelf, nothing unsynced. Supersedes the July "never auto-delete"
  rule. The swipe-delete confirmation is gone.
- **Next:** the up-next stream with skip (every item answered: stayed or
  skipped); front-page opens, reads and dismissals as inputs; then
  `/recommend` allocating its lanes from the predictions with a share
  always reserved for experiments on what the model is least sure of.

## Not decided

- Looking things up: an ask box answered in Japanese.
- Closing the other doors: blocking English apps, or the app as launcher.
- Retention of old news items.
- Japanese definitions in the tap popup (today: English JMdict glosses).

## Implementation

Reuses the page pipeline (`tools/pages.py`, the Read tab's thread reader)
and the manga reader's read-sitting accounting.

Built (2026-11-28):

- **A news item is a text episode**: `news_<YYYYMMDD>_<key>` under
  `<work_dir>/episodes/`, ledger kind `news` (a read kind), with the same
  `transcript.json` the page and manga kinds write, so coverage, paint,
  definitions and taps work unchanged. It is **not a queue job** — thirty
  items a day would bury the Queue and Read tabs; the edition lists them.
- **Blocks on a pseudo-clock.** An item is a run of blocks (headline ·
  summary · note · body paragraph · reaction), 30 pseudo-seconds each, as
  manga pages are. A `read` sitting's played ranges are the blocks that
  were on screen, so exposure credit is what was actually shown, the
  finished marker follows from the sittings, and reading speed is measured.
  A collapsed headline credits nothing.
- **An edition** is the day's ordered index,
  `<work_dir>/news/editions/<YYYY-MM-DD>.json`: urgent first, then the
  skill's `rank`. It carries a `status` line and can exist with no items —
  that is how a failed night shows on the phone.
- **`tools/news.py`** — the agent writes, the tool is dumb. `check` reports
  a draft's known-word share and its unknown words without staging or
  recording anything (the writer's loop is write → check → revise); `add`
  stages it and lists it (re-adding the same key replaces); `status` sets
  the edition's line. It refuses a created item with no source and a native
  item with no origin, and a reaction that does not say whether its
  Japanese is native or translated. The authored file is kept beside the
  staged ones (`article.json`) so word units can be recomputed when the
  parser changes.
- **Server**: `GET /frontpage[?date=]`, `GET /news/{id}` (MOBILE.md).
- **Phone**: the News tab (`#/front`, `views/front.ts`, `news.ts`) — a
  headline list that expands in place with the thread reader's tappable
  tokens; reactions grouped by camp and labelled 原文 (native) or 訳
  (translated); day paging; the edition and every item cached for offline.
  Built and tested, **not yet installed on the phone**.
- **Skill** `/newsroom` (`skills/newsroom/`): harvest → triage → link to
  running stories → write ⇄ check → verify by a second agent → publish.
  `SOURCES.md` is the verified source list, `DESKS.md` the desk briefs.
  First run 2026-11-28.

- **Pictures** (2026-11-30): every item gets a card picture when a source
  has one — `tools.news add` calls `tools.thumbs.grab`: the article's own
  `image` (the curator's pick), else the attached clip's thumbnail, else the
  share picture (`og:image`) of `origin.url` / the sources in order; a small
  JPEG at `<episode_dir>/thumb.jpg`, `thumb.none` when nothing has one.
  `GET /frontpage` stamps each item `image`, `GET /thumb/<id>` serves it.
  The News tab shows it beside the headline (kept on the phone with the
  bundle, so offline too) and the home-screen widget on the item's card.
- **Related video** (2026-11-29): `tools.news clips` searches the four
  broadcaster channels for a story's keywords and keeps only clips uploaded
  in the last two days; `tools.news attach` queues the chosen clip as a
  *light* job (a `light` flag on the queue row: Stage 1 only, staged
  without curation, not counted as watchable stock) and writes it onto the
  item. On the phone the article's footer shows 準備中 → ⬇ → 🎬 as the clip
  moves from the pipeline to the server to the phone; staged clips download
  themselves in the background. Clips are kept out of the front page's 動画
  list and folded into one collapsed "News clips" section on the Queue tab.
  **Back to back (2026-12-05, mobile `newsclips.ts`):** a news clip rolls on
  (end card, autoplay, ⏩) only to the next news clip on the phone, and the
  one left behind is deleted at once — phone file and server row, its
  sitting and marks flushing ahead of the DELETE — instead of waiting for
  the overnight sweep; the article's footer then reads 🎬 見た.
- **動画 on the front page** (2026-11-29): every ready, unwatched video —
  curated YouTube picks and box sets — listed under the day's articles
  with the Queue tab's own rows.
- **Removing and progress** (2026-11-28): swipe a headline to hide it (a
  reversible `dismissed` flag on the edition row, `POST /news/{id}/dismiss`);
  blocks read per row and a characters-read line for the edition, from the
  phone's own read sittings.

Still to build:

- **A story record** linking follow-ups across days (today: the `story`
  key on edition rows, read back by the skill).
- **Radio** and the channel home screen.
- Retention: nothing prunes old items yet, on the Mac or the phone.

## Phases

1. Source survey — which sources can be read unattended. *(done
   2026-11-28 → `skills/newsroom/SOURCES.md`)*
2. `tools/news.py` + edition index + `/frontpage`. *(done 2026-11-28)*
3. Phone front page. *(built and tested 2026-11-28; not installed)*
4. `/newsroom` skill and desk briefs *(written 2026-11-28)*; first
   hand-run edition *(done 2026-11-28 — see First edition below)*.
5. Radio lineup.
6. Nightly unattended run (can be proven early with `/autopilot` alone).
7. Channel home screen.

## First edition — 2026-11-28 (hand-run test)

55 items, about 79,000 characters, built by 7 writer agents and 7 checker
agents in roughly an hour. Checkers changed 30 of the 58 articles they
read (attributions, dates, overstated "many", mistranslated quotes, one
wrong summary of who a Gmail change affects) and blocked none; 3 were
duplicates across desks and were set aside by hand.

What it showed:

- **The level targets are not reachable today.** Created text averaged
  75 % known words (61–94 %), native pass-through 55 % (39–77 %). The
  ledger holds about 4,500 known words and files ordinary news vocabulary
  (事故, 計画, 法律, 政府, 影響, 発表) as learning or unknown — the user's
  input so far is drama, anime and YouTube. Writers stopped where going
  further meant dropping facts. The targets in the skill (summary ~100 %,
  body 90 %) need replacing with something honest; undecided.
- **The edition is far too long for a day** — several hours of reading at
  a learner's pace. Desks reached back up to a week because it was the
  first run, but a normal day will still be large. How to cut (fewer
  items, shorter items, or headline-and-summary only for most) is
  undecided.
- **Desks duplicate stories** when run in parallel (Riemann proof, Nvidia,
  an obituary). The lead needs a dedupe pass before verification.
- **Item loads are slow.** `/transcript` takes 4–12 s per item (it
  recomputes the ledger's global lists on every request — the same cost
  video episodes pay), so opening an item not yet prefetched waits, and
  prefetching an edition takes minutes.
- **`tools/pages.py` was broken by a 5ch markup change** (read.cgi 07.8.46,
  2026-11-27); the post regex is fixed and tolerant of extra attributes.
- Writers did not always set `key`, so some ids are hashes. Harmless.
