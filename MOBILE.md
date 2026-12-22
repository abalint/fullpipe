# Immersion Workstation — Mobile Client & Sync Server

The phone is the **primary interface** (queue · watch · pre/post-watch taps); the PC is the
**analysis system** (download · ASR · tokenize · curate · ledger). This document specifies
the layer that binds them: a small PC server, a two-stage pipeline, and an offline-tolerant
Android client, all over a private Tailscale mesh.

It supersedes DESIGN.md's v1 phone round-trip (static prep-doc HTML + copy-paste "corrections"
blob). That flow was chosen for *zero infra*; a private mesh makes reachability free, so the
online path is now server-backed. The copy-blob fallback (PROPOSALS.md P9) was retired from
the UI on 2026-07-07 — the offline outbox covers unreachability, so taps queue and sync
instead of round-tripping through the clipboard.

---

## Principles

- **Single source of truth on the PC.** The ledger and all staged artifacts live on the PC.
  The phone is a **mirror**, never a second authoritative copy — so there is no two-copy merge,
  no resync reconciliation. This is the same spine DESIGN.md already defines; the server just
  exposes it.
- **Offline-tolerant client.** Never require live connectivity *at watch time*. The phone pulls
  while reachable, caches locally, queues taps in an outbox, and flushes opportunistically. The
  PC being asleep degrades to "syncs later," never to "lost work."
- **Server is thin.** The server is an HTTP wrapper over the existing `ledgerctl` verbs plus a
  job queue. No new intelligence lives here — the smart work stays in the live `/immerse` skill
  (DESIGN.md's "intelligence in skills, not frozen prompts").
- **Two-stage pipeline.** An unattended deterministic **prep batch** runs from the queue; a
  deliberate, live **curate** step runs when you sit down. Batching the heavy plumbing does not
  compromise the in-the-loop curation principle.

---

## Topology

```
   PHONE (primary UI, offline-tolerant)          PC (analysis system, authoritative)
   ┌─────────────────────────────┐               ┌──────────────────────────────────┐
   │ queue screen / share-sheet  │──enqueue──────▶│  server (FastAPI)                │
   │ prep-doc viewer (tappable)  │◀──prep/cards───│   ├─ job queue                   │
   │ video player + subs         │◀──480p video───│   ├─ ledgerctl verbs over HTTP   │
   │ tap outbox → flush          │──taps─────────▶│   └─ staging dir                 │
   │ background sync (WorkMgr)   │                │  worker  → Stage 1 (batch)       │
   └──────────────┬──────────────┘               │          → Stage 2 (curate/live) │
                  │        Tailscale (WireGuard)  │  ledger (SQLite) — the spine     │
                  └───────────────────────────────▶  /immerse writes here            │
                                                  └──────────────────────────────────┘
```

---

## Transport — Tailscale

- **Discovery is free.** MagicDNS gives the PC a stable hostname (`http://<pc>:<port>`), reachable
  from the phone on or off the home network. No mDNS, no port-forwarding, no dynamic-IP dance.
- **Encryption is free.** All traffic is WireGuard-encrypted inside the tailnet, so plain HTTP is
  acceptable for a native client (add an Android cleartext-traffic exception scoped to that host).
  If a browser/PWA secure-context is ever needed, issue certs with `tailscale cert`.
- **Auth is light.** The tailnet already authenticates devices. **Bind the server to the Tailscale
  interface only** (not `0.0.0.0`); add a shared bearer token as belt-and-suspenders. Never expose
  publicly.
- **Availability.** The phone can only sync when the server is up, so run it as a **background
  service** (launchd on macOS / systemd on Linux), not a hand-started process.

---

## Two-stage pipeline

DESIGN.md's `/immerse` did download → ASR → tokenize → analyze → build in one live pass. That
front matter is split off into an unattended batch so you can queue overnight and only spend live
attention on curation.

```
STAGE 1 — PREP BATCH   (unattended; the worker drains the queue automatically)
  queued → downloading(480p) → transcribing → tokenizing → PREPARED
  artifacts staged:  480p H.264 video · punctuated/reconstructed subs sidecar ·
                     tokenized transcript · coverage flags + ranked unknown candidates

STAGE 2 — CURATE       (explicit; the live model — /immerse over PREPARED jobs)
  PREPARED → curating → STAGED
  artifacts staged:  synopsis · thematic keywords · focal points ·
                     ~15 curated native-audio cards (pushed to Anki) · prep-doc JSON
  ledger writes:     exposure (inert until watched) · mined_card
```

**Stage 2 is `/immerse` refactored to consume `PREPARED` jobs** rather than a raw URL — the
download/ASR/tokenize it used to do up front is exactly the batch that already ran. The
`hold_for_review` idea from earlier drafts is moot: Stage 2 is *always* the deliberate step now.

### Job lifecycle

| state | stage | set by | phone reaction |
|---|---|---|---|
| `queued` | — | producer (phone or PC) | — |
| `downloading` · `transcribing` · `tokenizing` | 1 | worker | — |
| `prepared` | 1 done | worker | **pull video** (big, slow — do it overnight) |
| `curating` | 2 | curate step | — |
| `staged` | 2 done | curate step | **pull prep-doc** (tiny, fast — the synopsis + keyword glosses the player shows); watch |
| `reconciled` | — | `POST /taps` (pre-watch feedback) | ready to watch; cards selected. Set **only from a pre-watch state** — feedback that arrives after the close-out (either tap order, or an outbox flush) still records its evidence but leaves a `pushing`/`watched` row alone |
| `pushing` | — | `POST /watched` (the player's **mint cards** / **passive** buttons) | close-out running in the background (clips + Anki push + lapse poll); `progress_msg` narrates it ("pushing card 3/12"); delete is refused |
| `watched` | — | close-out thread, **or `POST /viewtime`** | terminal — a *finished* marker for the lists, nothing more. **Exposure credit is per line played (2026-09-10):** every sitting reports the media ranges it played, and a word counts as seen each time a range covers one of its lines — 2 % watched is the words in that 2 %. Separately, once the sittings carry a `staged`/`reconciled` episode past `PLAY_ACTIVATION_FRACTION` (80 %) the row moves here — no button. After a close-out: cards pushed to Anki (mint cards) or skipped (passive, body `{cards:false}`); a failed push lands on the row's `error` — re-POST `/watched` retries; **local files are kept** (rewatch / passive listening; deletion is manual only) |
| `failed` | any | worker | surface error + retry action |

Orthogonal to state: a `passive` flag (`POST /jobs/{id}/passive`) shelves a
`watched` episode into the phone's **Listen** tab — the passive-listening
collection. The row leaves the queue screen but keeps its state and artifacts;
the phone loops the **already-downloaded episode mp4s** as background audio —
the native player reads the same on-device file the in-app watch/rewatch uses
(`setDataSource(file://…)`), so passive listening never re-downloads media the
phone already has. Un-shelving flips the flag back; delete from the Listen tab
is the same `DELETE /jobs/{id}`.

The Listen tab's now-playing bar carries mp3-player transport (2026-07-10):
scrubber + elapsed/duration clock (also on the lock screen — the MediaSession
publishes duration + `SEEK_TO`), ±10 s skips, speed, and a native sleep timer
(15/30/45/60 min — armed in the service, so it fires with the webview dead).
Per-episode resume positions persist in the service's SharedPreferences and
mirror the video player's saved positions both ways, so a track picks up where
either surface left it, even after a process kill; a finished track clears its
resume point and the loop restarts it from the top. Headphone unplug pauses
(`ACTION_AUDIO_BECOMING_NOISY`). The in-player 🎧 audio mode shares the same
service and gained the live scrubber + cue-level ⏮/⏭ jumps.

The downloaded mp4 survives for the Listen loop for free: **the phone never
auto-deletes videos** (revised 2026-07-09 — the eager delete-at-mark-watched was
removed; it broke passive listening and blocked rewatch). Videos stay on the
device until you delete them explicitly (swipe-delete on a queue or Listen row).
So both passive entry points keep the file with no re-download: the player's
**"🎧 passive"** button (closes out without cards if play time hasn't already
flipped it, then shelves — one tap) and shelving *after* the fact from the
queue's watched **"🎧 passive"** button. The
`⬇` fallback on the Listen tab only appears if the episode was never downloaded
(or was manually deleted).

*(Revised 2026-07-05: taps are pre-watch feedback — known-taps correct the
ledger, ★ high-interest taps steer card selection — so `reconciled` now
precedes `watched`, and the Anki push happens at `watched`, after the user
has actually seen the episode. "Unknown" taps were dropped: candidates are
presumed unknown; untapped = unknown.)*

Jobs are idempotent by `episode_id` (the ledger's stable source hash); re-enqueuing a completed
source is a no-op, matching the exposure unique-index guarantee in DESIGN.md.

---

## Bidirectional initiation — one queue, two producers

Both sides only **enqueue**; the PC worker is the sole executor — whether it
runs as the server's background thread or one-shot from the CLI
(`python -m server.worker [SOURCE ...]`, the `/prepare` skill: enqueue +
synchronous drain, no server needed).

- **From the PC** — `/immerse <url>` (or a small `queuectl` CLI) enqueues.
- **From the phone** — an "add to queue" screen, plus an **Android share-sheet target**: share a
  YouTube link straight out of the YouTube app into the client and it is queued. No copy-paste.

---

## Decoupled pulls (default, decided 2026-07-05)

The video is the dominant transfer; the prep-doc + cards are tiny. Do **not** make the phone wait
for the live curate step to start moving the big bytes:

- **Video pulls at `prepared`** — overnight, over unmetered wifi + while charging.
- **Prep-doc + cards pull at `staged`** — seconds, after the morning curate pass.

**Result:** queue a batch before bed → wake to every video already local → run one curate action →
the lightweight artifacts land in seconds → go. The slow transfer overlaps sleep; the manual step
gates only the small stuff.

*Alternative (rejected as default):* pull nothing until fully `staged`. Simpler (one pull trigger)
but forces the multi-GB transfer into the morning, defeating the wake-up-ready goal. Available as a
one-flag mode for anyone who wants strict "ready = everything ready" atomicity.

---

## Overnight flow

```
 night   queue 4 sources (phone share-sheet / PC)
   │
   ├─ worker drains queue → each job: download 480p → ASR → punctuate → tokenize → coverage
   │                        → PREPARED
   ├─ phone (charging + wifi) auto-pulls each PREPARED job's 480p video + subs
   │
 morning trigger CURATE (live) → synopsis · focal points · ~15 cards → push to Anki → STAGED
   │
   ├─ phone pulls prep-doc + cards (seconds); cards ride AnkiConnect → AnkiWeb → AnkiDroid
   └─ every video local, prep docs cached, deck synced — offline-ready
```

---

## Server API

Thin HTTP over `ledgerctl` verbs + the queue. (Verbs: `materialize-known`,
`record-exposure`, `mark-watched`, `apply-taps`, `promote`, `rate`, `query` — see DESIGN.md.)

| endpoint | maps to | notes |
|---|---|---|
| `POST /jobs` | enqueue | `{source: url\|file\|topic}` → `episode_id`; idempotent |
| `GET /jobs` · `GET /jobs/{id}` | queue read | lifecycle state + progress; annotated with `duration` (seconds), `comprehensibility` (coverage's token_comprehensibility, 0..1) and the ledger episode row's `genre` / `format` / `channel` (the `/immerse` curation labels; null until curated) for the queue's sort/filter/display |
| `POST /jobs/{id}/curate` | launch Stage 2 | kicks the live `/immerse` curate over one/many `prepared` jobs |
| `POST /jobs/{id}/passive` | shelve to Listen tab | `{passive: bool}` — flags a `watched` episode as passive-listening material (409 otherwise; un-shelving always allowed). Pure flag flip: state/artifacts/ledger untouched; `passive` rides back on `GET /jobs` |
| `DELETE /jobs/{id}` | purge | episode dir + cached download + queue row on the request thread (answer in well under a second; `ledger: "pending"`), then the ledger unwind (`purge_episode` → `promote`, 6–7 s on the live ledger) on a background thread (2026-10-14 — it used to run inline and outlive the phone's 6 s deadline, so every delete alerted "unreachable" after succeeding; the phone now also treats a 404 as already-gone); watched episodes keep their ledger evidence and cards. **Series episodes are refused (409) without `?force=true`** — the phone's swipe-delete on them is local-only (below); the real removal is `tools.series remove` on the Mac |
| `GET /video/{id}` | staged file | **resumable** (HTTP range) — available at `prepared`. A series episode whose Mac copy was evicted (`tools.series evict`) answers **503 "restoring"** and re-materializes the 480p copy from the media server in the background — the app retries |
| `GET /video/{id}/subs` | staged file | subtitle sidecar |
| `GET /prep/{id}` | prep-doc JSON | available at `staged`; pre-tokenized sentences w/ readings + glosses |
| `GET /transcript/{id}` | staged coverage | **every** sentence w/ start/end + tokens (prep ships only the i+1 subset) — drives the in-app player's tap-able subtitle overlay; available at `prepared`. tokens carry `t` (aligned start seconds, engine/word_align.py — word/segment granularity for ASR, cue granularity for hand-subs) pacing the player's roll-up window; absent on pre-alignment episodes, where the player falls back to proportional pacing. Top-level `confirm` / `interest` / `should_know` = the ledger's three global lists narrowed to the lemmas in this episode — "think you know" (blue), the standing ★ want-to-learn set (purple), and the 100 most frequent words not yet known (green; `should_know_window` in config) — the snapshot every surface paints from until the live paint state (below) arrives (LIVE_REVIEW.md §6 for the six-colour scheme). Per-sentence `phrases` are units: `{canonical, surface, status, start, end}` — the curate pass's emissions merged with the tracked phrases Stage 1 detected, each with its token span (engine/lemma.py `phrase_span`) and ledger status, so the player underlines the span in the phrase's own colour (paint.ts `phraseClass`) and the popup opens a phrase layer with its own mark from any token inside it; `/definitions` serves the headwords. Per-sentence `grammar` are units too (2026-09-08, GRAMMAR.md — token-anchored units): `{pattern, start, end, status}` for every taxonomy pattern the matcher (engine/grammar.py) found on the line — span over the attachment's tokens (the てしまっ of 食べてしまった) — merged with the curate pass's `note` for that line (a curate-tagged pattern the matcher did not place rides along without a span, proposals flagged `proposed`); top-level `grammar_points` = `{pattern: {gloss, level}}` for every pattern present. The player paints each unit from the pattern's state (paint.ts `grammarClass`, dotted underline) and the popup opens a grammar layer with its own mark (`"g:"` + pattern in the tap store, kind `grammar` on the wire). Top-level `curated` = the curate pass's grammar/phrase notes are aboard; the app downloads its sidecars at video-download time (usually `prepared`) and refreshes them once the episode turns up staged (`refreshSidecars`) |
| `GET /definitions/{id}` | jmdict.db + curate.json + repair.json | JMdict entries for **every** lemma in the episode — content words, particles, aux verbs, pronouns, names — the player's any-word popup (kana keys rank kana-natural/grammar entries first, so の leads with the particle, not 野). Keyed by the Sudachi lemma already on each token, so no client deinflection; the app narrates conjugation itself from the token chain (mobile `inflection.ts`). Compounds/expressions Sudachi splits (帝王切開 → 帝王\|切開, 気を付ける → 気\|を\|付ける) ride along keyed by the joined span — validated headwords only (`compound_entries`), and **lexical units only**: a run can't start inside a particle/auxiliary chain (に関して, として, という are grammar patterns — the grammar axis's job), needs two content tokens (本当に, 呼ばれる are the word plus its glue), and each entry must be the same words as the run (し+ない is not 市内; Sudachi reads both シ\|ナイ). The app reconstructs the join on tap (mobile `compounds.ts`) and shows the widest served run covering the tap (`servedCompoundsAt` — 桃山時代 inside 安土桃山時代 is one layer, not two). `{}` until `tools.jmdict build` has run. Curate-authored `defs` rows merge in flagged `ai`: sole entry for words JMdict lacks (worklist from `tools.jmdict missing`), **prepended** episode-sense entry for words it has — the popup leads with the sense used in this episode, full dictionary entries after. The repair gate's `names` (surface + kind + note) merge the same way, so name taps answer without waiting for curation |
| `GET /words[?rev=N]` | `ledger/wordlists.py` | **the list every word is on (2026-12-22)** — what all colouring reads. `{rev, words, phrases, grammar}`, each an item → `known` / `confirm` (think you know, blue) / `interest` (want to know ★, purple) / `should_know` (green); an item that is absent is unknown. `{rev, same: true}` when the caller's copy is current. ~300 KB, ~20 ms. The phone keeps the one table for every surface (mobile `words.ts`), lays its own unsent marks on top at the moment of the tap, and pulls again at start, on coming back to the app, when an episode opens and after every mark batch lands. Pink (curated keyword, high-value candidate) and the +1 underline are the episode's own and paint only on unknown words |
| `GET /episodes/{id}/paint` | ledger lists, live | the same lists narrowed to one episode; kept for app builds from before `/words` |
| `GET /frontpage` · `GET /news/{id}` | edition index · staged news doc | **the newsroom's front page (2026-11-28, NEWSROOM.md, tools/news.py):** `/frontpage[?date=YYYY-MM-DD]` answers the day's edition (latest when no date; an empty one, not a 404, before the first) — `{date, status, built_at, items:[{id, desk, desk_label, form: native\|written\|deep\|digest, headline, urgent, story, video, blocks, chars, known_share, added_at, read}], dates:[…newest first]}`; `status` is the nightly run's own line, `read` the ledger's finished marker. `/news/{id}` is one item's reader structure: blocks (`headline · summary · note · body · reaction`, a reaction carrying `site`, `camp` and `native` — whose Japanese it is) as runs of sentence idxs into `/transcript`, plus `sources`, `origin`, `video`, `page_secs`. News items are `news_<YYYYMMDD>_<key>` episodes with **no queue row** (the edition is their listing); `/transcript`, `/definitions`, `/episodes/{id}/paint`, `/taps` and `/viewtime` serve them like any text kind — never cards, exposure credit from `read` sittings whose `played` ranges are block spans in pseudo-seconds (block × 30), the manga reader's accounting |
| `GET /manga/library` · `POST /manga/ingest` · `GET /manga/{id}` · `GET /manga/{id}/page/{file}` | manga volumes | MANGA.md (2026-09-14): the media server's manga folder (series → volumes, queue state) and the Read tab's picker; a volume's reader structure (pages + bubbles as sentence-idx runs into `/transcript`) and its page scans (`media_auth`). Manga rows are `manga_<slug>_vNN`, carry `series`/`ep_no` (volume), land on `prepared` after the pages are copied off the mount and boxed on the PC, and the `/immerse` manga pass takes them to `staged`. Text kinds (`page_`, `manga_`) never mint cards; exposure credit comes from the reader's sittings — `played` ranges in page pseudo-seconds (page × 30) |
| `POST /taps` | `apply-taps` + `tools.select` | `{episode_id, batch_id, taps:[[lemma,"k"\|"h"],…]}` — a phrase mark from the popup's phrase layer rides as `[headword,"k"\|"h","phrase"]` and lands on the phrase item, never its words (GRAMMAR.md); pre-watch feedback: "k"→ledger, "h"→card priority; runs final card selection; does NOT imply watched. **Page jobs:** taps are pure ledger evidence — no card selection, no state change. **Lookups (2026-09-07):** the batch also carries `lookups:[[key, n, {confirm\|interest\|should_know\|known\|none: n}, "phrase"?],…]` — every popup open on an item in this episode (cumulative; a re-sent batch replaces the row) with what the word was painted as at each tap. Zero-weight `lookup` evidence: counted (`lemmas.lookups` / `lookups_listed`, `query calibration` → lookups before ✓), never judged — a word you only read stays on its list — **except a blue (think-you-know) word (2026-10-03): an open with no mark on it in the batch is the "not yet" answer** — the server lands a `confirm_defer` (one per word per episode, snapshot aboard), the word re-earns its bar and the scorer learns from it; a ✓ on it in that episode retracts the defer, ★ on a blue word is a defer too, and the response carries `lookup_defers`. Grammar-layer opens are not lookups (the layer rides under any word tapped inside the pattern). **Where it was met (2026-09-08):** a mark entry may carry a 4th element (what the word was painted as) and a 5th (`on\|kw\|off\|audio\|listen\|page\|prep` — the subtitle state / surface at the tap), a lookup entry a 5th `{mode: n}`; both land in the evidence row's context (`list`, `mode`, `modes`) beside the claim snapshot |
| `GET /ambience` · `GET /ambience/sounds/{name}` · `GET /ambience/music/{mood}/{name}` | background sound | **ambience (2026-10-08, tools/ambience.py, skills/ambience):** the catalog of looping sounds (rain, waves, fire, synthesized noise — 30-min Opus loops crossfaded at the seam) and mood music playlists (audio-only YouTube mixes, loudness-matched), each entry with its relative `file`, `ms`, `bytes`; the files behind `media_auth`. The phone's ♫ sheet (manga reader top bar, Read + Listen tabs; a strip above the nav elsewhere) layers any sounds at their own volumes plus one shuffled mood through a native foreground `AmbienceService` that takes **no audio focus** — it sits under the voice clips, the Listen tab and the player; music ducks while a bubble speaks. Entries download on demand (`ambience/<file>` under app data) and the last mix is remembered (`fp.ambience.mix`) for a one-tap resume |
| `GET /lists/{name}` | ledger lists | **the other two global word lists as review rows** (2026-09-04, LIVE_REVIEW.md §1): `interest` = the standing ★ want-to-learn set (common words first), `should_know` = the `should_know_window` most frequent corpus words not yet known (rank order). `{list, words:[…]}`, each row in the confirm-queue word shape — reading, `reading_segs` furigana, `freq_rank`, `exposure_count` / `episode_spread`, watched-episode titles, JMdict `senses` — so the phone renders all three lists with one card (`#/list/interest`, `#/list/should_know`, reached from banners on Progress next to Confirm's) |
| `POST /lists/mark` | `apply-taps` | `{lemma, mark:"k"\|"h", batch_id?}` — a mark made from a list review rather than inside an episode: `k` → tap_known → known (leaves every list), `h` → tap_interest → the ★ list (a should-know word pulled onto want-to-learn). No episode, no card selection; `batch_id` makes a re-flush idempotent. Returns `{lemma, mark, status, interest, duplicate}` |
| `POST /watched/{id}` | `mark-watched` + `tools.deck` | close-out — the player's **mint cards** button (`{cards:true}`) or the first half of its **passive** button (`{cards:false}`): activates exposures immediately (if play time hasn't already — see `POST /viewtime`), then **pushes the selected cards to Anki in a background thread** (responds with `{cards: {queued: N}}`; the job row narrates progress via state `pushing` and flips to `watched`, carrying any push error); re-POST retries a failed push. Body `{cards: false}` = watched-but-disliked: exposures still activate, no cards pushed. **Page jobs never mint cards** regardless of the body — "finished reading" activates exposures only |
| `POST /episodes/{id}/rating` | `record-rating` | post-watch **survey** (SURVEY.md) → append-only `taste_events`. Body `{rating: 1-5\|null, tags:[…], axes:{…}, follow, note, review_id?}`. `axes` are graded 1–5 on `topic_pull·presenter·audio_fidelity·speech_clarity·difficulty` (own sliders; a 5 on `difficulty` = too-hard, not "good"). `follow` ∈ `block·less·neutral·more` is a per-**channel** intent decoupled from the star (kept even when `rating` is null) → upserts `channels.follow_state`. `note` = free text. `tags` (chips) ∈ `already_knew·over_my_head·didnt_grab·format_miss·fascinating·loved_format`. Re-POST appends a new review (on-read verdict takes the latest); a client `review_id` makes it idempotent for outbox replay. Rating+tags+axes+follow ride back on `GET /jobs` (`_taste`) so the app pre-fills a re-review. Ratable pre-watch; a rated-but-unwatched episode keeps its rating through `DELETE /jobs/{id}` (rating-only ledger tombstone). **Series episodes are not rated per episode** — see the next row |
| `POST /series/{slug}/rating` | `rate-series` | (2026-09-20) a box set is rated **as a whole**, thumbs only: body `{rating: -2\|-1\|1\|2\|null, review_id?}` (👎👎 · 👎 · 👍 · 👍👍; null clears) → append-only `series_taste` (latest row = verdict; a client `review_id` dedupes outbox replays; 404 for a slug no ledger episode carries). Rides back as `series_rating` on every episode of the series (`GET /jobs`, `GET /jobs/{id}`) so the phone's series header shows it offline too. No axes, chips, follow or note for series |
| `POST /viewtime` | `record-view-session` | **immersion time** (2026-09-02): one phone-recorded playback sitting. **`played`** (2026-09-10) `[[from, to], …]` — the media ranges the sitting actually played (contiguous playback extends a range; a seek or rewind opens a new one, so a rewatched stretch is listed twice). **This is the exposure signal:** the ledger credits a word once per range covering one of its lines (`load_coverage`); the `🎧` handoff's service segments carry it too. After a `watch` sitting lands the server also runs `activate_played_episodes`: past 80 % of play time the episode's *finished* marker flips and a `staged`/`reconciled` queue row moves to `watched` (response carries `job_watched: true`) — a display rule, not a credit rule. **The player doesn't wait for the route away (2026-09-20):** the sitting is handed over (split in two — plays are summed, so that costs nothing) and the outbox flushed the moment play crosses the 80 % bar and again on the video's `ended`, so the row flips while you're still on the episode instead of with the first word tap in the next one. Listen sittings never credit the active tally `{id, episode_id, kind: watch\|listen, day, start, secs, reached?, duration?, title?, modes?}` — `modes` (2026-09-08) is the sitting's seconds per subtitle state `{on, kw, off, audio}` (the player's cc toggle; a 🎧-handoff service segment is stamped `audio` on import); the ledger splits each word's times seen the same way (`lemmas.seen_by_mode`, `unknown` = plays from sittings that reported no state; a `read` sitting's seconds land under `read`, so `lemmas.seen_read` is the reader's share of `seen_active`) → `view_sessions`. `secs` = wall-clock seconds the media was advancing (rewinds count again, pauses/seeks don't, speed folded out); `reached` vs `duration` = finished or not; `day` is the **device-local** calendar day (a sitting is split at midnight client-side). Active watching (`watch`: the in-app player, including its 🎧 audio-only mode) and passive listening (`listen`: the Listen tab's queue) are kept apart. **`write` (2026-10-11)** is the Journal tab's sitting — output: wall-clock seconds the tab was on screen with the app in the foreground (typing, rereading, going over the reviews alike — no idle cutoff, the screen lock is the stop), `episode_id` `journal`, no `played`, credits nothing; the Progress tab tallies it on its own (✍), outside the input figure and the weekly goal, and `GET /stats` → `media.write` carries its hours beside the journal's entry / character / reviewed counts. **`read` (2026-09-14)** is the manga reader's sitting: active like `watch` (its `played` ranges are page spans in the transcript's pseudo-seconds, it credits exposures and flips the finished marker the same way) but tallied on its own — the Progress tab shows watching, reading and listening separately; the weekly goal counts watch + read. Idempotent on the client-minted `id`; the episode need **not** exist — time spent outlives a deleted row |
| `DELETE /viewtime/{id}` | — | drop one sitting (the app's ✕ on a hand-typed entry; idempotent). Sessions carry a `source`: `app` (recorded), `manual` (typed in on the Progress tab — outside-the-app listening), `import` (the pre-app spreadsheet: `python3 -m tools.import_tracker_pdf PDF`, Listening tab → `watch`, passive tab → `listen`, reconciles to the sheet's own totals) |
| `GET /viewtime` | `query viewtime` | `{sessions:[…]}` — the whole log (`?since=YYYY-MM-DD` narrows), oldest first; the app merges by id into its local log (reinstall backfill) and renders its own Sunday→Saturday weeks on the Progress tab |
| `POST /journal` | `record-journal-entry` | **Journal tab (2026-10-10):** one free-text entry `{id, text, created_at, updated_at}` → `journal`. An **upsert on the client-minted id** — the phone autosaves on every pause in typing, so the same id arrives repeatedly with growing text; a replay whose `updated_at` is older than the stored row is ignored (`{updated:false}`). Plain text, no structure, no ledger effect — the server is the mirror and the backup |
| `DELETE /journal/{id}` | — | drop one entry (the row's delete button; idempotent) |
| `GET /journal` | `query journal` | `{entries:[…]}`, newest first; the app merges by id, taking whichever side has the newer `updated_at` for the text (reinstall backfill), and re-queues anything the server turned out not to hold. **Review (2026-10-11):** each row also carries `review_text` / `review_notes` / `reviewed_at` / `reviewed_text` — the `/journal` skill's rewrite of the entry as a native would say it to a friend, plain-English notes, and the entry text the review was written for. Only the Mac writes these (`ledgerctl journal-review <id> <json>`); the phone takes a newer `reviewed_at` whichever side has the newer text, never sends them (`POST /journal` carries the four phone fields only), and shows the review under the text inside the open row. `reviewed_at` set is the **reviewed marker, for good** — one review per entry, ever (user rule 2026-10-11: they rewrite once after reading it and are done); `query journal --unreviewed` lists the never-reviewed, so a rerun of `/journal` only sees new entries, and an edit after the review changes nothing (the phone labels the review "on your first draft" once the text differs) |
| `GET /chat` · `GET /chat/{id}` · `POST /chat/{id}/messages` | `tools.chat` + `server/chat.py` | **Chat tab (2026-11-30):** a conversation with an AI partner who writes only Japanese. `POST …/messages` `{id, text, at?}` (ids minted on the phone; the conversation's own on its first message — idempotent, and re-posting a `failed` message tries it again) stores the message and wakes the server's chat runner, which hands the turn to **the conversation's own headless Claude Code session** (`claude -p --session-id` on the first turn, `--resume` after — the agent holds the conversation itself; a session that cannot be resumed is replaced by one told the conversation so far). Messages sent while the agent is writing are answered together as the next turn; pending turns survive a server restart. The agent runs in `<work_dir>/chat/agent` with no project settings, no MCP servers and only the tools in config `chat.tools` (web lookups by default). Its answer is `<fix>…</fix><reply>…</reply>`: **`fix` = the user's message as a native would write it**, present when the message was in English or its Japanese was off, absent when it was already natural; the reply follows. `GET /chat/{id}` → `{id, episode_id, title, rev, busy, page_secs, block_count, messages}` — user messages carry `state` (`pending → answered \| failed`), assistant messages `fix`, `text` and `blocks` (`{role: fix\|reply, index, lines}` — runs of sentence idxs into `/transcript`); the phone polls `rev` while `busy`. What the agent wrote is staged as a text episode `chat_<id>` with **no queue row** (`<work_dir>/chat/<id>.json` is the conversation): `/transcript`, `/definitions`, `/episodes/{id}/paint`, `/taps` and `/viewtime` serve it like a news item — never cards, exposure credit from `read` sittings whose `played` ranges are block spans in pseudo-seconds (block × 30). The transcript only grows; each turn re-runs coverage and recounts the exposure rows written when it was shorter. The user's own messages are not staged and credit nothing. `GET /chat` lists conversations, newest first. **About something (2026-11-30):** `about` `{episode_id, at?, title?}` on a conversation's first message (the phone's 💬 buttons) makes it a conversation about that video / manga volume / news item — kept on the conversation as `{episode_id, kind, title, at?}` and returned by `GET /chat/{id}` (its title as `about` in `GET /chat` rows). The session's first turn (and a replacement session's) then opens with a note from the app, built by `tools.chat about_context` from what is on disk: title, channel, source links, the curate synopsis, and the thing's own text — subtitles with their times, manga bubbles under their pages, the article — with a ▶ where the user is (`at` = video seconds, or a manga page's pseudo-time) and a request not to give away what comes after it. Over 30 000 characters the text is cut to a window around the position (mostly what led up to it). An artifact with no files on the Mac still gets its title. config `chat`: `enabled`, `model` (default `opus`), `tools`, `timeout` |
| `GET /stats` | `query summary` + `query media` | the Progress tab's ledger dashboard: known / learning counts, frequency-band coverage, the three list sizes (`evidence_by_source` still rides along for the CLI, but the tab no longer lists it — 2026-09-22, raw evidence-row counts read as a second, contradictory word tally) — and **`media` (2026-09-22): watching / reading / listening side by side**. Per medium: `sittings`, `hours`, `episodes` (the time log), `words_seen` (token sightings credited to it — watch = `seen_active` minus the reader's share, read = `lemmas.seen_read`, listen = `seen_passive`), `unique_words` / `only_here` / `unique_known`, `first_met` / `first_met_known` (words whose first credited sighting was there, and how many are known now), `lookups` / `unique_looked_up` (the lookup rows' per-mode split: `manga` + `page` → read, player states + `prep` → watch), `marked_known` / `marked_unknown` / `marked_interest` (marks made there, by `context.mode` else the episode's kind), `became_known` / `became_learning` / `became_known_30d` (`status_log` transitions whose tipping evidence was made there), `app_hours` / `words_per_hour` (density: sightings per hour of the app's own sittings), and for reading `pages_read` / `pages_turned` / `words_read` / `chars_read` / `words_per_minute` / `chars_per_minute`. **`media.reading`** is the reading-speed series behind those: `{days:[{day, sittings, pages, words, chars, minutes, minutes_measured, wpm, cpm}], volumes:[…], total}` — the coverage pass stamps every read episode's per-page word / char counts (`episodes.page_words`), a reader sitting's page spans pick those pages, and the sitting's wall-clock minutes make the speed (a volume not yet stamped contributes pages and minutes but no speed; `python3 -m ledger.ledgerctl backfill-page-words` stamps old ones). The Progress tab shows **characters** (字/分 — the unit Japanese readers use; adult prose ≈ 500–600): characters read + chars/min rows in the medium table, chars/min by day as a line under it, and a by-day table beneath. Words/min stays in the payload but is not shown. `elsewhere` carries the same mark / transition counts for a list review (`list`), the confirm queue (`confirm`, plus its `confirmed` / `deferred` answers) and imports. The Progress tab renders it as one table ("By medium") under the coverage bars |
| `GET /coverage` | `query` | coverage %, trends, `needs_review` queue, mining candidates |
| `GET /health` | — | liveness for the client's reachability check |

---

## Video handling

- **Download at 480p** directly (`yt-dlp -f "bestvideo[height<=480]+bestaudio/best[height<=480]"`) —
  cheaper than downloading high and transcoding down, and skips a whole transcode stage.
- **Remux/transcode to H.264 mp4** (the pipeline's only transcode). YouTube 480p is often VP9/AV1;
  normalizing to H.264 guarantees playback on any Android player. ffmpeg is already vendored.
- **Local files are capped at the same resolution.** A local source is whatever the user happened
  to have — often a 1080p master — so `stage_video` scales anything taller than
  `server.video_resolution` down on the way in. Only the download step can be skipped for local
  sources, never the cap: a staged file the phone cannot realistically pull is not staged at all.
- **Hard ceiling: 2 GiB per video file.** The in-app player is a WebView `<video>`, and a local
  file larger than 2,147,483,648 bytes downloads fine and then fails to play ("playback failed").
  A 100-minute 1080p episode clears that ceiling; the same episode at 480p is ~0.5 GB. This is the
  real reason the cap is not optional — an uncapped long local file produces a download that
  completes and a video that will not open.
- **Ship the subtitle sidecar** with the video so you watch with the exact subs the analysis used.
- **Retention — both sides** (video maintenance is a first-class concern):
  - *PC:* a staged video may be purged once the phone confirms pull **and** the episode is
    `reconciled`.
  - *Phone:* **no automatic deletion** (revised 2026-07-09) — videos are kept after `watched` for
    rewatch and passive listening, and removed only by an explicit swipe-delete. *Planned:* a visible
    storage-used readout and an opt-in size cap (LRU over non-passive watched videos) so a large
    queue can't fill the device; until then, reclaim space by deleting rows by hand.

---

## Manga — volumes from the media server (2026-09-14)

See MANGA.md. `tools/manga.py` (the `/manga` skill, or ＋ queue on a
manga's page on the phone) enqueues `manga://<slug>/<n>` volumes; the worker copies the
page scans off the media server's mount (`/Volumes/library/Japanese/manga`),
boxes the bubbles on the desktop GPU (mokuro — its text is only a draft; the
pages are parked on the PC over ssh just for that), and runs coverage; then `/manga read` has Opus subagents read every page
and gloss every bubble in one pass (`read-apply` rebuilds the volume and its
bubble glosses ride on `/transcript`), and the `/immerse` manga pass adds
dictionary entries + a synopsis. The phone's **Read** tab (`views/pages.ts`) puts manga on
the Series page's shelves (2026-12-22, `shelves.ts`): on phone (a half-pulled
volume included) · curated · started · read · **in the library, not set up** ·
👎 (folded) · still preparing, with covers (`GET /manga/cover/{slug}`, kept on
the phone by `posters.ts`). A manga's own page (`#/pages/<slug>`) has its
thumbs (rated as `manga:<slug>`, apart from a show of the same slug), its
volumes, and the volumes the media server still holds, each with ＋ queue; ⬇ pulls the bundle (structure + tokens + dictionary +
every page, resumable), 📖 opens the manga reader — page scans with the
bubble text laid invisibly over them, so the usual colour washes and taps land
on the printed words; comicReader's reading modes (RTL / LTR / vertical) and
continuous scrolling, remembered per series (MANGA.md "The reader").
Swipe-delete on a volume is phone-local, like series.

## Games — visual novels (2026-12-21)

`tools/game.py` turns a visual novel's script into episodes, one per in-game
day (`game://<slug>/<day>` → `game_<slug>_d<nn>`, kind `game`), on a page clock
like manga. `GET /game/{id}` serves the page → message → sentence map. On the
phone the Games tab launches the engine full screen in the app's own process
(`GameActivity`, from the local-only module `../gameEngine`; without that
folder the app builds the same, minus games). Over it lies `game.html`
(`src/game-overlay.ts`), a transparent page on the app's origin, so marks,
lookups and the outbox are the app's own. The engine reports each character as
script message + offset; `src/game-map.ts` turns that into words; the engine
draws them in the colours it is told. Time is a `game` sitting whose `played`
spans cover only lines that appeared. Back closes the popup, then returns to
the app with the game paused.

The game's files go in `Android/data/app.fullpipe.mobile/files/games/<slug>/`.
The app must create that folder (open the Games tab once), then `adb push`:
a folder made by adb is unreadable to the app. Saves sit in `fsnr-saves/` there.

## Series — box sets from the media server (2026-09-04; moved off the desktop 2026-09-14)

`tools/series.py` (the `/series` skill) ingests already-downloaded shows from
the media server's library (the Raspberry Pi's `library` share, mounted at
`/Volumes/library/Japanese/...` — tools/library.py): the Mac transcodes a
480p copy of each episode straight off the mount (VideoToolbox; the original
is only read), keeps the Japanese subtitle sidecar beside the manifest, parks
a copy of both on the server's writable `t7` share, and the queue gets one job per
episode carrying its **playlist identity** — `series` (slug), `series_title`,
`ep_no` — with the stable id `ser_<slug>_eNN` (source `series://<slug>/<n>`).
From `prepared` on it is an ordinary episode: `/immerse` curates, the phone
pulls, taps, marks watched. The ledger row keeps `series` /
`ep_no` and uses the series title as its `channel`. **Rating is per series,
not per episode** (2026-09-20): the survey block never appears on a series
row or in the player for a series episode; instead the series header (and
the player's close-out) carries a 👎 / 👍 pair — tap the side you're on to
toggle single ⇄ double, tap the other side to switch — stored as one thumbs
verdict for the whole set (`POST /series/{slug}/rating`, ledger
`series_taste`). Nothing clears it from the phone; the verdict only moves.
**The end card asks too (2026-11-30):** when a video ends, the up-next overlay
leads with the same 👎 / 👍 pair (the set's verdict for a series episode, the
video's for anything else) above "up next"; it drives the rating block under
the video rather than keeping its own state, a tap holds the autoplay
countdown at ≥ 5 s so the second tap fits, and the card now also shows when
nothing is next (thumbs + close).
**Thumbs only (2026-11-30):** the survey UI is gone — a standalone video's
rating block (queue row, under the player, end card) is the 👎 / 👍 pair and
nothing else; the phone sends `rating` with empty `tags` / `axes`, no
`follow`, no `note`. The endpoint and the ledger are unchanged, so older
survey answers still read back (SURVEY.md).

**Retention is tiered so a rewatch never costs the derived data:**

- *Phone:* swipe-delete on a series row removes **only the downloaded video and
  its sidecars from the phone** — no server call, taps and cached prep stay,
  works offline. `⬇` (row or series header) brings it back. Watched rows keep
  a `⬇` for the same reason.
- *Mac:* `tools.series evict <slug>` drops `video.mp4` (+ the acquire mp3) of
  watched episodes; `fetch` or the phone's next `GET /video` restores from the
  media server. Transcript, coverage, curate, prep, picks, clips, ledger
  evidence and cards are untouched — unless `evict --artifacts`, which drops
  the derived files too, per episode and only once the archive below is
  verified current. While a restore runs the server answers **503 +
  `Retry-After: 10`** on `/video`, `/video/{id}/subs`, `/prep`, `/transcript`,
  `/definitions` and `/paint` for that episode (artifacts come back first,
  then the video); the native downloader polls on it for up to 15 min with
  the button reading `⬇ restoring…` instead of failing. A restore that finds
  nothing archived answers 404 on the next request (no endless polling).
- *Media server:* 480p stage copies under `/Volumes/t7/fullpipe_stage/<slug>/`
  (a copy, not a transcode, on restore) **and the artifact archive**
  `/Volumes/t7/fullpipe_archive/<slug>/` (2026-09-20) — `tools.series archive`
  mirrors every derived file, the manifest/srt and a queue-row snapshot there,
  idempotently, never deleting; the server runs it for an episode as it flips
  to watched and the nightly backup runs `archive --all`. The originals on
  the `library` share are never modified or deleted.

**The Series page** (2026-12-22, mobile `views/series.ts` + `shelves.ts`; before
that a section on the queue, which now carries one line linking here): tabs
keep **Anime · Drama · Movies · Other** apart (from the episodes' `format`; a
single episode of an hour or more is a film), a search box answers from every
shelf, and each show sits on exactly one shelf, in this order: **On phone**
(any episode downloaded or downloading; a row with ▶ / ⬇ for the next episode,
last played first) · **Not on phone, curated** (never started; picture grid,
sort menu) · **Not on phone, started** (folded) · **Watched** (best liked
first, for downloading again) · **In the library, not curated** · **👎 Thumbs
down** (folded; still downloadable) · **Still preparing** (folded). Being on the
phone beats a 👎. "Last played" needs 5 min of the app's own watching in a day,
so the Clips feed's 30 s plays don't reorder anything. A shelf shows 12 until
"show all". Pictures: `GET /series/{slug}/poster` (`tools/posters.py`), a frame
of the first episode, cut on first request into `<work_dir>/series_posters/`; the phone downloads each
once into app storage (`posters.ts` — its webview drops plain-http `<img>`s).
The uncurated list: `GET /series/library` (`tools/holdings.py`) →
`{items: [{title, year, kind, episodes}], scanning}`, a read-only walk of the
library's `anime/`, `anime/retro/` and `drama/` minus every ingested
`remote_dir`, kept in `<work_dir>/holdings.json` and renewed in the background
when over 6 h old.

**A show's own page** (`#/series/<slug>`) has the title · n/N watched · m on
phone · the set's 👎 / 👍 over an **action strip** and its rows in `ep_no`
order with an `EPnn` chip. The strip
(2026-10-16 — these used to be header buttons) is the first thing under the
header, above the first episode: **`▶ EPnn` / `⬇ EPnn`** resumes or fetches
the next unwatched episode (a finished set offers `↺` from the top); **`⬇ series (k)`**
fetches every episode with a video on the server that isn't on the phone —
**watched ones included** (a box set is pulled to be watched or rewatched
as a whole; the server keeps or restores a watched series episode's video) —
through the background download queue, hidden offline and once the set is
complete; **`🗑 series (m)`** removes every downloaded episode from the
phone after a confirm — the swipe-delete of a series row in bulk: phone-local,
taps / cached prep / ledger history untouched, works offline, `⬇` brings
them back. **Seasons** (2026-10-16): a show whose files carried season
numbers (`ep_no` ≥ 100 = season × 100 + episode, the `SnEnn` chip — Dorohedoro,
Solo Leveling) gets one collapsible per season inside the series block, each
with its own `⬇ Sn (k)` / `🗑 Sn (m)` on its header, and **only the season
you're in starts open** — the one holding the next episode to watch (a
finished show rests on its last) — so a show on the phone lists the season
being watched, not every episode that exists; the other seasons fold to one
line each. A show ingested without season numbers (EP01…) is one list, no
season headers. **The toolbar's `⬇ all videos` sweep skips series rows**
(2026-10-15) — it fetches standalone episodes only, so a box set is never
pulled in bulk by accident; each series downloads from its own strip or
season buttons. Fold state is remembered per shelf, series and
season (`fp.seriespage.*` / `fp.series.*` in localStorage; a season with no remembered state
opens iff it is the current one). When an
episode ends the player shows an **up next** card and — if the next episode is
downloaded and Settings → Playback → Autoplay is on — rolls into it after an
8 s countdown, and the video it lands on starts by itself. Watched follows
from play time (`POST /viewtime`), no tap. **📺 Broadcast** (2026-11-30,
mobile `broadcast.ts`): the 📺 ▶ button on the Series page's On phone header turns the box
sets on the phone into a TV channel — the roll-on (end card, ⏩, the audio
service's playlist) takes turns between shows instead of staying in one: an
episode of a series, then the next series' next unwatched episode, round and
round in the list's title order, each show in its own playlist order. Only
downloaded episodes air; a show sits out at its first episode that is not on
the phone, or once finished. The rotation resumes after the show that aired
last (`fp.broadcast.last`). The mode (`fp.broadcast.on`) lasts while the
player rolls on by itself and ends when an episode is picked from a list —
a row or a series' own ▶ EPnn plays that one series as before. The roll-on follows what is being
done (2026-11-30, `upnext.ts`): while **watching** it never lands on audio
content — a `format` of podcast / radio / audio-drama / audio-only, or
anything last followed in the player's 🎧 audio mode (`fp.audio.heard`;
playing it on screen again makes it a video again); while **listening**
(audio mode) everything is eligible, audio content first. Audio mode hands
the native service the whole roll-on chain as a `watch` playlist, which plays
through once and stops (only the Listen tab's queue loops); the player
follows the service to each next episode.

## The Android client

**Build: Capacitor** (web UI wrapped native) — recommended. Reuses the `render/` prep-doc template
DESIGN.md already plans, gets native audio + filesystem + offline cache cheaply, and sidesteps the
iOS-style `file://` fragility that PROPOSALS.md P9 works around. *Native Kotlin* is the alternative
if best-in-class furigana/tap typography is worth a separate codebase.

**Responsibilities**
- ~~Render the prep doc~~ **No prep page (2026-09-10).** The player is the episode's only screen:
  video, then under it the curated synopsis (あらすじ, ruby-annotated), the rating, and three
  actions — **delete** (the queue's swipe-delete), **passive** (close out without cards + shelve
  on Listen), **mint cards** (`POST /watched {cards:true}` — the Anki push, opt-in). Keyword
  glosses / focal points still ride the prep doc into the player's tap popup; the rest of the
  old page (stats, key-vocab table, i+1 sentences, reinforcement) is gone. There is no
  "mark watched" button: watched follows from play time (`POST /viewtime`).
- **5ch thread reader removed (2026-11-29).** The standalone reader (queue a thread URL → a
  `page_` job → the Read tab's thread list and `#/page/<id>` reader) is gone: 5ch reaches the
  phone through the news view (the newsroom reads threads with `tools/pages.py` and carries
  real posts as reactions). `POST /jobs` refuses a thread URL; the Read tab is manga only.
  Mentions of page jobs / the Pages tab elsewhere in this document are history.
- **Home-screen widget (2026-11-30).** `FullpipeWidget` — the day's dashboard, built to be the
  first thing on the phone: a strip on top and a scrolling feed of picture cards under it (the
  first version — four text rows and five headlines turning over — was rejected the same day as
  empty; the model is the launcher's own news page). **Strip:** ▶ plays / pauses the watch queue's
  *audio content* (podcasts, radio, anything last followed in the player's 🎧 mode — `upnext.ts`
  `isAudioContent`) with the app closed, as active listening (`PassiveAudioService`
  `ACTION_WIDGET_PLAY`, kind `watch`; never the passive Listen shelf); today's minutes; labelled
  buttons into the clips feed, the video list and the front page. **Feed:** what was left
  part-way first, then a video for every two unread headlines, and a clips card; each card opens
  the thing itself (`#/player/<id>`, `#/front/~/<news id>`, `#/clips`). A collection inside the
  RemoteViews (`RemoteCollectionItems`, Android 12+), two columns of big cards from 520 dp wide
  (inner screen), compact rows on the cover screen, the old headline flipper under 200 dp high.
  **Pictures** (`WidgetImages`, small 16:9 JPEGs in `files/widget_img`, handed to the launcher by
  `WidgetImageProvider` as content:// addresses): a video gets YouTube's thumbnail, else a frame
  of the file on the phone (at the resume point when part-way); the clips card a frame of one
  offline clip; a story the server's picture — `GET /thumb/<news id>`, found by `tools/thumbs.py`
  from the story's source page (`og:image`), started by `GET /frontpage`, which stamps each item
  `image`. A story with no picture is a text card. Everything the widget shows lives in the
  webview's localStorage, so the page hands it a snapshot (`src/widget.ts` →
  `WidgetPlugin.update`) on start, on every view change and on leaving the app; the widget also
  pulls `/frontpage` itself (≤ every 20 min, quiet offline). Colours follow the wallpaper.
  `adb logcat -s FullpipeWidget` shows the sizes the launcher reports and pictures it could not get.
- **Back button (2026-11-29).** Capacitor leaves the Android back button to the (absent) App
  plugin, so it used to finish the activity from any view. `MainActivity` now handles it: the
  page gets first refusal (`window.fpBack` in `main.ts` — an open menu, fullscreen), then the
  webview's history steps back to the last view; only from the first view does the app go to
  the background (not finished, so playback and downloads carry on).
- **⬇ download all (2026-11-29).** The queue toolbar's one morning tap (`downloadall.ts`):
  every ready standalone video not on the phone (native background queue), the latest news
  edition with every article bundle and the stories' broadcaster clips, and the Clips feed's
  next 100 clips (`clipstore.ts`). A line under the toolbar says what each part did. Series,
  manga and pages keep their own ⬇ buttons.
- **Clips: 👎 and offline (2026-11-29).** 👎 on a card (undo until it is swiped away) sends a
  `clip_flag` behaviour event through the outbox: the clip is never served again
  (`tools.clips.flagged`; files stay so the pick is not re-cut) and stops counting towards its
  ★ / should-know word's two clips, so the next sweep finds another line. Downloaded clips
  (`clips/feed.json` + `clips/<episode>_<idx>.mp4` on the phone; each download replaces the
  set) play from the file, and are the whole feed — least shown first — when the server is out
  of reach. The Settings subtitle defaults (furigana, which lines show) apply to clip cards.
- **Clips tab (2026-11-29).** A vertical swipe feed (`views/clips.ts`, server `tools/clips.py`):
  each card is ~30 s of video already watched, cut around a line worth hearing again, looping
  under the player's own subtitle overlay (same roll-up lines, colours, size / height prefs;
  every word tappable, marks sync as in the player; the curated English sits behind a
  "meaning" button). A scrolling list of the clip's lines under the video was tried first and
  rejected the same day as distracting. Clips are fetched whole and played from memory — the
  webview will not load a <video> straight from the server. Three sources of lines: the curate pass's picks, and — for every ★ want-to-learn
  and should-know word — up to two heard lines the word occurs on (the ledger's exposure rows
  say where; easiest line first). **Only heard lines are ever shown** (played ranges, or the
  finished flag for old episodes), so nothing is spoiled. **Rotation:** while a clip's word is
  not known it stays in rotation, never-shown first, then least shown; once the word is known
  the clip fades out on widening gaps (1 · 3 · 7 · 16 · 35 · 75 days after the word turned
  known / the last showing), then retires. No grading — nothing is tested — so it is an
  expanding-interval schedule, not FSRS's memory model; a ✗ puts the word back in rotation.
  **Cutting:** a server thread sweeps at start, every 15 min, after each watch sitting, and on request
  (`POST /clips/sweep`, `tools.clips sweep` — `/nightly` calls it once its videos are staged) —
  standalone videos get every pick cut as soon as they are curated (the video is deleted after
  the watch), series lines are cut once heard (the video stays on t7). Clips live in
  `<work_dir>/clips/<episode>/<sentence_idx>.{mp4,json}`, self-contained and outside the
  episode dir, so they outlive the episode's deletion. **Recorded:** a `clip` behaviour event
  per showing (seconds held, loops, meaning opened) and one sitting with `source: "clip"` —
  watch time and lines heard again (first pass only), excluded from finished-episode maths and
  the engagement model. `GET /clips`, `GET /clips/{episode}/{idx}.mp4`.
  **On the phone (2026-11-30, `clipstore.ts`):** the phone holds a rolling set of clips, up to a
  budget (Settings → Clips: none / 50 / 100 / 200 / 500 / 1000, ~1.5 MB each; default 100), and the tab plays
  from that set first — server reachable or not — until each clip in it has been shown; the end
  card then says the next ones stream from the server (no server: the set goes round again,
  least shown first). The queue's **⬇ download all** is the only download: it syncs the set
  (`POST /clips/sync {have, limit}`, `tools.clips.sync`) — the phone names what it holds
  unshown, the server answers with the set to hold: those, the fade-outs due now, the fade-outs
  coming due within 7 days (one clip a word, at most a quarter of the budget, stamped `due_at`
  and held back until then) and the feed's next clips — by name only; the bundles of the ones the phone lacks come 40 at a
  time from `POST /clips/bundles {ids}` (a thousand in one answer is ~50 MB) and are kept one
  file a clip beside its mp4. Named files are fetched, every other
  file is removed — a clip leaves once shown, thumbed down or retired, and returns when its
  next showing nears.
- **Chat tab (`#/chat`, `#/chat/<id>`, `#/chat/new`, 2026-11-30).** An AI conversation partner who answers only in
  Japanese (server: the row above). You on the right as plain bubbles; each answer on the left as the news
  reader's text — every token a tap target, the shared popup and mark cycle, marks synced live under mode
  `page`. When you wrote in English or your Japanese was off, the answer opens with **自然な言い方** — your
  message as a native would have written it — then the reply. An answer shows at once as plain text and turns
  tappable when its tokens arrive. Reading is a `read` sitting on the conversation's episode: the clock walks
  the agent's blocks that are on screen top to bottom, about the time each takes to read, and rests on the
  last, so credit is the blocks that were shown (your own messages credit nothing). The picker in the bar
  switches conversations, ＋ starts one; the last conversation opened is cached whole and rereads offline —
  sending needs the server (a message that did not get through stays, with a tap to send it again).
  **💬 talk about this (`chat-about.ts`):** a 💬 under the player (beside delete / passive / mint), in the manga
  reader's top bar, in an open news item's footer and on every clip card opens a *new* conversation about that
  thing, from where you are in it — the playing second, the open page, the clip's line. A line under the bar
  names it (title · time or page) and leads back to it; the agent has its text and your place, so "what did she
  mean just now?" needs no explaining, and it does not give away what comes after your place unless asked. The
  picker shows such a conversation as `first line — title`.
- **Journal tab (2026-10-10).** A list of free-text entries, newest first, each a collapsible
  row (date · first line); the top row is the new entry — same closed look, an empty box when
  open. Text autosaves as you type (phone-local at once, `POST /journal` through the outbox);
  closing the new row with text in it files it into the list. Delete from inside the open row.
  **Review (2026-10-11):** `/journal` on the Mac writes a review onto the server's row; the
  open row shows it under the text box — "Said to a friend": the entry as a native would say
  it in casual speech, then plain-English notes on what changed. A ✓ on the closed row marks a
  reviewed entry — for good: the user rewrites once after reading the review and is done, the
  block then says "on your first draft", and the entry is never reviewed again. **Time on the tab is recorded** as a `write` sitting
  (`POST /viewtime`, mobile `viewtime.ts` WriteRecorder): the clock runs the whole time the tab
  is on screen and the app in the foreground, checkpointed every 5 s, closed on the way to another
  tab; the Progress tab shows it as ✍ written time (its own tile, the day / week split lines, a
  writing column in "By medium" with entries / characters written / reviewed).
- Capture "know / don't-know" taps → local **outbox**; flush to `POST /taps` when reachable. Each
  batch carries a client-generated `batch_id` so a re-flush after reconnect is **idempotent**.
  Marks **sync live** (2026-09-05, mobile `livesync.ts`): a ✓/★/✗ anywhere — player
  popup, page reader — starts a short debounce, then the episode's whole mark set is frozen into
  one batch and the outbox flushes; no submit button. Because every batch is the full set, the
  server dedupes tap evidence per (word, source, episode) so re-sent snapshots never stack weight.
- Offline cache of pulled prep docs + videos. Video downloads are manual-tap but run in a
  **native foreground service** (`VideoDownloadService`, `dataSync` type, progress notification,
  wake lock): they keep going when you switch tabs or leave the app, results wait natively until
  the webview has written its record (reconcile on every foreground return), and every ⬇ button
  paints its own episode from one shared state (`downloads.ts`) — two downloads at once no longer
  show each other's numbers. (2026-09-20; before this the webview pulled the file itself and died
  with backgrounding.) A WorkManager *unmetered + charging* auto-pull is still not built.
- In-app learning player: WebView `<video>` over the downloaded local file
  under a subtitle overlay built from the tokenized transcript —
  watch-time word taps land in the same tap store/outbox as prep-doc taps.
  Prep-doc keywords highlight orange and pop gloss + curate notes on tap;
  subtitle modes on / keyword-only / off; cues linger to the next line so ASR
  end-times don't cut subs early. Replay-line / prev / next / speed /
  furigana / fullscreen; resume position.
- Queue screen: per-item lifecycle state, download progress, storage used, pin/delete.
- Immersion-time record (Progress tab): the player feeds a recorder from its
  playback ticks; the native passive-audio service logs its own listening
  sittings (it runs with the webview dead) which the app drains on
  foreground. Watching and listening are separate buckets; days roll up
  into collapsible Sunday→Saturday weeks; each sitting ships to
  `POST /viewtime`.
- **Not a card reviewer** — AnkiDroid owns review (cards arrive via AnkiConnect → AnkiWeb →
  AnkiDroid). The client may deep-link into AnkiDroid.

---

## Sync semantics

- **One outbox for every write** *(built 2026-07-06)*. All client-side mutations — tap batches,
  mark-watched, ratings, enqueues, time sittings — are typed actions in a FIFO outbox, flushed opportunistically
  (live mark-sync / app-foreground / network-return). FIFO preserves the workflow order: an episode's
  feedback flushes before its close-out. Downloaded episodes are therefore fully usable offline:
  watch, tap, mint / shelve passive, rate — the server catches up at the next sync.
- **Idempotent replays.** `batch_id` on every tap POST and a client-minted `review_id` on every
  rating POST; the server dedupes both. `POST /watched` and `POST /jobs` are idempotent by
  construction. So a double-flush after a flaky connection is harmless. A permanently rejected
  action (404/409/410/422 — e.g. the episode was deleted on the PC) is dropped instead of
  poisoning the queue.
- **Offline queue.** The client caches the last `GET /jobs` snapshot and rebuilds the queue screen
  from it when unreachable, overlaying pending outbox actions (a queued close-out reads as
  watched with a `⇪ pending sync` chip). Prep docs auto-cache for staged episodes on every online
  queue load, and the `⬇` download bundle includes the prep doc alongside video / subs /
  transcript / definitions.
- **Per-artifact readiness.** "Ready" is per artifact class, not per job: video ready at `prepared`,
  prep+cards ready at `staged`. The decoupled-pull default relies on this.
- **Reconcile.** `POST /taps` *is* the `/reconcile` round-trip — no copy-paste blob; offline
  taps wait in the outbox and sync when reachable (the P9 blob button was retired 2026-07-07).

---

## New components

```
fullPipe/
└── server/                  # FastAPI: job queue + ledgerctl verbs over HTTP, Tailscale-bound  [BUILT]
    ├── app.py               #   routes (table above) + auth + uvicorn entry
    ├── jobqueue.py          #   job model + lifecycle (named to dodge stdlib `queue`)
    ├── worker.py            #   Stage 1 batch drain · video staging · Stage 2 artifact watch
    └── app.fullpipe.server.plist   # launchd service template

anki/mobile/                 # Capacitor Android client (video player + close-out · sync)  [BUILT]
                             # — its own subproject, not under fullPipe/ (decided 2026-07-05);
                             #   see mobile/README.md for layout + build
```

Reuses: `engine/` (download·ASR·tokenize·anki), `ledger/ledgerctl.py` (the verbs), `render/`
(prep-doc template, now hydrated by `GET /prep`). Adds only the queue/worker and the client.

---

## Next steps

*Groundwork already in place (2026-07-05 build): the ledger side of `POST /taps` exists —
`apply_taps` / `poll_lapses` / `mark_watched` are importable functions, `tap_batches` gives
batch_id replay dedup, and Stage 1's per-episode artifacts (`transcript.json` · `sentences.srt` ·
`coverage.json` · `prep.html` · `clips/`) are laid out under `<work_dir>/episodes/<id>/` by the
`acquire`/`coverage`/`render`/`deck` tools (see README.md). The server wraps these; it does not
reimplement them.*

1. ~~Stand up `server/` with the job queue + the `ledgerctl` verb routes; bind to the Tailscale
   interface as a launchd service.~~ **Done 2026-07-05.** The worker runs Stage 1 itself
   (`tools.acquire` + video staging + `tools.coverage`) and *watches* for Stage-2 artifacts
   (`curate.json` + `prep.html` appearing flips prepared/curating → staged); `POST /curate`
   just marks the state — the live curate remains `/immerse` on the PC.
2. ~~Teach `/immerse` to consume `prepared` jobs.~~ **Done 2026-07-05.** Bare `/immerse` is now
   queue-aware: reviews the queue (`server.jobqueue` CLI), asks what to curate, skips
   acquire/coverage when Stage-1 artifacts exist, and closes jobs to `staged` itself.
3. ~~Scaffold the Capacitor client~~ **Done 2026-07-05 → `anki/mobile/`.** Remaining from this
   item: WorkManager *automatic* video pull (downloads are manual-tap, but since 2026-09-20 they
   run in a native foreground service and survive backgrounding) and the
   retention/pin/storage-cap controls.
4. ~~Wire the Android share-sheet enqueue target.~~ **Done** (ShareTargetPlugin → queue screen).
5. Prove the overnight flow end-to-end on one batch: queue at night → videos local by morning →
   curate → cards + prep sync in seconds.
