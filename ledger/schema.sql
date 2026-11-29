-- Immersion Workstation ledger (DESIGN.md — The Ledger).
-- Event-sourced: `evidence` is the append-only truth; `lemmas` is a cached
-- projection recomputed by `promote`. Persists only the delta Anki can't see
-- (exposure + taps) — the Anki-known set is recomputed live, never stored.
-- P2: no `mature` state. P3: episode_id is a real column. P4: exposure
-- idempotency via partial unique index.

PRAGMA journal_mode = WAL;

-- Cached projection of the NON-Anki verdict. Fast reads for materialize-known.
-- Holds two item kinds sharing one key space (GRAMMAR.md — one ledger, three
-- item kinds): kind='word' (SudachiPy dictionary form) and kind='phrase'
-- (JMdict multi-token headword, e.g. 気を付ける). Grammar has its own
-- projection table (grammar_points) — its key is the pattern string.
CREATE TABLE IF NOT EXISTS lemmas (
    lemma          TEXT PRIMARY KEY,      -- SudachiPy dictionary form / JMdict phrase headword = join key
    kind           TEXT NOT NULL DEFAULT 'word',  -- word|phrase
    reading        TEXT,                  -- homograph disambiguation aid
    pos            TEXT,
    freq_rank      INTEGER,               -- from freq table; NULL if absent
    status         TEXT NOT NULL DEFAULT 'unknown',   -- unknown|learning|known
    confidence     REAL NOT NULL DEFAULT 0,
    exposure_count INTEGER NOT NULL DEFAULT 0,         -- activated (watched) exposures
    episode_spread INTEGER NOT NULL DEFAULT 0,         -- distinct watched episodes
    seen_active    INTEGER NOT NULL DEFAULT 0,         -- times seen: Σ occurrences × player plays over watched episodes
    seen_passive   INTEGER NOT NULL DEFAULT 0,         -- times heard: Σ occurrences × Listen-tab plays (never feeds θ)
    lookups        INTEGER NOT NULL DEFAULT 0,         -- popup opens with no mark (source='lookup' rows, Σ n)
    lookups_listed INTEGER NOT NULL DEFAULT 0,         -- …of which while the word sat on a list (blue / ★ / green)
    confirm_score  REAL,                               -- adaptive model's P(known) once it is fitted (words only)
    seen_by_mode   TEXT,                               -- JSON {on, kw, off, audio, read, listen, unknown}: times seen split by subtitle state (read = the manga reader)
    seen_read      INTEGER NOT NULL DEFAULT 0,         -- …of seen_active, the sightings made in the reader (manga / pages)
    lookups_by_mode TEXT,                              -- JSON {on, kw, off, audio, manga, page, listen, prep, unknown}: popup opens by where the word was met
    first_medium   TEXT,                               -- watch|read|listen: the medium of the first credited sighting
    needs_review   INTEGER NOT NULL DEFAULT 0,         -- conflict → /reconcile queue
    confirm_candidate INTEGER NOT NULL DEFAULT 0,      -- exposures crossed θ → ask the user (not auto-known)
    first_seen TEXT, last_seen TEXT, updated_at TEXT NOT NULL
);

-- Append-only. THE truth. lemmas.status above is a projection of this.
-- The item key ALWAYS lives in `lemma` (word lemma / phrase headword / grammar
-- pattern); `kind` selects which projection table the row feeds (GRAMMAR.md
-- — Schema & idempotency).
CREATE TABLE IF NOT EXISTS evidence (
    id         INTEGER PRIMARY KEY,
    lemma      TEXT NOT NULL, -- the item key: word lemma | phrase headword | grammar pattern
    kind       TEXT NOT NULL DEFAULT 'word', -- word|phrase|grammar
    source     TEXT NOT NULL, -- exposure|tap_known|tap_unknown|tap_interest|mined_card|card_lapse|import
    polarity   INTEGER NOT NULL,-- +1 / -1 / 0(=learning)
    weight     REAL NOT NULL DEFAULT 1.0,
    episode_id TEXT,          -- real column, not JSON: watched-gate + spread query it (P3)
    context    TEXT,          -- JSON: {sentence_idx, known_ratio, other_unknown_count, ...}
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_lemma   ON evidence(lemma);
CREATE INDEX IF NOT EXISTS idx_evidence_episode ON evidence(episode_id);
-- Idempotent /immerse re-runs: at most one exposure row per item per episode
-- (P4). `kind` is part of the key so a word and a grammar pattern sharing a
-- string can't collide. Also caps a talky episode at one exposure — spread
-- does the multi-episode work.
CREATE UNIQUE INDEX IF NOT EXISTS idx_exposure_once ON evidence(kind, lemma, episode_id, source)
    WHERE source = 'exposure';

-- Grammar projection (GRAMMAR.md): the taxonomy spine + promote's cached
-- verdict, keyed by the canonical pattern string (= evidence.lemma for
-- kind='grammar'). Seeded once from ledger/grammar_taxonomy.json
-- (`ledgerctl grammar-seed`); per-episode curation only matches into it or
-- proposes into grammar_proposed — nothing becomes a tracked key silently.
CREATE TABLE IF NOT EXISTS grammar_points (
    pattern TEXT PRIMARY KEY,          -- 〜てしまう (the join key)
    level INTEGER,                     -- JLPT tier 5=N5 … 1=N1; NULL = unplaced (strictest θ)
    gloss TEXT,
    match TEXT,                        -- token matcher spec, JSON (engine/grammar.py); NULL/[] = curate-only
    seq INTEGER,                       -- taxonomy order (matcher tie-break)
    corpus_per_10k REAL,               -- lines per 10k staged sentences the matcher fires on (tools.grammar backfill) — the θ prior
    status TEXT NOT NULL DEFAULT 'unknown',   -- unknown|learning|known
    confidence REAL NOT NULL DEFAULT 0,
    exposure_count INTEGER NOT NULL DEFAULT 0,
    episode_spread INTEGER NOT NULL DEFAULT 0,
    needs_review INTEGER NOT NULL DEFAULT 0,
    confirm_candidate INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT, last_seen TEXT, updated_at TEXT NOT NULL
);

-- Patterns curation met that aren't in the taxonomy (colloquial/dialectal) —
-- the deliberate-growth gate. Approving one (`ledgerctl grammar-approve`)
-- moves it into grammar_points; until then it is NOT a tracked key.
CREATE TABLE IF NOT EXISTS grammar_proposed (
    pattern TEXT PRIMARY KEY,
    example TEXT,                      -- one sentence it was seen in
    gloss TEXT,                        -- the proposer's one-line description
    match TEXT,                        -- the proposer's matcher spec (JSON), copied on approve
    seen INTEGER NOT NULL DEFAULT 1,   -- distinct sightings (bumped on re-propose)
    first_seen TEXT
);

-- Episodes: enables spread, idempotent exposure, and the watched-gate.
-- The metadata columns below are the enjoyment metric's attribution features
-- (DESIGN.md — Taste metadata). Split by how the recommender uses each: scalars
-- it filters/groups/correlates on are real columns; bulky embed-only payload
-- (description, tags[], topics[], view_count) lives in the metadata JSON blob.
CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,      -- stable hash of source
    title TEXT, source TEXT, kind TEXT,       -- youtube|local
    watched INTEGER DEFAULT 0,                 -- gates exposure activation
    rating INTEGER,                            -- latest-rating cache; the truth is taste_events
    rated_at TEXT,                             -- latest rating's timestamp (cache)
    channel TEXT, channel_id TEXT,             -- yt-dlp provenance (strongest taste predictor)
    duration REAL, upload_date TEXT,           -- yt-dlp provenance (YYYYMMDD)
    genre TEXT, format TEXT,                    -- /immerse curation (ytSearch bandit arms)
    difficulty_felt INTEGER,                    -- /immerse subjective difficulty (1–5)
    coverage_pct REAL,                          -- coverage-at-watch: the difficulty confound control
    iplus1_count INTEGER, known_set_size INTEGER,
    metadata TEXT,                              -- JSON: description, tags[], topics[], view_count
    series TEXT, ep_no INTEGER,                 -- tools.series: series slug + episode order (local box sets)
    page_words TEXT,                            -- read episodes (manga / page): JSON {secs, words[], chars[]} per page — reading speed (query_reading)
    processed_at TEXT
);

-- Append-only taste log (DESIGN.md — Taste metadata: "enjoyment is a
-- projection, not a column"; SURVEY.md — the multi-axis post-watch survey).
-- One review = one 'rating' row + one row per graded survey axis + one 'tag'
-- row per chip + optional 'follow'/'note', all sharing review_id. Re-rating
-- appends a NEW batch (drift preserved, nothing overwritten); the enjoyment
-- verdict is computed on read (query_enjoyment) — no materialized cache.
CREATE TABLE IF NOT EXISTS taste_events (
    id         INTEGER PRIMARY KEY,
    episode_id TEXT NOT NULL,
    review_id  TEXT NOT NULL,   -- groups a review act's rows
    kind       TEXT NOT NULL,   -- rating | tag | <survey axis> | follow | note
    value      TEXT NOT NULL,   -- rating/axis: '1'..'5' (rating also 'clear') ·
                                -- tag: slug · follow: block|less|neutral|more · note: text
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_taste_episode ON taste_events(episode_id);

-- Series verdicts (2026-09-20): a box set (tools.series) is rated as a whole,
-- not per episode — one thumbs verdict per series slug, append-only like
-- taste_events (re-rating appends; the current verdict is the latest row).
-- value: '-2' (double thumbs down) · '-1' · '1' · '2' (double thumbs up) · 'clear'.
CREATE TABLE IF NOT EXISTS series_taste (
    id        INTEGER PRIMARY KEY,
    series    TEXT NOT NULL,      -- episodes.series slug
    review_id TEXT NOT NULL,      -- client-minted for outbox replay dedupe
    value     TEXT NOT NULL,
    ts        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_series_taste ON series_taste(series);

-- Per-presenter durable state (SURVEY.md §4). Channels were previously derived
-- from episodes.channel_id with MAX(rating) as their only signal; this table
-- gives them two things that don't belong on a video: a follow intent decoupled
-- from any single video's score, and an accumulated presenter fingerprint.
-- The fingerprint is built INCREMENTALLY at curate time because raw transcripts
-- are purged after watch — the profile is the durable memory, the transcript is
-- ephemeral. Verdicts are NOT stored here (joined from taste_events by
-- channel_id); this is purely the content-derived feature track.
CREATE TABLE IF NOT EXISTS channels (
    channel_id   TEXT PRIMARY KEY,
    channel      TEXT,
    follow_state TEXT,     -- block|less|neutral|more (latest; NULL = never set)
    profile      TEXT,     -- JSON presenter fingerprint (SURVEY.md §4c); NULL until curated
    updated_at   TEXT
);

-- Minted cards: enables graduation/lapse feedback + prevents re-mining.
-- anki_note_id is set when the card is pushed via AnkiConnect (the primary
-- path) and is what lapse polling queries; anki_guid covers the .apkg
-- fallback (genanki stable guid → match on a later resync).
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    lemma TEXT, episode_id TEXT, sentence TEXT,
    anki_guid TEXT,
    anki_note_id INTEGER,
    lapses INTEGER NOT NULL DEFAULT 0,        -- last polled value (P6)
    deleted_at TEXT,                          -- set when lapse-poll finds the note gone
                                              -- from Anki (user deleted a sub-par card);
                                              -- re-opens the lemma for re-mining
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_cards_lemma ON cards(lemma);

-- Frequency prior (P7): show-penetration ranks from japaneseShowGraph.db,
-- Leeds fallback for lemmas absent from the corpus. Loaded by build_freq.py.
CREATE TABLE IF NOT EXISTS freq (
    lemma       TEXT PRIMARY KEY,
    rank        INTEGER NOT NULL,
    penetration INTEGER,          -- distinct shows containing the lemma (NULL for fallback rows)
    source      TEXT NOT NULL     -- show_graph|leeds
);

-- Idempotent tap flushes from the mobile client (MOBILE.md — sync semantics):
-- a re-POST of the same batch_id is a no-op.
-- Fitted models (DESIGN.md — Adaptive confirm model): name → JSON params.
-- 'confirm' is the think-you-know scorer (ledger/confirm_model.py), refit by
-- promote as claims accrue; lemmas.confirm_score is its P(known) projection.
-- What the learner DID, beyond playing and marking (2026-11-29): the raw
-- material for learning what they enjoy without asking them. Append-only.
--   choice   a video was started; data.offered = every ready, unwatched
--            video that was on offer at that moment (what was passed over
--            is the informative half), data.surface = where it was picked
--            data.via = "list" (picked by hand) | "auto" (the player rolled
--            on to it) | "skip" (arrived by skipping the one before)
--   skip     the player's skip button: data.fraction = how far in, data.to
--            = what it moved on to. The clearest "not this" there is
--   removed  a queue row was deleted; data = a snapshot of the episode
--            (title, channel, genre, format, duration, state) and how much
--            of it had been played — so a delete without watching survives
--            the ledger unwind as the negative it is
CREATE TABLE IF NOT EXISTS behavior_events (
    id         TEXT PRIMARY KEY,   -- client-minted (outbox replay dedupe) or server uuid
    kind       TEXT NOT NULL,
    episode_id TEXT NOT NULL,
    ts         TEXT NOT NULL,
    data       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_behavior_episode ON behavior_events(episode_id);
CREATE INDEX IF NOT EXISTS idx_behavior_kind ON behavior_events(kind, ts);

CREATE TABLE IF NOT EXISTS models (
    name       TEXT PRIMARY KEY,
    params     TEXT NOT NULL,
    n_rows     INTEGER NOT NULL,
    trained_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tap_batches (
    batch_id   TEXT PRIMARY KEY,
    episode_id TEXT,
    applied_at TEXT NOT NULL
);

-- Cross-episode non-vocabulary registry (the repair gate's adjudications):
-- names ASR/Sudachi misread as ordinary words (いぶき, ともしげ) and ASR
-- non-words. Every coverage run excludes these keys (matched against token
-- lemma AND surface), so a presenter flagged once never pollutes another
-- episode's unknowns — including the worker's first parse of a new episode.
CREATE TABLE IF NOT EXISTS non_vocab (
    key    TEXT PRIMARY KEY,  -- lemma or surface to exclude
    kind   TEXT NOT NULL,     -- name | nonword
    note   TEXT,              -- who/what it is (the subagent's note)
    origin TEXT,              -- episode_id that first flagged it
    ts     TEXT NOT NULL
);

-- Immersion time log (MOBILE.md — viewing time): one row per playback
-- session the phone recorded. `secs` is wall-clock seconds actually spent
-- playing — a rewound stretch counts again, a pause counts nothing — so the
-- sum is the honest "hours of exposure" number. `reached` vs `duration`
-- says whether the episode was finished. Client-minted ids make the outbox
-- replay-safe; `day` is the DEVICE-local calendar day the time belongs to
-- (the phone decides what "today" is, not the server's clock).
CREATE TABLE IF NOT EXISTS view_sessions (
    id          TEXT PRIMARY KEY,   -- client-minted (replay dedup)
    episode_id  TEXT NOT NULL,
    title       TEXT,               -- snapshot: survives episode deletion
    kind        TEXT NOT NULL,      -- watch (in-app player) | listen (passive service) | read (manga reader)
    day         TEXT NOT NULL,      -- device-local YYYY-MM-DD
    start       TEXT NOT NULL,      -- ISO wall-clock start of the session
    secs        REAL NOT NULL,      -- wall-clock seconds spent playing
    reached     REAL,               -- furthest media position seen (s)
    duration    REAL,               -- media length (s), when the client knew it
    source      TEXT NOT NULL DEFAULT 'app',  -- app (recorded) | manual (typed in) | import (historic sheet)
    modes       TEXT,               -- JSON {on|kw|off|audio: secs}: the sitting's seconds per subtitle state (watch kind)
    played      TEXT,               -- JSON [[from, to], ...] media seconds actually played (a rewind is a second range)
    received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_view_sessions_day ON view_sessions(day);

-- Journal (2026-10-10): free-text entries typed on the phone's Journal tab.
-- Plain text, no structure — the phone is the editor, this is the mirror
-- (and the backup). Client-minted ids; an edit is an upsert on the id that
-- only wins when its updated_at is at least as new as what's stored, so a
-- stale outbox replay can't roll an entry back.
CREATE TABLE IF NOT EXISTS journal (
    id          TEXT PRIMARY KEY,   -- client-minted (replay dedup / upsert key)
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL,      -- ISO, device clock, first keystroke
    updated_at  TEXT NOT NULL,      -- ISO, device clock, last edit
    received_at TEXT NOT NULL,
    -- /journal review (2026-10-11): the entry rewritten the way a native
    -- would say it to a friend, plus plain-English notes on what changed.
    -- reviewed_at set = reviewed, for good (one review per entry — the user
    -- rewrites once after reading it and is done; query journal
    -- --unreviewed lists the rest). reviewed_text is the draft the review
    -- was written for, display only.
    review_text   TEXT,
    review_notes  TEXT,
    reviewed_at   TEXT,
    reviewed_text TEXT
);
CREATE INDEX IF NOT EXISTS idx_journal_created ON journal(created_at);

-- The projection's status changes (2026-09-22): one row each time `promote`
-- moves an item between unknown / learning / known, with the evidence row
-- that tipped it and the medium that evidence was made in (watch / read /
-- listen, or an off-medium channel: list / confirm / import). The evidence
-- log says what happened; this says when the ledger changed its mind.
CREATE TABLE IF NOT EXISTS status_log (
    id            INTEGER PRIMARY KEY,
    lemma         TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'word',
    from_status   TEXT,
    to_status     TEXT NOT NULL,
    cause_source  TEXT,
    cause_episode TEXT,
    cause_medium  TEXT,
    ts            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_status_log_lemma ON status_log(lemma);
CREATE INDEX IF NOT EXISTS idx_status_log_ts    ON status_log(ts);
