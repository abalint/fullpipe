---
name: recommend
description: Curiosity engine for the fullPipe Immersion Workstation — "what should I watch next?" Harvests candidate Japanese videos from YouTube's unauthenticated graph (related-video rails around what you loved, JP-native search, fresh uploads from your channels), then YOU (this session — no cloud LLM) judge, rank, and diversify them in two lanes — an exploit lane ranked against the taste on record, and a taste-blind explore lane drawn from ATLAS.md's unsampled clusters under a hard quota — then runs the whole pipeline unattended — enqueue, Stage 1, and parallel Opus subagents curating each pick to `staged` — with no questions asked. Bare `/recommend` does an open curiosity pass (breadth across genres, novelty-weighted); `/recommend about <topic>` narrows the region but keeps the variety. Reads the ledger's rated history + channels as seeds; writes nothing to the ledger (the crawl pool is a separate discovery store). Use for "/recommend", "/recommend about X", "recommend me videos", "what should I watch", "find me something new to immerse in", "discover Japanese channels".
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
  seeds ─► run(related+search+rss) ──────► [YOU: expand · judge · rank · diversify] ─► picks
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

**Two lanes, one hard quota.** A pass that ranks everything against taste
converges: related-rails, channel RSS, and taste-expanded queries can only fetch
the *neighborhood of what's already been watched*, and the ratings only describe
what past passes fed them — a feedback loop (the 2026-07-26 "new and fun" pass
returned the same docs/walking because of exactly this). So every pass runs an
**exploit lane** (taste-anchored, the machinery below) and an **explore lane**
supplied by `ATLAS.md` (same directory) — a taste-blind map of native Japanese
YouTube clusters the rated history has never touched. The explore quota is
structural (Step 0.4), enforced by provenance and the re-skin test (Step 4) —
never by a "novelty bonus" inside taste scoring, which is the version that
already failed.

## Conventions

- `FULLPIPE` = project root (resolve this skill's symlink, go two dirs up). On
  this machine: `~/Documents/code/anki/fullPipe`.
- `PY = $FULLPIPE/.venv/bin/python` (3.12). Run every command **from `$FULLPIPE`**.
- Tool: `$PY -m tools.harvest {seeds | run | list | gate-speech | estimate-coverage | set-status}`.
- Discovery store: `<work_dir>/discover.db` — separate from `ledger.db` by
  design, so crawl junk never pollutes the event-sourced ledger. Harvesting
  writes only here.
- `taste.md` (optional): a hand-written or agent-written taste digest at
  `$FULLPIPE/taste.md`. The legible profile you rank against; the user edits it.

## Step 0 — preflight

1. **Config + ledger.** If `config.json` is missing, stop (see `/immerse` Step 0).
   If the ledger has **no rated episodes** (`harvest seeds` → empty `rated`), the
   recommender has no taste to learn from yet — tell the user to watch and rate a
   few things through `/immerse` first, then come back. A cold recommender guesses.
2. **Topic?** `/recommend about <topic>` → focused mode (Step 2 seeds from the
   topic). Bare `/recommend` → open mode. Note the count if they asked for one
   ("recommend 5"); default to **6–8 picks**.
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
4. **Mood + novelty demand → the lane quota.** Parse two things from the ask's
   wording before touching any data:
   - **Mood.** An *entertainment* ask ("fun", "enjoyable", "something to laugh
     at", "light", "not another documentary") vs a *learn/edify* ask vs unstated.
     CRITICAL: "fun" does **not** mean "my highest-rated veins" — the rated
     record is edification-heavy because that's what past passes fed it, not
     because the user prefers edification (taste.md, "What this file cannot
     see"). An entertainment ask pulls the explore lane from the atlas's
     fun/hybrid-tagged clusters, and biases even the exploit lane toward the
     playful end of the record (quirky experiments) over docs.
   - **Novelty demand.** "new", "fresh", "different", "surprise me", "outside my
     usual", "don't box me in" → explore-heavy.
   **Standing lanes come first.** Whatever `taste.md`'s first section asks for
   on a standing basis is served on every bare pass before the quota is
   filled — today: about a quarter of the hours on **ideas content**
   (maths, science, philosophy, religion, by real people), and at least one
   or two **high-craft creator-driven** picks judged from the standing
   candidate pool (`harvest list --status new` holds thousands never looked
   at). An ideas pick from a cluster he has never sampled also counts toward
   the explore quota; a creator pick does not. Since 2026-11-30 also the
   **news lane** (Step 2, "News pool"): one or two picks per bare pass —
   more on a pass of ten or more — of tech reviews, gaming news and GTA6
   video, drawn from what the News tab is covering. They are exploit-lane
   picks (a stated interest) and never count toward the explore quota.

   **The quota is hard and structural:** bare open pass → at least **half** the
   picks from the explore lane; explicit novelty ask → at least **two-thirds**;
   `about <topic>` mode → at least a quarter (unsampled angles *on the topic*
   count). A pick counts toward the quota only if it traces to an unsampled
   atlas cluster **and** survives the re-skin test (Step 4). If explore
   candidates run short, harvest more (Step 3 is cheap) — never backfill the
   quota from the exploit lane.

## Step 1 — read the taste (seeds)

```sh
$PY -m tools.harvest seeds   # rated[], channels[], liked_video_ids[], blocked_channel_ids[], watched_count
```

Read it, plus `taste.md` if it exists — **starting with its first section,
"What the user has said he wants"**. Those standing statements are part of
every pass, including a bare one: nobody should have to repeat them in the ask.
Then look at what he actually did with what was sent:

```sh
$PY -m tools.engage recent      # the last 30 days: the mix by genre / format / channel,
                                # and what was replayed, dropped early, skipped, or
                                # deleted without being played
```

Use it as a judge would, not as a rule table: a batch deleted unwatched is the
clearest "not this" there is — do not hand back its shape; a kind that has
filled the recent mix can rest without being banned; something replayed is
worth more than something merely finished (he finishes most things). Say in
the pass summary what you saw and what you changed because of it.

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

## Step 1.5 — map the unexplored (atlas + pass log)

Read `ATLAS.md` (this skill's directory) — the taste-blind cluster map — and the
pass log at `<work_dir>/recommend-log.jsonl` (one JSON line per past pass; may
not exist yet). Mark each atlas cluster:

- **sampled** — the rated history has episodes in it → exploit territory; taste
  applies.
- **offered** — presented in a recent pass but never taken/rated → rotate away
  unless the ask points straight at it.
- **unsampled** — never rated, not recently offered → **explore-lane supply.**

Pick **3–5 unsampled clusters** for this pass: match the ask's mood (fun ask →
fun/hybrid tags), rotate against the log, and prefer clusters *far* from the
rated veins. Atlas entries flagged `near-box` resemble an existing vein in
experience shape — they're fine picks but do **not** satisfy a novelty ask or
the quota. The sampled/unsampled call comes from the ledger + log at runtime,
never from memory of past passes.

**When the atlas runs dry, map new clusters yourself.** If fewer than 3
unsampled, un-offered clusters fit the pass, invent new ones on the spot —
native Japanese YouTube formats the atlas doesn't list yet (e.g. 2026-10-25:
ビジネスピッチ審査, 通販番組, テレビドラマ 第1話, 昭和の記録映像), chosen far from
the rated veins and passing the re-skin test in experience shape. Write their
search strings into the explore pool and add them to `ATLAS.md` in Step 5. Don't
stop to ask, and don't backfill the quota from the exploit lane.

## Step 2 — expand taste into JP-native queries (your highest-leverage job)

`ytSearch/DESIGN.md` calls this "the single highest-leverage thing AI does here."
The user can't type these — the genre/format vocabulary is *cultural*, not
translational. Build **two query pools**, one per lane, plus the small
news pool described after them:

**Exploit pool (~8–10 strings)** — from the taste model, as ever:

- The 解説 (explainer) ecosystem when it fits the taste: `ゆっくり解説`, `雑学`,
  `都市伝説`, `歴史解説`, `科学解説`, `ずんだもん解説`, `なるほど系`.
- The user's demonstrated veins from the rated titles (e.g. `散歩 vlog`,
  `秘境 旅`, `廃墟 探訪`, `限界ニュータウン` — read what they actually rated high).

**Explore pool (~8–10 strings) — taste-blind by construction.** Take the chosen
unsampled clusters' search strings from `ATLAS.md` verbatim, plus light variants.
Do **not** select, reword, or filter these through the taste model — the whole
point is to fetch what the taste-anchored edges structurally cannot. Note which
queries belong to which pool: the candidate's `seed` field is how lane
provenance survives into Step 4. (The `related`/`rss` edges serve only the
exploit lane; search is the explore lane's *only* edge, so give it real strings.)

**News pool (~4–6 strings) — the News tab's interests, as video**
(2026-11-30, a trial: `taste.md`, first entry). The user reads tech and
games on the News tab; this pool finds the same subjects with a person
talking about them. Build it from two places:

```sh
$PY -m tools.news edition            # latest edition; also the two files before it in
ls ~/immersion/news/editions/ | tail -3   # ~/immersion/news/editions/<day>.json
```

- **This week's subjects.** Read the `tech` and `games` items of the last
  three editions (headline, `story`) and turn the two or three biggest
  subjects into video searches a Japanese viewer would type: the product
  or game name plus the format — `Galaxy S27 Ultra 実機レビュー`,
  `iPhone 18 Pro 比較`, `<新作タイトル> 先行プレイ 感想`, `Nintendo Direct
  まとめ 感想`. A device or game the page covered this week is the best
  query there is: the vocabulary is already half-read. No tech or games
  items yet (the desks started 2026-11-30) → skip to the standing strings.
- **Standing strings**, rotated so no pass repeats the last one's:
  `スマホ レビュー 実機` · `ガジェット レビュー 正直` · `Apple 新製品 レビュー` ·
  `Galaxy レビュー 長期使用` · `ゲームニュース 今週` · `新作ゲーム 発売予定 注目` ·
  `GTA6 実況` · `GTA6 検証` · `GTA6 小ネタ` · `GTA6 感想 レビュー`.

Judging (Step 4) is the exploit lane's, with what this kind needs: a real
voice (the synthetic-voice filter bites hard here — much Japanese gaming
news and "まとめ" video is VOICEVOX; read `tts_markers` on every one); a
person who has the thing in their hands or has played it, not a spec-sheet
or press-release read-through; uploaded recently — a review of last year's
phone is fine, last year's "this week's news" is not (`probe` gives the
upload date); for GTA6, **no story spoilers** (drop `ストーリー` / `エンディング`
/ `ネタバレ` / mission-walkthrough titles — play, experiments, discoveries
and talk are fine) and solo commentary over group crosstalk. Mark the
`seed` of every candidate from this pool so the pass summary can say how
the lane did, and write `"news_lane": [<video ids>]` in the pass's line of
`recommend-log.jsonl`. When `engage recent` shows these being dropped or
deleted unplayed over a few passes, shrink the lane to one and say so;
when they are finished or replayed, let it grow like any other vein.

Mode adjustments:

- **Focused mode** (`about <topic>`): both pools seed from the topic — exploit =
  the topic through rated-vein formats, explore = the topic through unsampled
  atlas formats (`<topic> 検証`, `<topic> 対決`, `<topic> 街頭インタビュー`…).
  Emit *different angles*, not near-duplicates.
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

## Step 4 — judge · rank · diversify (the intelligence; no API)

This is the LLM-judge, running as **you**. Judge the two lanes **separately** —
they have different objective functions, and letting taste leak into the explore
lane is precisely how every pass converges.

**Global gates (both lanes).** Mechanism-level only — the things the user has
stated as mechanisms, which hold regardless of lane: synthetic-TTS narration
(two-tier filter below), AI-generated imagery, `blocked_channel_ids`, obvious
junk (non-Japanese unless clearly wanted, livestream VODs, pure music,
misparses), the speech gate (4.5). These are the **only** vetoes allowed to
touch an explore candidate.

**Exploit lane** — score against the taste model (`ytSearch/DESIGN.md`):

- **relevance** — title/channel/topic fit to what they rate high (use the *valid*
  axes only — a censored `topic_pull` is not evidence about topic),
- **presenter-fit** — does the candidate's channel/title match the rolled-up
  taste-in-presenters (dialect, register, energy, delivery from the fingerprints)?
  This is how an unknown channel earns a slot,
- **follow pull** — `follow=more` channels get their own uploads + related surfaced
  (manufactured repeat-exposure); a `block_overridden` channel is heavily
  down-weighted but still eligible (Step 1),
- **− expertise-redundancy** — down-rank domains tagged `already_knew` or rated low,
- **− repetition** — don't stack one channel/format/topic; spread them,
- **glance-fit** — does it read like something made with care by someone with
  a reason to make it (vs rage-clickbait, brand-drama, overlong 総集編 unless
  matched). Energy level is not a criterion: a loud, fast, high-production
  creator is as eligible as a quiet one (2026-11-29 — the old wording, "calm,
  curious, learnable", kept that whole kind out).

**Explore lane — taste-fit is forbidden as a criterion.** "Doesn't look like
what they rate high" is a *disqualifying reason to drop an explore candidate*,
never a valid one — absence of taste evidence is the point. Rank instead by:

- **native-audience enjoyment** — view count (especially relative to the
  channel's size), a format natives demonstrably watch for pleasure, a title
  with a real hook rather than keyword soup,
- **cluster spread** — round-robin so ≥3 distinct atlas clusters appear among
  the explore picks; never two explore picks from one cluster,
- **learnability floor** — prefer clear single/dual speakers over
  crosstalk-by-design formats (mechanism, not taste: stated dislike),
- **the ask's mood** — a fun ask ranks the funnier candidate up.

**The re-skin test (quota enforcement).** Before counting a pick toward the
explore quota, strip the label and ask: *is the core experience one of the rated
veins?* A 団地 walk is walking; a 漁師 密着 is a singular-person doc; a 廃校
exploration is ruins; a countryside-移住 vlog is day-in-the-life. If yes, it's
an exploit pick wearing a costume — fine to include on merit, but it does not
count toward the quota. The test is about the experience shape, not the topic
noun.

**Prefilter law.** When the pool is too big to eyeball and you script a triage:
taste-scoring may only ever touch **exploit-lane** candidates. Explore
candidates are triaged by junk-dropping + per-cluster round-robin (+ view count
as a rough fun proxy) — nothing else. The 2026-07-26 pass converged exactly
because a taste-vein-scored prefilter culled 3,243 candidates before judgment;
the novel ones never reached the judge.

Land on the requested count (default 6–8), quota satisfied.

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
compilation, the one whose hook is the title. An explore cluster earns a slot
only through a specimen that passes; if none does, the cluster waits for a
later pass. One line per pick on what you found. This is the difference
between a harvest and a curation, and it applies to both lanes.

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
not a judgment call. Run it on your **ranked shortlist** (a few more than the
target, so drops don't leave you short) before writing the block:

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
candidates from the ranked pool and gate those too. (The signal: YouTube's ASR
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
  keep novelty the ranker — a fascinating 55% wildcard belongs in an open pass;
  it just belongs *labelled*.

## Step 5 — take the picks (no questions)

Every pick is taken — the user typed `/recommend` to get watchable episodes, not
a menu. **Never call AskUserQuestion anywhere in this skill.** For each pick:

```sh
$PY -m server.jobqueue enqueue "https://www.youtube.com/watch?v=<id>"   # idempotent
$PY -m tools.harvest set-status <id> queued
```

(Leave everything else `new` — it stays in the pool for next time. `dismissed`
/ `presented` exist for passes where the user rejects or defers a pick later.)

Then **append the pass to the log** so Step 1.5 can rotate next time — one JSON
line to `<work_dir>/recommend-log.jsonl`:

```json
{"date": "YYYY-MM-DD", "ask": "<the user's words, or \"bare /recommend\">", "mode": "open|topic|comprehensible",
 "explore_quota": "N of M", "explore_clusters": ["魚捌き", "クイズ対決", ...],
 "exploit_veins": ["singular-person doc", ...], "atlas_added": ["<new clusters, if any>"],
 "picks": [{"id": "...", "lane": "explore|exploit", "cluster": "...", "est": 0.73, "outcome": "queued"}]}
```

**Grow the atlas in the same step.** If you mapped new clusters this pass (Step
1.5 found too few unsampled ones), append them to `ATLAS.md` under a dated
heading: name, one-line description of the experience, the search strings that
worked (and any that returned junk — e.g. `ショートドラマ 一気見` is dubbed
Chinese/AI drama), mood tag, and "First offered <date> (<episode_id>, est NN %)".

Print the picks block for the user (it's informational now, not a question) —
per pick: **title · channel**, the **lane** (explore names its atlas cluster;
exploit names its evidence), **est. coverage** `~NN%`, a one-line *why*, and the
URL. Frame explore picks as **experiments** whose ratings grow the map.

**Enqueue-only mode.** When this skill runs as a subagent (e.g. /autopilot's
recommend lane) or the ask says "just enqueue" / "don't curate", stop here and
report — the caller owns curation. Otherwise continue to Step 7.

## Step 6 — taste.md (no offer; just do the cheap part)

Don't stop to offer a taste.md rewrite. If `taste.md` is missing or its "as of"
count is far behind `harvest seeds` (≥ ~60 new ratings), say so in one line of
the final report so the user can ask for a refresh; never rewrite it unasked.
Any rewrite (when asked) must keep the **"What this file cannot see"** section:
taste.md describes the interior of the loop that produced it, its jurisdiction
is the exploit lane only, and it must never be cited against an explore pick.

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
2. Final report to the user: a table (episode · lane · coverage · cards), then
   only what changes how they watch — the hardest episode (read its prep doc
   first), missing-dialogue / unfixable-ASR warnings, the shakiest cards, a
   reminder that explore ratings are the high-value signal, and anything left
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
| an exploit pick turns out to be an episode already watched | the same broadcast reposted by a different uploader under a different title (2026-11-16: スナック ラジオ 11.14 by ラジオ +9 = ep 339 already rated via Tokyo Pod) — the ledger dedupes by video id, not by broadcast | before enqueuing a recurring radio show, match its air date / episode number against `rated[]` titles across *all* uploader channels, not just the one in hand |
| a pick fails Stage 1 (`failed` in the queue) | source gone / region-locked / download error | `set-status <id> dismissed`, report it, carry on with the rest of the batch — don't re-pick mid-batch |
| a curate subagent reports a failure / didn't stage | gate tool error, ledger lock, GPU down | read its report; retry that one episode with a fresh agent once; if it fails again, leave it `curating` and name it in the final report |
| a pick fails in `/immerse` later | source gone / region-locked / needs cookies | that's `/immerse`'s failure path, not this one — `set-status <id> dismissed` and move on |
| the picks look like the last pass despite a novelty ask | taste leaked into the explore lane — taste-scored prefilter, taste-worded explore queries, or re-skins counted toward the quota | re-run Steps 1.5–4 explore-only: unsampled atlas clusters, verbatim atlas queries, taste-blind triage, re-skin test; check `recommend-log.jsonl` for cluster repeats |
| explore picks keep rating ★1–2 on *mechanism* notes (silent, TTS, crosstalk) | the global gates are leaking, not taste failing | fix the gate (blocklist term, harder speech-gate), don't shrink the quota |
