---
name: recommend
description: Curiosity engine for the fullPipe Immersion Workstation — "what should I watch next?" Harvests candidate Japanese videos from YouTube's unauthenticated graph — above all the related-video rails around what the user actually finished, replayed and thumbed up (one step sideways into channels he has never seen), plus fresh uploads from channels that have landed and JP-native search — then YOU (this session — no cloud LLM) vouch for each candidate's quality and label it, and `tools.mix` decides the slate from the user's behaviour alone (what he played, dropped, deleted and thumbed), keeping it varied and keeping an audio shelf and a video shelf stocked. Then the whole pipeline runs unattended — enqueue, Stage 1, and parallel Opus subagents curating each pick to `staged` — with no questions asked. Bare `/recommend` does an open pass; `/recommend about <topic>` narrows the region. Reads the ledger's history as seeds; writes nothing to the ledger (the crawl pool is a separate discovery store). Use for "/recommend", "/recommend about X", "recommend me videos", "what should I watch", "find me something new to immerse in", "discover Japanese channels".
---

# /recommend — curiosity orchestrator

The discovery half of the workstation (`ytSearch/DESIGN.md`). Same topology as
`/immerse`: **the dumb tool (`tools.harvest`) fetches raw candidates; the
judgment is yours.** Harvesting hits YouTube's own graph unauthenticated — no
key, no account, no PO token, no cloud LLM. The one thing an API would normally
do here — expand taste into native search terms and judge candidates — **you do
inline**, the same way `/immerse` restores punctuation with a subagent instead
of `gpt-4o-mini` (the user prefers CLI/agent over cloud API).

```
  DUMB TOOL (tools.harvest)                 THIS SESSION (judgment, no API)
  seeds ─► run(related+search+rss) ──────► [YOU: find · vouch · label] ─► tools.mix draws ─► picks
            │                                        │                                    │
      YouTube graph, unauth              taste.md + rated history                enqueue → worker
      → discover.db (NOT the ledger)     → JP queries, scoring, clustering             │
                                                                                          ▼
                     Stage 1 (server worker) ─► prepared ─► N × Opus subagent (/immerse Stage 2) ─► staged
```

**One command, end to end, no input.** The user types `/recommend` (optionally
`about <topic>`, `comprehensible`, a count) and walks away: you pick, enqueue,
wait for Stage 1, curate every pick with parallel Opus subagents, and finish
with a report. Never call AskUserQuestion; every place this skill used to offer
a choice now has a default (below). The only hard stops are the Step 0.1 cold
start (no config / no ratings) and a broken toolchain you can't route around.

Why independent, not "harvest YouTube's algorithm": the personalized home feed
is unreachable unauthenticated (returns empty), and it optimizes watch-time /
centroid-convergence — the opposite of the novelty-seeking curiosity engine the
user wants. The reachable edges (similarity rail, search, RSS) are the right raw
material. (rec-system research 2026-07-06.)

**Who decides what (2026-12-10 — this replaced the two lanes and the quota).**
You find candidates and vouch for them: real voice, speech, made with craft,
worth an hour. You do **not** decide what the user is in the mood for, and you
do not balance the slate. `tools.mix` does both, from behaviour:

- every video sent earns a reward from what he did with it (thumbed up or
  replayed ≈ 1, finished ≈ 0.7, dropped ≈ 0.1–0.35, deleted unplayed = 0);
- one model is fitted to those rewards over everything curation recorded
  about each video — genre, format, topic tags, channel, the presenter
  profile, audio or video, **how it was found** — recent weeks counting
  most. It is fitted jointly, so a miss is blamed on what explains it: a
  bad video from a liked kind lands on its channel, not on the kind;
- the slate is drawn by Thompson sampling with diminishing returns: a kind
  just taken, or still unwatched on the phone, is discounted, so no slate
  fills with one shape, no channel shows up nightly, and a kind is not sent
  again until he has shown what he does with the last one.

There are no lanes, no quotas, no reserved slots for a kind or a channel, and
no rule in this file that names a genre. If he deletes three craftsman
interviews tonight, tomorrow's draw already knows. Why it was rebuilt: the
old explore lane searched *far* topics by keyword and 43 % of what it sent
from new channels was rejected (n=123), while new channels reached by a
**sideways step** — the related rail of a video he had watched — were rejected
0 of 9 times and almost never tried; the "standing lanes" turned each thing
he said into a daily slot (the same two creators every night); and nothing
he did reached the next pass except through a prose digest rewritten every
few weeks, which is how five days of deleted lectures were answered with
eleven 対談.

**Novelty is sideways.** New material comes mainly from one step out from
something he liked: same pull, different channel / subject / format. Far
jumps (an `ATLAS.md` cluster nobody has pointed at) are still allowed into
the longlist — a few — and compete on the same terms; `tools.mix` knows how
first tries and keyword finds have gone lately and prices them accordingly.

## Conventions

- `FULLPIPE` = project root (resolve this skill's symlink, go two dirs up). On
  this machine: `~/Documents/code/anki/fullPipe`.
- `PY = $FULLPIPE/.venv/bin/python` (3.12). Run every command **from `$FULLPIPE`**.
- Tool: `$PY -m tools.harvest {seeds | run | list | gate-speech | estimate-coverage | set-status}`.
- Discovery store: `<work_dir>/discover.db` — separate from `ledger.db` by
  design, so crawl junk never pollutes the event-sourced ledger. Harvesting
  writes only here.
- `taste.md` (optional): a hand-written or agent-written taste digest at
  `$FULLPIPE/taste.md`. The record in words (statements, vetoes); nothing ranks against it.

## Step 0 — preflight

1. **Config + ledger.** If `config.json` is missing, stop (see `/immerse` Step 0).
   If the ledger has **no rated episodes** (`harvest seeds` → empty `rated`), the
   recommender has no taste to learn from yet — tell the user to watch and rate a
   few things through `/immerse` first, then come back. A cold recommender guesses.
2. **Topic?** `/recommend about <topic>` → focused mode (Step 2 seeds from the
   topic). Bare `/recommend` → open mode. The size of a pass is **hours**
   (the caller's deficit, or about 6 h when nothing is said).
3. **Comprehensibility mode?** If the ask reaches for *easy-to-follow* content —
   `/recommend comprehensible`, "highly comprehensible", "stuff I can actually
   follow", "made for natives but easy", "low difficulty" — flip on
   **comprehensibility mode**. It composes with topic/open: it does **not**
   narrow the subject, it re-weights *toward what the learner can parse right
   now*. Three things change: Step 2 biases the query clusters toward easy-but-
   native genres (below), the speech gate runs **earlier and harder** (silent
   content is doubly useless here), and the Step 4.6 coverage estimate becomes a
   **ranking driver**, not just a displayed number. Crucial distinction the user
   drew: they want **native-audience** content that happens to be easy — *not*
   learner/graded material (slow-Japanese-for-learners channels, JLPT drills).
   High estimated coverage is necessary but not sufficient; a graded-reader
   channel scores high and is still a miss. Keep the native-viewer bar from
   Step 4.
   In the default (non-comprehensibility) pass the estimate is still **computed
   and shown** — it's cheap and informative — but novelty stays primary and you
   don't filter on it ([[recommend-novelty-over-centroid]]: taste is a guardrail,
   not gravity; comprehensibility is a *calibrator*, honored hard only when asked).
4. **The ask.** A bare pass needs nothing parsed. An ask with words in it
   ("something light", "more audio", "about X") shapes **what you go looking
   for** in Step 2 — it never becomes a quota or a reserved slot, and a
   standing statement in `taste.md` is not a lane. The only standing order
   is the daily show (`tools.daily`, run by the night pass), which is not a
   pick and is never chosen here.

## Step 1 — read the state

```sh
$PY -m tools.mix state --hours <H>   # what behaviour says, what is still unwatched, where to look
$PY -m tools.harvest seeds           # rated[], channels[], liked_video_ids[], blocked_channel_ids[]
```

`mix state` is the picture you work from:

- `shelves_hours` vs `shelf_floors` — how much unwatched **audio** and
  **video** is on the phone. The slate will fill whichever is short, so the
  longlist must contain enough of it.
- `unwatched` — what is already waiting. More of the same kinds will be
  discounted to near nothing; don't spend harvest on them.
- `kinds` / `genres` / `formats` / `topics` / `presenters` / `channels` —
  `pull` (how much this feature moves the odds once everything else about
  the video is accounted for; 0 = none), `liked` (the plain recent average,
  for comparison), `seen`, `waiting_or_recent` and `repeat_discount` (what
  one more of it is worth right now). Go looking where `pull` is positive
  and `repeat_discount` is near 1, and in kinds and topics **absent** from
  the tables (never tried). A low `liked` beside a `pull` near 0 means the
  misses were explained by something else — usually a particular channel —
  so the kind itself is still open.
- `found_by` — how picks have fared by the way they were found
  (`related|new` = a sideways step into a new channel; `search|new` = a
  keyword find).
- `related_seeds` — tonight's sideways starting points: videos he liked,
  drawn at random in proportion to how much, different every night.

`taste.md` is background: read its statements and its hard vetoes
(synthetic voices, AI imagery, no speech, blocked channels, horror) so you
can recognise what he means and gate quality. **Do not rank against it, and
do not turn anything in it into a share of the slate.** What he did
yesterday outranks what the digest said last week, and the tool has already
read what he did.

The rest of this step is reference for reading `harvest seeds` (used for
gates, RSS ids and presenter judgment — not for ranking):

Build a working model of the taste from:

- **Since 2026-11-30 the phone collects thumbs only** (rating 1/2/4/5 =
  👎👎/👎/👍/👍👍): reviews from that date have empty `axes`, `tags` and `note`,
  and `follow_state` no longer changes from the phone. That absence is not a
  signal — read the axes/chips/notes below as history where they exist, and
  lean on the thumb plus watch behaviour everywhere else.
- **rated[]** — the post-watch survey per episode (SURVEY.md): `{title, channel,
  rating, tags[], genre, format, topics[], axes{}, axis_valid{}, difficulty,
  taste_valid, adjusted_enjoyment, follow, note}`, best first. How to read it:
  - **`axes`** are graded 1–5 on their own vectors — `topic_pull` (did the subject
    grip me), `presenter` (did I enjoy listening to this person), `audio_fidelity`
    (recording), `speech_clarity` (delivery — fast/slurred vs clean), `difficulty`.
    Don't average them; each steers a different lever.
  - **`axis_valid` is the censor** (SURVEY.md §2). When a video was too hard
    (`difficulty` 5), the comprehension-dependent axes are marked `false` — trust
    only the `true` ones. The classic case: understood-nothing manzai where
    `presenter`=5 is valid but `topic_pull` is not → learn "more of this performer,"
    NOT "more of that topic." `taste_valid=false` / `adjusted_enjoyment=null` says
    the same about the overall star: keep the topic, don't read the low score as a
    taste-negative (revisit-when-stronger).
  - **`follow`** is a per-channel intent decoupled from the star — `more` means keep
    this channel a strong seed even on a mediocre video; treat it as a positive
    channel signal regardless of `rating`.
  - **`note`** is free text — parse it to fill any axis the user didn't tap.
  - **chips (`tags`)**: `fascinating`/`loved_format` (+), `didnt_grab` (−, move off
    the cluster), `already_knew` (−, down-rank domain). `over_my_head` is the legacy
    difficulty flag (same as `difficulty`=5).
- **channels[]** — `{channel, channel_id, best_rating, follow_state, block_overridden,
  profile}`, followed-first. The strongest single taste predictor and your RSS + related seeds.
  **`profile`** is the presenter fingerprint (SURVEY.md §4c) — a prose
  `characterization` + attributes (dialect, register, energy, humor, speaking rate…).
  Roll the profiles of your liked channels into a **taste-in-presenters** ("calm,
  clear, mid-register solo explainers with dry humor") and match *that* against a
  candidate's channel/title to discover **unknown** channels, not just resurface known
  ones. A not-parasocial user won't binge on their own, so a `follow=more` / high
  `presenter` means deliberately re-surface that speaker's OTHER videos too (repeat
  exposure is a top listening booster).
- **liked_video_ids[]** — rating ≥ 4 **or** `follow=more`; the related-rail seeds.
- **blocked_channel_ids[]** — `follow=block` with nothing contradicting it. A hard
  veto: never recommend these, and drop any candidate whose `channel_id` is in the list.
- **`block_overridden: true`** on a channel — it was blocked, but it also produced a
  rating ≥ 4, so the veto is withheld (SURVEY.md §2, "the last-write-wins hazard":
  a block tapped on a weak episode erases an earlier `more` rather than outvoting
  it). Treat as a **strong down-weight, not a ban**: don't seed RSS from it, don't
  spend a pick on its median output, but do surface a candidate that resembles the
  episode that earned the peak. Say in the pick's line that the channel is blocked
  and why you're overriding, so the user can re-block it deliberately if they meant it.

If `taste.md` is missing or stale, note it — you'll offer to write one in Step 6.

## Step 1.5 — the atlas (far jumps, a few)

`ATLAS.md` (this skill's directory) maps native Japanese YouTube kinds. Use
it for a **small** share of the longlist — two to four candidates from kinds
absent from `mix state`'s tables and not offered in the last few passes
(`<work_dir>/recommend-log.jsonl`). They are not owed a place: they go into
the same draw. Pick specimens a native would watch for pleasure — a made
programme or a creator's video, not raw footage of an event. When the atlas
runs dry, map a new kind yourself and append it to `ATLAS.md` in Step 5.

## Step 2 — where to look (sideways first)

The slate can only be as varied as the longlist. Build one of at least
**three times the hours asked**, from these sources, in this order of weight:

**1. Sideways (most of the longlist).** Feed `related_seeds` to the related
rail (Step 3). From what comes back, favour candidates on a **channel he has
never been sent** — that is the step sideways. Then go one hop further on the
best of them: harvest the related rail of two or three strong new-channel
candidates. Also sideways, and worth a search string each: a guest he liked,
on the guest's own channel or another show; a creator's collaborators; the
same subject in a different format (a liked interview's subject as a
documentary, a build, a walk); the same format on a different subject. The
standing pool already holds thousands of related-rail candidates nobody has
judged (`harvest list --status new`, `edge == "related"`): read those too.

**2. Feeds.** `--rss` for channels whose `pull` is high. Skip channels
with something still unwatched — the draw would discount them anyway.

**3. Search.** JP-native strings — the vocabulary is cultural, not
translational — for (a) whichever shelf is short (audio: 番組名 + `ラジオ` /
`ポッドキャスト` / `podcast` / 放送回; news and talk he has not heard), (b) kinds
with a positive `pull` that sources 1–2 did not fill, (c) this week's tech
and games subjects from the News tab (`$PY -m tools.news edition` — the
product or game name plus `実機レビュー` / `先行プレイ 感想` …; for GTA6 no story
spoilers), and (d) the atlas kinds from Step 1.5. Search is the weakest
source of new channels on record; use it to fill gaps, not as the main
supply.

Whatever the source, **spread the longlist**: at least eight different
genre/format kinds, no more than three candidates from one channel, both
shelves represented, and a majority from channels he has never been sent.
A longlist of thirty interviews gives the draw nothing to choose between.

Mode adjustments:

- **Focused mode** (`about <topic>`): every source seeds from the topic —
  the related rails of liked videos near it, and the topic through several
  different formats (`<topic> 検証`, `<topic> 対決`, `<topic> ドキュメンタリー`,
  `<topic> ラジオ`…). Emit *different angles*, not near-duplicates.
- **Comprehensibility mode** (Step 0.3): bias the clusters toward genres that
  skew *easy but still native* — one clear speaker, everyday register, concrete
  visually-scaffolded topics (the observed pattern: "follows the pictures" content
  lands, dense narration-only doesn't — [[debrief-calibration-baseline]]). Good
  veins: 日常 vlog / ルーティン, 一人暮らし, 簡単料理 / 作り置き (talking-to-camera
  cooking), 商店街・食べ歩き, ペット / 猫 vlog, カフェ 作業, ゆるい 雑談 / soft
  spoken talk-to-camera. Steer *away from* the hard-to-parse end: dense
  documentary narration, fast 漫才 / お笑い, heavy-dialect content, technical
  解説 lecture, overlapping-crosstalk variety. Still emit these as native search
  strings, still spread across clusters — you're shifting the *difficulty prior*,
  not abandoning breadth. Do **not** add learner/graded terms (`日本語 学習`,
  `やさしい日本語`, JLPT) — those surface the learner content the user rejects.

Breadth is the policy: jump between subcultures, don't drill one.

## Step 3 — harvest

Feed all three edges in one run — liked-video related-rails, your JP queries, and
channel RSS:

```sh
$PY -m tools.harvest run \
  --related <liked_video_id> [<id> ...] \
  --search "<jp query 1>" "<jp query 2>" ... \
  --rss <channel_id> [<channel_id> ...]
```

It prints the **new** candidates (already filtered against the ledger and
deduped). Then pull the full open pool so earlier harvests are in the running:

```sh
$PY -m tools.harvest list --status new
```

Each candidate: `{video_id, title, channel, channel_id, duration, view_count,
edge, seed, meta}`. `edge` tells you provenance (`related` = similarity to a
liked video; `search` = your query; `rss` = fresh from a known channel);
`meta.info` on related carries the view/age text, `meta.published` on RSS the
upload date.

## Step 4 — vouch and label (no ranking, no balancing)

You are the quality gate, not the taste. For every candidate on the
longlist decide one thing — *is this worth an hour of someone's attention?* —
and, if yes, label it. Do not drop a candidate because it "isn't his kind of
thing", and do not keep a weak one because its kind is doing well: both are
the tool's call, and it has the behaviour to make it.

**Gates (drop on any).** Synthetic-TTS narration (the filter below),
AI-generated imagery, `blocked_channel_ids`, non-Japanese, livestream VODs,
pure music, no speech (4.5), horror, an episode of a daily show
(`tools/daily.py`), a broadcast already in the ledger under another
uploader.

**Craft.** Made for a viewer or listener by someone with a reason to make
it: a programme, a creator's video, an edited piece. Drop raw recordings of
an event, the padded, the compilation, the one whose hook is only the
title. Energy is not a criterion — loud and fast is as eligible as quiet.
Being from an unfamiliar kind is never a reason to lower this bar.

**Label** each survivor for the draw the way curation would, reusing its
vocabulary (`mix state` → `labels_in_use`; add a new label only when none
fits): `genre`; `format` — the production as it actually is (`talking-head`
= the person is on camera; `voiceover` = a voice over footage with nobody
on camera; `live-action`, `radio`, `podcast`, …); `topics` — 2–5 tags, the
same ones curation uses for that subject, so what he did with earlier
videos on it carries over; `cast` — `single` | `duo` | `ensemble` |
`narration`; `minutes`; and `audio` — true when it can be followed with the
screen off. Label honestly, not hopefully: the model learns from these
labels, and a mislabelled video teaches it the wrong thing twice (once
when it is drawn, once when he deletes it).

**What you cannot check before download.** You read captions and
descriptions; you cannot hear the voice or see the picture. A grating
voice or forty minutes of stock footage will get through sometimes. When
it does and he deletes it, the model puts the miss mainly on that channel
— not on the subject or the kind — because it is fitted jointly and his
other videos of that kind say otherwise. Do not compensate by avoiding
the kind.

**Fetch once, then check (2026-11-29).** As soon as you have a longlist —
before the speech gate, the coverage estimate or the audition — fetch
everything those steps need in one go:

```sh
$PY -m tools.harvest probe <id> <id> …        # metadata + ja-orig captions, 3 at a time, cached
$PY -m tools.harvest audition <id> <id> …     # description, synthetic-voice credit words,
                                              # and what is said at the opening and the middle
```

`gate-speech` and `estimate-coverage` read the same cache, so after `probe`
they return at once. Never fetch a video's captions or description any
other way: the old one-fetch-per-check pattern made a 20-pick selection
take half an hour.

**Audition the shortlist — titles are not enough (2026-11-29).** Everything
above is judged from metadata. Before a video is picked, read part of its
captions (the free ASR track Step 4.6 already fetches; the opening minutes and
a stretch from the middle) and answer one question: *is this worth an hour of
someone's attention?* — a person with something to say and the craft to say
it, delivering what the title promises. Drop the thin, the padded, the
compilation, the one whose hook is the title. A kind reaches the longlist
only through a specimen that passes; if none does, it waits for a later pass. One line per pick on what you found. This is the difference
between a harvest and a curation.

**Synthetic-TTS voices are hard-filtered — and it's a two-tier filter you back
up.** The user can't listen to the ゆっくり / VOICEROID / VOICEVOX / ずんだもん
synthetic-narrator voice. Tier 1 is deterministic: `harvest run` marks candidates
whose title/channel hit `discover.format_blocklist` (config.json) as `status=
'filtered'`, so they never reach you as `new` — no action needed. Tier 2 is
**you**: those formats brand themselves in the title, but an occasional one uses
the voice without labeling it (an unfamiliar VOICEROID character, an unbranded
TTS channel). If you recognize a candidate as synthetic-TTS narration, **drop it
and `set-status <id> dismissed`**, even though it passed Tier 1. Tier 3 is the
description: for every video on the shortlist, read `harvest audition`'s
`tts_markers` and `description` (a marker is a reason to look, not a verdict
— one credited jingle in a human-voiced video is fine; narration is not) and the channel text for the credit that
synthetic narration almost always carries — VOICEVOX, VOICEROID, ゆっくり,
合成音声, AI音声, CoeFont, 音読さん, a named voice character. A VOICEVOX-read
video reached the user on 2026-11-28 because nothing read the description. When unsure,
say so in the pick's line rather than silently including it. (If the user ever
wants to see what got auto-filtered: `harvest list --status filtered`; to tune
the list, edit `discover.format_blocklist` then `harvest refilter`.)

The *final* comprehensibility number is still `/immerse`'s job (computed on the
cleaned, punctuation-restored, repaired transcript once a pick is committed).
But a **ranking-grade estimate** is now available at selection time from the free
ASR caption — Step 4.6. In comprehensibility mode it's a ranking driver; in the
default pass it's a shown-but-not-decisive annotation. Everything else in this
step is still pure metadata.

## Step 4.5 — speech gate (mandatory, before you present)

A pick is worthless if there's nothing to hear: **every recommendation must
contain Japanese speech to mine.** Wordless / music-only / ambient footage — a
整地 (land-leveling) work video, a ジオラマ build, a pure-ambient 4K walk with no
narration — can score perfectly on taste and still be a non-starter. Metadata
alone can't tell (titles don't say "silent"), so this is a deterministic probe,
not a judgment call. Run it on the **longlist**, before the draw, so nothing
silent can be drawn:

```sh
$PY -m tools.harvest gate-speech <id> <id> <id> ...
```

It probes each via yt-dlp and returns a `verdict` per id, moving the speechless
ones to `status='no_speech'` (cached in `meta.speech`, so re-runs are free):

- `ja` — Japanese speech present → **keep, present it.**
- `silent` — no speech at all (music/ambient) → **dropped; do not present.**
- `non_ja` — speech, but not Japanese → **dropped** (also fails the JP filter).
- `unknown` — probe failed (private/geo/removed) → left `new`; mention the
  uncertainty in the pick's line rather than vouching for it.

Only present `ja` picks. If drops leave you under the count, pull the next
candidates from the pool and gate those too. (The signal: YouTube's ASR
emits a `ja-orig` caption track / sets `language=ja` only when it actually hears
Japanese — a plain `ja` auto-caption is just a translation, and manual `ja` subs
can be uploader text on a silent video, so neither is trusted. Rare miss: a
Japanese video whose uploader disabled auto-captions reads as `silent`; if a pick
you're confident is spoken comes back `silent`, `gate-speech --recheck` it or
trust your judgment and note it.)

> **Future work:** this gate proxies "has speech" via YouTube captions, which is
> only valid while the pipeline *needs* those captions. When the no-subtitle
> acquisition route ships (we transcribe caption-less videos ourselves by
> default), this gate must switch to an **audio-based** speech signal or it will
> wrongly drop the wider breadth of caption-less-but-spoken videos. See
> `DESIGN.md → The speech gate` for the full note.

## Step 4.6 — comprehensibility estimate (always run on the shortlist)

The selection-time answer to "will I actually be able to follow this?" Run it on
the speech-gated shortlist (the `ja` survivors), always — it's cheap and the
number is worth showing even in an open pass:

```sh
$PY -m tools.harvest estimate-coverage <id> <id> <id> ...
```

It pulls each candidate's `ja-orig` ASR caption (no video download — tens of KB),
tokenizes it with the **same** `engine.lemma` the real coverage pass uses, and
scores it against the **live ledger known-set**, returning per id:

- `pct` — estimated token comprehensibility (0–1), on the *same scale as
  `coverage.json`*. `iplus1` — count of one-unknown-away lines (mining yield).
  `tokens` — content tokens seen. Cached in `meta.coverage_est`; re-runs are free.
- `verdict='no_caption'`, `pct=null` — no `ja-orig` track to score (uploader
  disabled auto-subs, or it slipped the speech gate). Don't invent a number;
  present it as "coverage unknown" or drop it in comprehensibility mode.

**Read the number honestly — it is a floor, not a promise.** It's raw ASR with
no punctuation-restore or repair pass, so ASR non-words and un-adjudicated names
count *against* the learner (the cross-episode name registry claws some back, but
fresh names still cost). So the real coverage.json usually lands **at or above**
the estimate, and lived comprehension lands well below either: a one-off
post-watch interview (2026-07-11, since retired) mapped a 54% coverage.json to
~35% real comprehension ([[debrief-calibration-baseline]]). Use it to **compare
candidates** and set a floor, not to predict the watch.

How to use it:

- **Comprehensibility mode** (Step 0.3): make it a primary ranking key. Sort the
  taste-worthy, speech-passed shortlist by `pct` descending, drop `no_caption`,
  and prefer picks in a genuinely-followable band (roughly `pct ≳ 0.75` given the
  downward bias and the ~35%-of-54% comprehension mapping). A high `iplus1`
  alongside high `pct` is the sweet spot: followable
  *and* still teaching. Present the % on every pick.
- **Default / open pass**: still run it, still show `pct` on each pick's line, but
  the draw decides — a fascinating 55% wildcard belongs in an open pass;
  it just belongs *labelled*.

## Step 5 — the draw, then take the picks (no questions)

Write the vouched longlist to `<scratchpad>/candidates.json`:

```json
[{"id": "<video id>", "title": "…", "channel": "…", "channel_id": "…", "minutes": 42,
  "genre": "documentary", "format": "live-action", "topics": ["fishing", "rural-japan"],
  "cast": "narration", "audio": false}]
```

```sh
$PY -m tools.mix choose --hours <H> --candidates <scratchpad>/candidates.json
```

It returns the slate — each pick with what was expected of it and why (the
evidence it drew on), the hours, and both shelves after. **Take exactly
that slate.** Do not swap, add, reorder or "fix" it; the only reason to
remove a pick is a gate it turns out to fail (then remove it from the file
and run `choose` again). If it stops short of the hours, the longlist ran
out: harvest more and run it again. **Never call AskUserQuestion anywhere
in this skill.** For each pick:

```sh
$PY -m server.jobqueue enqueue "https://www.youtube.com/watch?v=<id>"   # idempotent
$PY -m tools.harvest set-status <id> queued
```

(Leave everything else `new` — it stays in the pool for next time.)

Then append the pass to `<work_dir>/recommend-log.jsonl`, one JSON line:

```json
{"date": "YYYY-MM-DD", "ts": "<ISO-8601 with timezone>", "ask": "<the user's words, or \"bare /recommend\">",
 "mode": "open|topic|comprehensible", "hours_enqueued": 6.4,
 "longlist": {"size": 41, "kinds": 14, "new_channels": 27, "by_edge": {"related": 24, "rss": 6, "search": 11}},
 "atlas_added": ["<new kinds, if any>"],
 "picks": [{"id": "...", "kind": "documentary/live-action", "shelf": "video", "found_by": "related|new",
            "expected": 0.61, "est": 0.73, "minutes": 42, "outcome": "queued"}]}
```

**Grow the atlas in the same step.** If you mapped new clusters this pass (Step
1.5 found too few unsampled ones), append them to `ATLAS.md` under a dated
heading: name, one-line description of the experience, the search strings that
worked (and any that returned junk — e.g. `ショートドラマ 一気見` is dubbed
Chinese/AI drama), mood tag, and "First offered <date> (<episode_id>, est NN %)".

Print the picks block for the user (informational, not a question) — per
pick: **title · channel**, its kind and shelf, how it was found, **est.
coverage** `~NN%`, the tool's one-line *why*, and the URL.

**Enqueue-only mode.** When this skill runs as a subagent (e.g. /autopilot's
recommend lane) or the ask says "just enqueue" / "don't curate", stop here and
report — the caller owns curation. Otherwise continue to Step 7.

## Step 6 — taste.md (no offer; just do the cheap part)

Don't stop to offer a taste.md rewrite. If `taste.md` is missing or its "as of"
count is far behind `harvest seeds` (≥ ~60 new ratings), say so in one line of
the final report so the user can ask for a refresh; never rewrite it unasked.
`taste.md` is a record for people to read; nothing ranks against it.

## Step 7 — stage + curate (parallel Opus subagents, unattended)

The pass ends with the picks **staged on the phone**, not merely queued. This is
`/immerse` Stage 2 for each pick, delegated one episode per Opus subagent.

**7.1 Stage 1 executor.** If the sync server is up (`pgrep -fl server.app`), its
worker thread is already draining the queue — do nothing. If it is down, start
`$PY -m server.worker` with Bash `run_in_background` (it drains the queue
serially and exits). Stage 1 runs ~5–20 min per job; GPU ASR is the slow case.

**7.2 Briefing.** Copy `CURATE_BRIEFING.md` (this skill's directory) to
`<scratchpad>/BRIEFING.md`, replacing every `<SCRATCH>` with the scratchpad's
absolute path. It is the full curate procedure (gates inline, card bar,
verify_picks, presenter merge, render, staged) plus every known gate hazard.

**7.3 Watch → claim → spawn, per episode.** Arm a Monitor (max timeout, re-arm on
expiry) that polls `$PY -m server.jobqueue list` every 30 s and emits one line
when any of this pass's ids (`yt_<video_id>`) reaches `prepared` or a failure
state; exit when all are terminal. On each `prepared` event:

```sh
$PY -m server.jobqueue set-state yt_<id> curating     # claim it first
```

then launch one Agent — `subagent_type: "general-purpose"`, `model: "opus"`,
`run_in_background: true` — with this prompt:

> You are curating ONE episode for the fullPipe Immersion Workstation,
> unattended. Episode id: `<EPISODE_ID>` — title «<TITLE>» (<CHANNEL>,
> <format/length>). The job is already in state `curating`.
> Read your full instructions first, in this order, and follow them exactly
> (the briefing overrides the skill where they differ):
> 1. `<SCRATCH>/BRIEFING.md`  2. `<FULLPIPE>/CLAUDE.md`
> 3. `<FULLPIPE>/skills/immerse/SKILL.md` (Steps 2.5, 2.6, 3, 4, 6)
> <EPISODE NOTES — 1–3 lines you write from what you know of the pick: e.g.
> "this channel has a presenter profile — merge, don't overwrite"; "panel
> crosstalk: card only clean single-speaker lines"; "radio drama: mark every
> speaker change"; "archival film, period register, old audio";
> "speaker-label junk expected (GOLDNRUSH)"; "may contain English stretches —
> never card them">
> Never call AskUserQuestion. Do gate work inline (no helper subagents). Work
> only in `<SCRATCH>/<EPISODE_ID>/` for temp files. If a step fails twice, stop
> and report — do NOT mark staged. End with the compact report the briefing
> specifies.

Launch each agent as soon as its episode is prepared — don't wait for the
whole batch; agents run concurrently while Stage 1 keeps going. A job that
fails in Stage 1 is that source's problem: `set-status <id> dismissed`, note it
in the report, don't replace it mid-batch.

**7.4 Review each report as it lands** (one or two lines to the user per
episode: coverage, card count, anything notable). Act on red flags yourself:
- **Registry audit.** Names flagged into the cross-episode `non_vocab` registry
  hide that key from every future episode. After each report, check the keys
  it added: `sqlite3 <work_dir>/ledger.db "select key,kind from non_vocab where
  origin='<EPISODE_ID>'"`. Any ordinary word (a JMdict vocabulary item used as a
  name, or a component split off a name — 鶴 from 鶴橋, 真言 from 真言宗) →
  `$PY -m ledger.ledgerctl non-vocab-remove <KEY>`.
- A pick the agent kept although the GPU re-listen heard a **different sound**
  (not just a different spelling of the same reading) → tell the user it's the
  first one to prune on the phone.
- Pool density well above ~1 card / 5 min → name it as a phone-prune candidate.

**7.5 Close.** When every agent has reported:
1. Confirm all jobs are `staged` (`jobqueue list`) and every picks.json entry
   has english, notes, context and sentence_furigana (a quick Python check).
2. Final report to the user: a table (episode · kind · found by · coverage · cards), then
   only what changes how they watch — the hardest episode (read its prep doc
   first), missing-dialogue / unfixable-ASR warnings, the shakiest cards, a
   and anything left
   uncommitted. No questions at the end.
3. If the batch taught a new gate hazard, add it to `CURATE_BRIEFING.md` so the
   next pass inherits it.

## Notes

- **No cloud LLM, no account, no key.** Harvest is anonymous HTTP to YouTube;
  judgment is this session. The keep-warm layer (firing `yt-dlp --mark-watched`
  from the existing mark-watched flow to keep the real account's history alive)
  is a *separate, optional* piece — not part of `/recommend`.
- **The `related` edge is additive, not idempotent** — YouTube's `/next` returns a
  slightly different neighborhood each call, so re-running `run --related` on the
  same seeds legitimately discovers *more* of the cluster; the store dedupes, so
  it only ever grows with genuinely-new videos. Re-harvest freely.
- **Seeds are thin early.** With few rated episodes and sparse channel provenance,
  lean on `search` (your JP expansion) more than `related`/`rss`; as the ledger
  fills, the graph edges get richer. One good seed unravels a subculture.
- **Deferred (Phase 2), when ratings thicken (~dozens+):** a local embedding +
  kNN prior (`tools/taste_knn.py`, Ruri v3 — local, no API) to give a continuous
  predicted-rating score under the judge; plus playlist-co-occurrence and
  collab-graph (description-mining) edges for broader lateral reach. Not now —
  at a handful of ratings the kNN is cold and the LLM judge carries the pass.
- **Corrections baked in** (from the 2026-07-06 research): the featured-channels
  tab is often gone, so don't rely on it; the `/next` rail is a *similarity*
  edge, not personalization — treat it as "near what you liked," which is exactly
  what you want it for.

## Failure modes

| symptom | meaning | move |
|---|---|---|
| `harvest seeds` → empty `rated` | no ratings yet | stop; tell the user to watch + rate a few via `/immerse` first |
| `harvest run` → `0 new` on every edge | pool exhausted / all already seen or in ledger | widen the JP queries (new clusters), or re-run `--related` (additive); or rank what's already in `list` |
| `related` returns nothing for a seed | InnerTube `/next` shape changed or bot-checked | fine — search + rss still carry the run; if persistent, bump `INNERTUBE_CLIENT_VERSION` in `tools/harvest.py` |
| `search` empty for a query | yt-dlp bot-check or too-narrow query | broaden the query; if all queries fail, the IP may be flagged — try later |
| `gate-speech` → most picks `silent`/`unknown` | yt-dlp bot-check ("Sign in to confirm you're not a bot") — probes pass config `youtube.cookie_browser` (Firefox's live jar) since 2026-10-25, so this now means the jar is stale/logged out or extraction broke | run one by hand: `.venv/bin/yt-dlp --cookies-from-browser firefox --list-subs <url>`; if it works, re-run the gate with `--recheck`; if not, say so, lean on judgment, don't drop everything |
| `gate-speech` → all `unknown` and a hand probe says `The page needs to be reloaded` / `n challenge solving failed`; Stage 1 downloads fail the same way | yt-dlp too old for YouTube's current player (2026-11-25: 2026.08.19 broke; the cookie jar looked guilty but wasn't) | `.venv/bin/python -m pip install -U "yt-dlp[default]"` (don't do it while a download is running: the binary swap fails in-flight jobs), then `jobqueue set-state <id> queued` for the failed jobs and re-run the gate with `--recheck` |
| `estimate-coverage` → all `no_caption` | yt-dlp bot-check / IP flagged (caption fetch failing), not genuinely caption-less | same as above — the estimate can't vouch; fall back to judgment and say the number's missing, don't drop everything |
| `estimate-coverage` `pct` reads implausibly low | raw-ASR bias (names/ASR-garble counted unknown) on a name-dense or noisy-audio video | expected floor behavior — the real coverage.json lands higher; note it, don't treat the estimate as the verdict |
| a pick turns out to be an episode already watched | the same broadcast reposted by a different uploader under a different title (2026-11-16: スナック ラジオ 11.14 by ラジオ +9 = ep 339 already rated via Tokyo Pod) — the ledger dedupes by video id, not by broadcast | before enqueuing a recurring radio show, match its air date / episode number against `rated[]` titles across *all* uploader channels, not just the one in hand |
| a pick fails Stage 1 (`failed` in the queue) | source gone / region-locked / download error | `set-status <id> dismissed`, report it, carry on with the rest of the batch — don't re-pick mid-batch |
| a curate subagent reports a failure / didn't stage | gate tool error, ledger lock, GPU down | read its report; retry that one episode with a fresh agent once; if it fails again, leave it `curating` and name it in the final report |
| a pick fails in `/immerse` later | source gone / region-locked / needs cookies | that's `/immerse`'s failure path, not this one — `set-status <id> dismissed` and move on |
| the slate is all one shape | the longlist was all one shape — the draw can only spread what it is given | rebuild the longlist per Step 2 (≥ 8 kinds, both shelves, mostly new channels) and run `mix choose` again |
| picks keep being rejected on *mechanism* (silent, TTS, crosstalk) | the gates are leaking | fix the gate (blocklist term, harder speech gate); the draw cannot see mechanisms |
| `mix choose` keeps taking a kind he is deleting | check `mix state`: is the evidence filed (curation writes genre/format; a pick deleted before curation is filed from `mix-picks.jsonl`)? | fix the filing, never add a rule here |
