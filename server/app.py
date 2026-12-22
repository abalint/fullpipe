"""fullPipe sync server — thin HTTP over the queue + ledgerctl verbs (MOBILE.md).

No new intelligence: routes map 1:1 onto existing functions. Bind to the
Tailscale interface only (config server.host "tailscale" auto-resolves via
`tailscale ip -4`); bearer token as belt-and-suspenders. Never expose publicly.

Run:
    .venv/bin/python -m server.app [--config PATH] [--host H] [--port P] [--no-worker]
"""

import argparse
import json
import contextvars
import shutil
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

from engine import grammar as G  # noqa: E402
from engine.lemma import (  # noqa: E402
    build_phrase_index, is_multi_token, match_phrase_units, phrase_span, tokenize)
from engine.paths import ffprobe_path  # noqa: E402
from ledger import ledgerctl as lc, wordlists  # noqa: E402
from lib_config import load_config  # noqa: E402
from server import jobqueue as q  # noqa: E402
from server.worker import Worker  # noqa: E402
from tools import jmdict  # noqa: E402
from tools import library as lib  # noqa: E402
from tools import series as series_tool
from tools import manga as manga_tool  # noqa: E402
from tools import ambience as ambience_tool  # noqa: E402
from tools import news as news_tool  # noqa: E402
from tools import holdings as holdings_tool  # noqa: E402
from tools import posters as posters_tool  # noqa: E402
from tools import thumbs as thumbs_tool  # noqa: E402
from tools import chat as chat_tool  # noqa: E402
from server import chat as chat_runner_mod  # noqa: E402
from tools.pages import is_page_source  # noqa: E402
from tools._staging import (  # noqa: E402
    downloads_dir, episode_dir, load_coverage, load_transcript, read_json, video_file)
from tools.render import build_prep_data  # noqa: E402


def queue_db_path(cfg):
    return str(Path(cfg["work_dir"]) / "queue.db")


_phrase_index_cache: dict = {}


def tracked_phrase_index(conn):
    """The ledger's phrase headwords as a match index (engine.lemma), rebuilt
    only when the phrase set changes — a mark from the popup creates a new
    phrase row, and the next request sees it."""
    sig = tuple(conn.execute(
        "SELECT COUNT(*), MAX(updated_at), MAX(last_seen) FROM lemmas "
        "WHERE kind = 'phrase'").fetchone())
    if _phrase_index_cache.get("sig") != sig:
        hws = [r[0] for r in conn.execute(
            "SELECT lemma FROM lemmas WHERE kind = 'phrase'")]
        _phrase_index_cache.update(sig=sig, index=build_phrase_index(hws))
    return _phrase_index_cache["index"]


_grammar_index_cache: dict = {}
_grammar_live_cache: dict = {}


def grammar_index(conn):
    """The taxonomy's token matchers as an engine.grammar index, rebuilt
    only when the detectable set changes (a grammar-seed / approve)."""
    sig = tuple(conn.execute(
        "SELECT COUNT(*), MAX(updated_at) FROM grammar_points "
        "WHERE match IS NOT NULL AND match != '' AND match != '[]'").fetchone())
    if _grammar_index_cache.get("sig") != sig:
        _grammar_index_cache.update(
            sig=sig, index=G.build_grammar_index(lc.grammar_match_rows(conn)))
    return _grammar_index_cache["index"]


def episode_grammar(conn, episode_id, coverage):
    """{sentence_idx: [{pattern, start, end}]} — the grammar units on each
    line (GRAMMAR.md, token-anchored units). Stage 1 writes them into
    coverage.json (`grammar` per sentence, `grammar_at` on the doc); a
    sidecar from before the matcher existed gets a live pass here (the
    sentence text re-tokenized, cached per coverage run) so an old episode
    paints the same as a new one. `tools.grammar backfill` makes it
    permanent."""
    if coverage.get("grammar_at"):
        return {s["idx"]: s["grammar"] for s in coverage["sentences"] if s.get("grammar")}
    index = grammar_index(conn)
    key = (episode_id, coverage.get("analyzed_at"), _grammar_index_cache.get("sig"))
    if _grammar_live_cache.get("key") == key:
        return _grammar_live_cache["units"]
    out = {}
    for s in coverage["sentences"]:
        toks = [{"s": t.surface, "l": t.lemma, "p": t.pos, "p2": t.pos2}
                for t in tokenize(s.get("text") or "")]
        if len(toks) != len(s["tokens"]):
            toks = [{"s": t.get("s"), "l": t.get("l")} for t in s["tokens"]]
        units = G.units_as_dicts(G.match_grammar_units(toks, index))
        if units:
            out[s["idx"]] = units
    _grammar_live_cache.update(key=key, units=out)
    return out


def live_phrases(conn, coverage):
    """{sentence_idx: [headword]} — every ledger-tracked phrase on each line,
    matched NOW the way Stage 1 matches them (lemma sequence). coverage.json
    froze the tracked set at prepare time; a phrase the user marked since
    (from the popup's phrase layer — often a compound the dictionary pass
    surfaced) is placed here so it paints on the next open."""
    index = tracked_phrase_index(conn)
    if not index:
        return {}
    out: dict[int, list] = {}
    for s in coverage.get("sentences", []):
        units = match_phrase_units([t.get("l") for t in s["tokens"]], index)
        if units:
            out[s["idx"]] = [u["phrase"] for u in units]
    return out


def episode_phrases(coverage, curate, live=None):
    """{sentence_idx: [{canonical, surface}]} — every multi-word expression on
    each line: the curate pass's emissions (curate.json `phrases`, GRAMMAR.md)
    merged with the already-tracked phrases Stage 1 matched deterministically
    (coverage.json per-sentence `phrases`) and the ledger's tracked phrases
    matched live (`live`, from live_phrases). One entry per canonical per
    line; the curate surface wins when both know the phrase."""
    at: dict[int, list] = {}

    single: dict[str, bool] = {}

    def add(idx, canonical, surface):
        if idx is None or not canonical:
            return
        # the curate pass sometimes emits a one-token headword (万が一) as a
        # phrase; the recorder rejects those and so do we — it's a word, and
        # the word layer already has it (identical popup entries otherwise)
        if canonical not in single:
            single[canonical] = not is_multi_token(canonical)
        if single[canonical]:
            return
        lst = at.setdefault(idx, [])
        for p in lst:
            if p["canonical"] == canonical:
                if surface and not p["surface"]:
                    p["surface"] = surface
                return
        lst.append({"canonical": canonical, "surface": surface or ""})

    for p in curate.get("phrases", []) or []:
        add(p.get("sentence_idx"), p.get("canonical"), p.get("surface", ""))
    for s in coverage.get("sentences", []):
        for u in s.get("phrases") or []:
            add(s.get("idx"), u.get("phrase"), "")
    for idx, hws in (live or {}).items():
        for hw in hws:
            add(idx, hw, "")
    return at


# Connections opened by the request helpers in create_app, closed by its
# middleware. A ContextVar (not a thread-local): the endpoint runs on a
# threadpool thread, and anyio copies the request's context into it.
_request_conns = contextvars.ContextVar("fullpipe_request_conns", default=None)


class _PurgeHandle:
    """What tests join on: set once the episode's ledger unwind has run."""

    def __init__(self):
        self._done = threading.Event()

    def join(self, timeout=None):
        self._done.wait(timeout)


class _Purger:
    """The ONE thread that writes deletes into the ledger. DELETE /jobs only
    removes files and the queue row and hands the episode here; this thread
    records the `removed` behaviour event and unwinds the evidence
    (ledgerctl.purge_episode) — everything waiting at once in one pass, with
    a single projection recompute at the end instead of one per episode.
    Serial by design: concurrent unwinds fought over the write lock and lost
    ("database is locked"), leaving deleted episodes' evidence behind.

    Durable: what is still owed is kept in <work_dir>/pending_purges.json, so
    an unwind that keeps losing the lock to another writer (a curate run, a
    close-out) is retried a minute later instead of dropped, and a restart
    picks up where the last process stopped."""

    RETRY_S = 60

    def __init__(self, cfg):
        import queue as _queue
        self.cfg = cfg
        self.q = _queue.Queue()
        self.handles = {}
        self._thread = None
        self._lock = threading.Lock()
        self._file = Path(cfg["work_dir"]) / "pending_purges.json"
        self._owed = self._load()  # episode_id → behaviour snapshot (or None)
        for ep, behavior in list(self._owed.items()):
            self.submit(ep, behavior, persist=False)

    def _load(self):
        try:
            return json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self):
        with self._lock:
            owed = dict(self._owed)
        try:
            tmp = self._file.with_suffix(".tmp")
            tmp.write_text(json.dumps(owed, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
        except OSError as e:
            print(f"pending purges not saved: {e}", file=sys.stderr)

    def submit(self, ep, behavior=None, persist=True):
        h = self.handles.get(ep) or _PurgeHandle()
        self.handles[ep] = h
        if persist:
            with self._lock:
                self._owed[ep] = behavior
            self._save()
        self.q.put((ep, behavior, h))
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="ledger-purge",
                                                daemon=True)
                self._thread.start()

    def _run(self):
        import queue as _queue
        while True:
            batch = [self.q.get()]
            time.sleep(0.5)  # let a burst of deletes land in the same pass
            while True:
                try:
                    batch.append(self.q.get_nowait())
                except _queue.Empty:
                    break
            seen, uniq = set(), []
            for item in batch:
                if item[0] not in seen:
                    seen.add(item[0])
                    uniq.append(item)
            retry = self._pass(uniq)
            if retry:
                threading.Timer(self.RETRY_S, lambda r=retry: [self.q.put(x) for x in r]).start()

    def _pass(self, batch):
        """Unwind a batch; returns the items that lost the lock (retry later)."""
        conn = lc.open_db(self.cfg["ledger_db"])
        done, retry = [], []
        touched = set()  # the words that lost evidence
        try:
            for item in batch:
                ep, behavior, _ = item
                try:
                    if behavior is not None:
                        lc.record_behavior(conn, "removed", ep, behavior)
                        # recorded: never record it twice on a retry
                        with self._lock:
                            if ep in self._owed:
                                self._owed[ep] = None
                        item = (ep, None, item[2])
                    lc.purge_episode(conn, ep, recompute=False, touched=touched)
                    done.append(item)
                except Exception as e:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    if "locked" in str(e):
                        retry.append(item)
                    else:  # a real error: report it, don't loop on it
                        print(f"ledger purge {ep} failed: {str(e)[:200]}", file=sys.stderr)
                        done.append(item)
            if done:
                try:
                    lc.promote(conn, keys=touched)
                except Exception as e:
                    # the unwinds are committed; the daily full pass heals it
                    print(f"ledger promote after purge failed: {str(e)[:200]}", file=sys.stderr)
        finally:
            try:
                conn.close()
            except Exception:
                pass
        with self._lock:
            for ep, _, _ in done:
                self._owed.pop(ep, None)
        self._save()
        for _, _, h in done:
            h._done.set()
        if retry:
            print(f"ledger purge: {len(retry)} waiting on the lock, retry in "
                  f"{self.RETRY_S}s", file=sys.stderr)
        return retry


class _Projector:
    """Keeps the word rows current with what was watched, off the request
    path. A sitting changes how often its episode's words were met, so those
    words are projected a few seconds after it lands (a burst of checkpoints
    is one pass). Once a day everything is recomputed from the evidence log,
    in its own process so the server stays responsive."""
    DEBOUNCE_S = 5
    FULL_EVERY_S = 24 * 3600

    def __init__(self, cfg, background=True):
        self.cfg, self.background = cfg, background
        self._due, self._wake, self._lock = set(), threading.Event(), threading.Lock()
        if background:
            threading.Thread(target=self._run, name="projector", daemon=True).start()

    def submit(self, episode_id):
        if not episode_id:
            return
        with self._lock:
            self._due.add(episode_id)
        if self.background:
            self._wake.set()
        else:
            self._pass()

    def _pass(self):
        with self._lock:
            due, self._due = self._due, set()
        if not due:
            return
        try:
            conn = lc.open_db(self.cfg["ledger_db"])
            try:
                items = set().union(*(lc.episode_items(conn, ep) for ep in due))
                if items:
                    lc.promote(conn, keys=items)
            finally:
                conn.close()
        except Exception as e:  # locked, mostly: these words go with the next pass
            print(f"projection failed: {str(e)[:200]}", file=sys.stderr)
            with self._lock:
                self._due |= due

    def _full_if_due(self):
        conn = lc.open_db(self.cfg["ledger_db"])
        try:
            row = conn.execute(
                "SELECT value FROM ledger_meta WHERE key = 'full_promote_at'").fetchone()
        finally:
            conn.close()
        if row is None or time.time() - row[0] >= self.FULL_EVERY_S:
            subprocess.run([sys.executable, "-m", "ledger.ledgerctl",
                            "--db", str(self.cfg["ledger_db"]), "promote"],
                           cwd=str(Path(__file__).resolve().parent.parent), stdout=subprocess.DEVNULL, check=False)

    def _run(self):
        while True:
            self._wake.wait(600)
            if self._wake.is_set():
                time.sleep(self.DEBOUNCE_S)
                self._wake.clear()
            self._pass()
            try:
                self._full_if_due()
            except Exception as e:
                print(f"daily projection failed: {str(e)[:200]}", file=sys.stderr)


def create_app(cfg, start_worker=True):
    token = cfg.get("server", {}).get("token", "")

    @asynccontextmanager
    async def lifespan(app):
        worker = None
        if start_worker:
            worker = Worker(cfg, queue_db_path(cfg))
            worker.start()
            # Fill the job list's duration / comprehensibility caches now, off
            # the request path. Cold, the first GET /jobs after a restart
            # ffprobes every staged video — 25 s with ~340 jobs (2026-11-29) —
            # and the phone gives up at 6 s and reports the server offline.
            threading.Thread(target=app.state.warm_job_cache,
                             name="warm-job-cache", daemon=True).start()
            # the Series and Read pages' "in the library" lists
            for held in (app.state.holdings, app.state.manga_held):
                held.get()
            # the Clips feed's cutter (tools.clips): cut what can be cut now,
            # then again every 15 min or when a watch sitting lands
            if cfg.get("clips", {}).get("enabled", True):
                threading.Thread(target=app.state.clip_loop,
                                 name="clip-sweep", daemon=True).start()
            # the night run's clock (server.nightly): tools/nightly.sh once a
            # day — a running server is all the night needs
            from server import nightly
            if nightly.settings(cfg)["enabled"]:
                threading.Thread(target=nightly.loop, args=(cfg,),
                                 name="nightly-clock", daemon=True).start()
            # the AI chat's runner (server.chat): each turn the phone posts
            # goes to a headless Claude Code session
            if chat_runner_mod.settings(cfg)["enabled"]:
                app.state.chat.start()
        yield
        if worker:
            worker.stop()

    app = FastAPI(title="fullPipe sync server", lifespan=lifespan)
    projector = app.state.projector = _Projector(cfg, background=start_worker)
    # The Capacitor webview is a different origin (https://localhost); the
    # tailnet + token are the actual access control, so CORS can be open.
    app.add_middleware(CORSMiddleware, allow_origins=["*"],
                       allow_methods=["*"], allow_headers=["*"])

    def auth(request: Request):
        if token and request.headers.get("Authorization") != f"Bearer {token}":
            raise HTTPException(401, "bad or missing bearer token")

    # Per-request connections: SQLite handles are thread-bound and FastAPI's
    # sync endpoints run on a threadpool. Opening is cheap (idempotent schema).
    # Every handle opened through these helpers is closed when the request
    # ends (middleware below) — a handler that raised mid-write used to leave
    # its connection, and the uncommitted transaction's write lock, alive
    # until garbage collection, and every later write (deletes, viewtime)
    # failed with "database is locked" until the server was restarted.
    def _track(conn):
        conns = _request_conns.get()
        if conns is not None:
            conns.append(conn)
        return conn

    # check_same_thread=False: opened on the endpoint's threadpool thread,
    # closed by the middleware on the event loop. Never shared between
    # requests, so there is no concurrent use of one handle.
    def queue_conn():
        return _track(q.open_queue(queue_db_path(cfg), check_same_thread=False))

    def ledger_conn():
        return _track(lc.open_db(cfg["ledger_db"], check_same_thread=False))

    @app.middleware("http")
    async def close_request_conns(request: Request, call_next):
        conns = []
        token = _request_conns.set(conns)
        try:
            return await call_next(request)
        finally:
            _request_conns.reset(token)
            for conn in conns:
                try:
                    conn.close()  # rolls back anything left uncommitted
                except Exception:
                    pass

    def get_job_or_404(id_):
        job = q.get_job(queue_conn(), id_)
        if not job:
            raise HTTPException(404, f"no such job: {id_}")
        return job

    # --- health (unauthenticated liveness for the client's reachability check)

    @app.get("/health")
    def health():
        return {"ok": True}

    # --- the night run (server.nightly: the clock that starts tools/nightly.sh)

    @app.get("/nightly", dependencies=[Depends(auth)])
    def get_nightly():
        """`{enabled, at, running, due, next, last}` — `last` is the
        launcher log's last line."""
        from server import nightly
        return nightly.status(cfg)

    @app.post("/nightly/run", dependencies=[Depends(auth)])
    def post_nightly_run():
        """Start the night run now (a second run on a day that already has
        an edition is a short top-up — the skill decides). 409 while one is
        going."""
        from server import nightly
        if not nightly.launch(cfg):
            raise HTTPException(409, "a night run is already going")
        return nightly.status(cfg)

    # --- queue -----------------------------------------------------------------

    @app.post("/jobs", status_code=201, dependencies=[Depends(auth)])
    def post_job(body: dict):
        source = (body.get("source") or "").strip()
        if not source:
            raise HTTPException(422, "missing source")
        if is_page_source(source):
            # the standalone thread reader is gone (2026-11-29): 5ch reaches
            # the phone through the news view
            raise HTTPException(422, "5ch threads are not queued any more — they come through the news")
        job, created = q.enqueue(queue_conn(), source)
        return {**job, "created": created}

    def _verdicts():
        """episode_id → enjoyment verdict (rating + tags) from the taste log."""
        return lc.query_enjoyment(ledger_conn())

    def _taste(verdict):
        # Survey axes + follow ride back so the app can pre-fill a re-review
        # (SURVEY.md). rating/tags stay top-level for the existing contract.
        if not verdict:
            return {"rating": None, "tags": [], "axes": {}, "follow": None}
        return {"rating": verdict["rating"], "tags": verdict["tags"],
                "axes": verdict.get("axes", {}), "follow": verdict.get("follow")}

    durations = {}  # episode_id → seconds; staged artifacts never change in place
    comps = {}  # episode_id → token_comprehensibility; same never-changes contract
    freq_cache = {}  # lemma → corpus rank, for /transcript highlight tiers

    def _duration(episode_id):
        """Runtime in seconds: ffprobe the staged video, else the transcript's
        last timestamp. None until Stage 1 has produced either; misses are not
        cached so the value appears as soon as the artifacts do."""
        if episode_id in durations:
            return durations[episode_id]
        dur = None
        video = video_file(cfg, episode_id)
        if video is not None:
            try:
                out = subprocess.run(
                    [ffprobe_path(), "-v", "error", "-show_entries",
                     "format=duration", "-of", "csv=p=0", str(video)],
                    capture_output=True, text=True, check=True)
                dur = float(out.stdout.strip())
            except Exception:
                dur = None
        if dur is None:
            try:
                sentences = load_transcript(cfg, episode_id).get("sentences") or []
                if sentences:
                    dur = sentences[-1]["end"]
            except FileNotFoundError:
                pass
        if dur is not None:
            durations[episode_id] = dur
        return dur

    def _comprehensibility(episode_id):
        """Coverage's token_comprehensibility (0..1) so the queue can show and
        sort by difficulty. None until Stage 1 has written coverage.json;
        misses are not cached so the value appears once the artifact does."""
        if episode_id in comps:
            return comps[episode_id]
        try:
            val = load_coverage(cfg, episode_id).get("stats", {}).get(
                "token_comprehensibility")
        except FileNotFoundError:
            return None
        if val is not None:
            comps[episode_id] = val
        return val

    # Durations and comprehensibility never change once staged, so they are
    # kept on disk between restarts: a restart then answers its first
    # GET /jobs from the file instead of ffprobing ~340 videos (many of them
    # over the network share) while the phone's 6 s timeout runs out.
    job_cache_path = Path(cfg["work_dir"]).expanduser() / "job_cache.json"
    try:
        _saved = json.loads(job_cache_path.read_text(encoding="utf-8"))
        durations.update(_saved.get("durations") or {})
        comps.update(_saved.get("comps") or {})
    except (OSError, ValueError):
        pass

    def _warm_job_cache():
        """Look up every job's duration and comprehensibility once (startup,
        background, several at a time) so no phone request has to, then
        save the cache for the next restart."""
        from concurrent.futures import ThreadPoolExecutor
        try:
            conn = q.open_queue(queue_db_path(cfg))
            try:
                ids = [j["episode_id"] for j in q.list_jobs(conn)]
            finally:
                conn.close()
            live = set(ids)
            for stale in [k for k in list(durations) if k not in live]:
                durations.pop(stale, None)
            for stale in [k for k in list(comps) if k not in live]:
                comps.pop(stale, None)

            def one(ep):
                _duration(ep)
                _comprehensibility(ep)

            with ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(one, ids))
            job_cache_path.write_text(
                json.dumps({"durations": durations, "comps": comps}), encoding="utf-8")
        except Exception as e:  # a cold cache is slow, not broken
            print(f"job cache warm-up failed: {str(e)[:200]}", file=sys.stderr)

    app.state.warm_job_cache = _warm_job_cache

    def _meta():
        """episode_id → {genre, format, channel} from the ledger's episode row:
        genre/format are /immerse's curation labels (English, categorical —
        the queue's genre chip + filter), channel is yt-dlp provenance."""
        return {r["id"]: {"genre": r["genre"], "format": r["format"],
                          "channel": r["channel"]}
                for r in ledger_conn().execute(
                    "SELECT id, genre, format, channel FROM episodes")}

    def _series_verdicts():
        """series slug → thumbs verdict (ledgerctl.query_series_ratings)."""
        return lc.query_series_ratings(ledger_conn())

    def _annotate(job, verdict, meta=None, series_verdicts=None):
        # A box-set episode also carries its series' whole-set thumbs
        # verdict (2026-09-20) so the phone's series header can show it,
        # offline too, off the cached /jobs snapshot.
        # A manga's verdict is its own ("manga:<slug>"): the show of the same
        # name is a different thing to like.
        rated_as = f"manga:{job['series']}" if job.get("kind") == "manga" else job.get("series")
        sv = (series_verdicts or {}).get(rated_as) if job.get("series") else None
        return {**job, **_taste(verdict),
                "series_rating": sv["rating"] if sv else None,
                "genre": (meta or {}).get("genre"),
                "format": (meta or {}).get("format"),
                "channel": (meta or {}).get("channel"),
                "duration": _duration(job["episode_id"]),
                "comprehensibility": _comprehensibility(job["episode_id"])}

    @app.get("/jobs", dependencies=[Depends(auth)])
    def get_jobs():
        verdicts = _verdicts()
        meta = _meta()
        sv = _series_verdicts()
        return [_annotate(j, verdicts.get(j["episode_id"]), meta.get(j["episode_id"]), sv)
                for j in q.list_jobs(queue_conn())]

    @app.get("/jobs/{id_}", dependencies=[Depends(auth)])
    def get_job(id_: str):
        job = get_job_or_404(id_)
        return _annotate(job, lc.query_enjoyment(ledger_conn(), job["episode_id"]),
                         _meta().get(job["episode_id"]),
                         _series_verdicts() if job.get("series") else None)

    @app.post("/jobs/{id_}/curate", dependencies=[Depends(auth)])
    def post_curate(id_: str):
        """Mark the deliberate Stage-2 step as underway. The live curate is
        /immerse on the PC (intelligence stays in skills); the worker flips
        the job to `staged` when its artifacts appear."""
        job = get_job_or_404(id_)
        if job["state"] not in ("prepared", "curating"):
            raise HTTPException(409, f"job is {job['state']}, not prepared")
        conn = queue_conn()
        q.set_state(conn, job["id"], "curating",
                    episode_id=job["episode_id"], title=job.get("title"))
        return q.get_job(conn, job["id"])

    @app.post("/jobs/{id_}/retry", dependencies=[Depends(auth)])
    def post_retry(id_: str):
        """Re-queue a failed Stage-1 job — the phone's Retry button. The worker
        picks it up on its next poll (acquire is idempotent). Only `failed`
        jobs are retryable this way; a stranded in-flight job is reclaimed
        automatically at server startup (jobqueue.reap_stale)."""
        job = get_job_or_404(id_)
        updated = q.retry_job(queue_conn(), job["id"])
        if updated is None:
            raise HTTPException(
                409, f"job is {job['state']}, not failed — nothing to retry")
        return updated

    @app.post("/jobs/{id_}/passive", dependencies=[Depends(auth)])
    def post_passive(id_: str, body: dict):
        """Move a watched episode into (or back out of) the passive-listening
        collection. Shelving only — state, artifacts and ledger are untouched;
        the flag just decides which phone list shows the row."""
        job = get_job_or_404(id_)
        passive = bool(body.get("passive", True))
        # `pushing` counts: the phone's passive button marks watched and
        # shelves in one go, and the close-out thread may still be running
        if passive and job["state"] not in POST_WATCH_STATES:
            raise HTTPException(
                409, f"job is {job['state']} — only watched episodes go passive")
        conn = queue_conn()
        q.set_passive(conn, job["id"], passive)
        return q.get_job(conn, job["id"])

    def _delete_one(id_, force=False):
        """Remove a job and all its artifacts: episode dir (video, transcript,
        coverage, prep, clips), the cached source download, the queue row, and
        — unless the episode was fully pipelined (watched) — its ledger
        footprint. Watched episodes retain their lemma evidence and Anki
        cards; only the files and the queue row go.

        Series episodes (tools.series) are refused without force: the
        phone's swipe-delete on them is local-only (free the phone, keep the
        PC's derived data for a rewatch); a real removal is the PC-side
        `tools.series remove`.

        Only reads and file removal happen here. Every ledger WRITE (the
        `removed` behaviour event, the unwind) goes to the one purge worker:
        a ledger write on the request path waits out any unwind in progress
        (the projection recompute holds the write lock 6–7 s), and the phone
        cuts every call at 6 s — deleting two rows in a row used to time out,
        and parallel per-delete unwind threads failed with "database is
        locked", leaving the deleted episodes' evidence behind."""
        job = get_job_or_404(id_)
        if job.get("series") and not force:
            raise HTTPException(
                409, "series episode — remove the video from the phone only; "
                     "delete the series on the PC (tools.series remove)")
        if job["state"] in q.STAGE1_STATES:
            raise HTTPException(
                409, f"job is {job['state']} — let Stage 1 finish or fail first")
        if job["state"] == "pushing":
            raise HTTPException(
                409, "cards are being pushed to Anki — wait for the close-out to finish")
        ep = job["episode_id"]
        # a delete is behaviour worth keeping: note what this was and how far
        # it got BEFORE the unwind erases an unwatched episode's row (a read —
        # WAL readers never wait on the writer)
        behavior = None
        try:
            behavior = {**lc.episode_snapshot(ledger_conn(), ep),
                        "state": job["state"], "light": bool(job.get("light")),
                        "job_title": job.get("title")}
        except Exception as e:  # never block a delete on bookkeeping
            print(f"behaviour snapshot (removed {ep}) failed: {str(e)[:200]}", file=sys.stderr)
        files_removed = 0
        d = episode_dir(cfg, ep)
        if d.exists():
            files_removed += sum(1 for p in d.rglob("*") if p.is_file())
            shutil.rmtree(d, ignore_errors=True)
        # cached source download (yt_<vid> → downloads/<vid>.*). Local-file
        # sources are the user's own files — never touched.
        if ep.startswith("yt_"):
            for p in downloads_dir(cfg).glob(f"{ep[3:]}.*"):
                p.unlink(missing_ok=True)
                files_removed += 1
        q.delete_job(queue_conn(), job["id"])
        durations.pop(ep, None)
        comps.pop(ep, None)
        purger.submit(ep, behavior)
        return {"deleted": job["id"], "episode_id": ep,
                "files_removed": files_removed, "ledger": "pending"}

    @app.delete("/jobs/{id_}", dependencies=[Depends(auth)])
    def delete_job(id_: str, force: bool = False):
        return _delete_one(id_, force)

    @app.post("/jobs/delete", dependencies=[Depends(auth)])
    def delete_jobs(body: dict):
        """Delete several jobs in one call (the phone's multi-select).
        {"ids": [...], "force": false} → {"results": [{id, ok, status,
        detail}]}. One row's refusal never stops the rest; a row already gone
        (404) counts as done. The ledger unwinds for the whole batch run
        together after the answer, with one projection recompute."""
        ids = body.get("ids") or []
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise HTTPException(400, "ids must be a list of job ids")
        force = bool(body.get("force"))
        results = []
        for id_ in ids:
            try:
                r = _delete_one(id_, force)
                results.append({"id": id_, "ok": True, "status": 200,
                                "files_removed": r["files_removed"]})
            except HTTPException as e:
                results.append({"id": id_, "ok": e.status_code == 404,
                                "status": e.status_code, "detail": e.detail})
        return {"results": results}

    purger = _Purger(cfg)
    app.state.purger = purger
    app.state.purges = purger.handles  # episode_id → handle with .join(); tests wait on it

    # --- staged artifacts --------------------------------------------------------

    @app.get("/prep/{episode_id}", dependencies=[Depends(auth)])
    def get_prep(episode_id: str):
        try:
            transcript = load_transcript(cfg, episode_id)
            coverage = load_coverage(cfg, episode_id)
        except FileNotFoundError as e:
            raise _artifacts_missing(episode_id, e)
        curate_path = episode_dir(cfg, episode_id) / "curate.json"
        curate = read_json(curate_path) if curate_path.exists() else None
        return build_prep_data(transcript, coverage, curate)

    @app.get("/frontpage", dependencies=[Depends(auth)])
    def get_frontpage(date: str | None = None):
        """The newsroom's edition for a day (default: the latest built) —
        NEWSROOM.md. `status` is the nightly run's own line (built / failed /
        waiting); each item carries `read` from the ledger's finished marker;
        `dates` lists every edition on disk, newest first, for paging back.
        An install with no edition yet answers an empty one, not a 404."""
        try:
            day = date or news_tool.latest_edition_date(cfg)
            edition = (news_tool.load_edition(cfg, day) if day
                       else {"date": None, "status": None, "items": []})
        except news_tool.ArticleError as e:
            raise HTTPException(422, str(e))
        ids = [it["id"] for it in edition["items"]]
        read = set()
        if ids:
            marks = ",".join("?" * len(ids))
            read = {r[0] for r in ledger_conn().execute(
                f"SELECT id FROM episodes WHERE watched = 1 AND id IN ({marks})", ids)}
        d = news_tool.editions_dir(cfg)
        dates = sorted((p.stem for p in d.glob("*.json")), reverse=True) if d.exists() else []
        # pictures for the phone's feed (tools.thumbs): found in the background,
        # `image` says what is known so far (true · false · null = not looked)
        if start_worker:  # not under test: this reads the stories' source pages
            thumbs_tool.warm(cfg, ids)
        return {**edition,
                "items": [{**it, "read": it["id"] in read,
                           "image": thumbs_tool.state(cfg, it["id"])}
                          for it in edition["items"]],
                "dates": dates}

    @app.get("/thumb/{episode_id}")
    def get_thumb(episode_id: str, request: Request, t: str | None = None):
        """A front-page item's picture (tools.thumbs), a small JPEG. 404 until
        one has been found — GET /frontpage starts the looking."""
        media_auth(request, t)
        if not news_tool.is_news_id(episode_id):
            raise HTTPException(404, f"no picture for {episode_id}")
        path = thumbs_tool.thumb_path(cfg, episode_id)
        if not path.is_file():
            raise HTTPException(404, f"no picture for {episode_id}")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/news/{episode_id}", dependencies=[Depends(auth)])
    def get_news(episode_id: str):
        """One front-page item's reader structure (tools.news): blocks
        (headline · summary · note · body · reaction) as runs of sentence
        idxs into /transcript, plus its sources and origin."""
        path = episode_dir(cfg, episode_id) / "news.json"
        if not news_tool.is_news_id(episode_id) or not path.exists():
            raise HTTPException(404, f"no staged news item for {episode_id}")
        return read_json(path)

    @app.post("/news/{episode_id}/dismiss", dependencies=[Depends(auth)])
    def post_news_dismiss(episode_id: str, body: dict | None = None):
        """Swipe an item off the front page: `{dismissed: true|false}`
        (default true). Sets a flag on its edition row — files and ledger
        untouched, reversible, idempotent. Rides back on GET /frontpage."""
        try:
            return news_tool.set_dismissed(
                cfg, episode_id, bool((body or {}).get("dismissed", True)))
        except KeyError:
            raise HTTPException(404, f"no edition lists {episode_id}")

    manga_held = app.state.manga_held = holdings_tool.manga(cfg)

    @app.get("/manga/library", dependencies=[Depends(auth)])
    def get_manga_library(refresh: bool = False):
        """The manga root on the media server: series folders with their
        volumes, each with its queue state if ingested, and the slug the
        series was ingested under. The walk is kept (tools.holdings) and
        renewed in the background; `scanning` says one is running."""
        entries, scanning = manga_held.get(refresh)
        states = {job["episode_id"]: job["state"] for job in q.list_jobs(queue_conn())
                  if job["kind"] == "manga"}
        manifests = manga_tool.list_manga(cfg)
        out = []
        for e in entries:
            ingested, assembled = manga_tool.ingested_slug(cfg, e, manifests)
            slug = ingested or e["slug"]
            vols = [] if assembled else [
                {"vol_no": v["vol_no"], "label": v["label"], "pages": v["pages"],
                 "id": manga_tool.episode_id_for(slug, v["vol_no"]),
                 "state": states.get(manga_tool.episode_id_for(slug, v["vol_no"]))}
                for v in e["volumes"]]
            out.append({"name": e["name"], "slug": slug, "ingested": ingested is not None,
                        "remote_dir": e["remote_dir"], "volumes": vols})
        return {"root": manga_tool.manga_cfg(cfg)["remote_root"], "scanning": scanning,
                "series": out}

    @app.get("/manga/cover/{slug}")
    def get_manga_cover(slug: str, request: Request, t: str | None = None):
        """A manga's cover (tools.posters), ingested or only in the library:
        its first volume's first page, small. 404 while it cannot be read."""
        media_auth(request, t)
        path = posters_tool.manga_cover(cfg, slug, lambda: manga_held.get()[0])
        if path is None:
            raise HTTPException(404, f"no cover for {slug}")
        return FileResponse(path, media_type="image/jpeg")

    @app.post("/manga/ingest", dependencies=[Depends(auth)])
    def post_manga_ingest(body: dict):
        """Queue volumes of one series folder on the media server: {remote_dir,
        volumes?: [n, …], title?, slug?}. Writes the manifest and enqueues one
        job per volume (tools.manga ingest); the worker then copies the pages
        off the mount, boxes them on the PC and runs coverage. The volumes come
        from the kept library walk when it has the folder."""
        remote_dir = (body or {}).get("remote_dir")
        if not remote_dir:
            raise HTTPException(422, "missing remote_dir")
        vols = body.get("volumes")
        spec = ",".join(str(int(v)) for v in vols) if vols else None
        try:
            held = next((e for e in manga_held.get()[0] if e["remote_dir"] == remote_dir), None)
            slug = body.get("slug") or (manga_tool.ingested_slug(cfg, held)[0] if held else None)
            summary = manga_tool.ingest(cfg, remote_dir, slug=slug,
                                        title=body.get("title"), volumes=spec,
                                        found=held["volumes"] if held else None,
                                        log=lambda m: None)
        except (RuntimeError, ValueError) as e:
            raise HTTPException(422, str(e))
        return summary

    @app.get("/manga/{episode_id}", dependencies=[Depends(auth)])
    def get_manga(episode_id: str):
        """The reader structure for a manga volume (tools.manga): per page
        file/size + text blocks (box, vertical, font size, per-line char
        counts) as runs of sentence idxs into /transcript. The page images
        are /manga/{id}/page/{file}."""
        path = episode_dir(cfg, episode_id) / "manga.json"
        if not path.exists():
            raise HTTPException(404, f"no staged manga volume for {episode_id}")
        return read_json(path)

    @app.get("/game/{episode_id}", dependencies=[Depends(auth)])
    def get_game(episode_id: str):
        """One scene script of a visual novel (tools.game): per page its
        messages (the engine's ids) and which characters belong to which
        sentence of /transcript — how the phone goes from a character on the
        game's screen to a word."""
        path = episode_dir(cfg, episode_id) / "game.json"
        if q.job_kind(episode_id) != "game" or not path.exists():
            raise HTTPException(404, f"no game script for {episode_id}")
        return read_json(path)

    @app.get("/manga/{episode_id}/page/{name}")
    def get_manga_page(episode_id: str, name: str, request: Request,
                       t: str | None = None):
        """One page scan (media auth: header or ?t=, like /video)."""
        media_auth(request, t)
        if "/" in name or "\\" in name or name.startswith("."):
            raise HTTPException(404, "bad page name")
        path = episode_dir(cfg, episode_id) / "pages" / name
        if not path.exists():
            raise HTTPException(404, f"no page {name} for {episode_id}")
        return FileResponse(path)

    @app.get("/manga/{episode_id}/voice", dependencies=[Depends(auth)])
    def get_manga_voice(episode_id: str):
        """The volume's voice track index (tools.manga_voice): one entry per
        rendered bubble clip with its sentence idxs, speaker and duration.
        404 while the volume has no voice track — the phone treats that as
        "no audio", not an error. Clips are /manga/{id}/voice/{file}."""
        path = episode_dir(cfg, episode_id) / "voice" / "index.json"
        if not path.exists():
            raise HTTPException(404, f"no voice track for {episode_id}")
        return read_json(path)

    @app.get("/manga/{episode_id}/voice/{name}")
    def get_manga_voice_clip(episode_id: str, name: str, request: Request,
                             t: str | None = None):
        """One bubble clip (media auth: header or ?t=, like the pages)."""
        media_auth(request, t)
        if "/" in name or "\\" in name or name.startswith("."):
            raise HTTPException(404, "bad clip name")
        path = episode_dir(cfg, episode_id) / "voice" / "clips" / name
        if not path.exists():
            raise HTTPException(404, f"no clip {name} for {episode_id}")
        return FileResponse(path, media_type="audio/mpeg")

    @app.get("/ambience", dependencies=[Depends(auth)])
    def get_ambience():
        """The background-sound catalog (tools.ambience): looping sounds
        (rain, waves, noise…) and mood music playlists, each entry with its
        relative file path, duration and size. An empty catalog (nothing
        built yet) is a normal answer, not a 404 — the phone shows the
        panel with nothing to play."""
        return ambience_tool.load_catalog(cfg)

    def _ambience_file(rel: Path):
        root = ambience_tool.ambience_root(cfg)
        path = root / rel
        if not path.exists():
            raise HTTPException(404, f"no ambience file {rel}")
        return FileResponse(path, media_type="audio/ogg")

    def _safe_name(name: str):
        if "/" in name or "\\" in name or name.startswith("."):
            raise HTTPException(404, "bad file name")
        return name

    @app.get("/ambience/sounds/{name}")
    def get_ambience_sound(name: str, request: Request, t: str | None = None):
        """One loop (media auth: header or ?t=, like the clips). Opus in
        Ogg — the phone's player loops it gaplessly."""
        media_auth(request, t)
        return _ambience_file(Path("sounds") / _safe_name(name))

    @app.get("/ambience/music/{mood}/{name}")
    def get_ambience_track(mood: str, name: str, request: Request, t: str | None = None):
        """One music track of a mood (media auth)."""
        media_auth(request, t)
        return _ambience_file(Path("music") / _safe_name(mood) / _safe_name(name))

    @app.get("/transcript/{episode_id}", dependencies=[Depends(auth)])
    def get_transcript(episode_id: str):
        """Full tokenized sentence track for the in-app player's subtitle
        overlay: every sentence with timing + prep-shaped tokens (/prep ships
        only the i+1/reinforcement subset). Available from `prepared`, same
        as the video.

        Enriched for the player's highlight tiers: each sentence carries its
        coverage classification (`cls` — i_plus_1/reinforcement/... ), each
        token the corpus freq rank (`f`, absent = not in the corpus), and the
        doc the ranked candidate lemmas (`candidates`, coverage order = the
        episode's high-value words), plus the two standing ledger lists that
        appear here, so the player highlights them wherever they surface:
        `interest` — the "want to learn" lemmas (persist across shows until
        known) — and `confirm` — the "we think you know this" queue awaiting
        a yes/no (GET /confirm).

        Each sentence carries its `grammar` units — the taxonomy patterns
        the token matcher found on the line (GRAMMAR.md, token-anchored
        units: `{pattern, start, end, status}`, span over the attachment's
        tokens, ledger status snapshot) merged with the curate pass's line
        notes (`note` = form_note; a curate-tagged pattern the matcher did
        not place rides along without a span, proposals flagged) — so the
        player paints each unit and the popup opens a grammar layer with
        its own mark from any token inside it; top-level `grammar_points`
        carries gloss + level for every pattern present. Curated sentences
        additionally carry `phrases` (canonical + surface + token span +
        ledger status — the curate pass's emissions merged with the tracked
        phrases Stage 1 detected), so the player paints each phrase as one
        unit and the popup gives it its own mark."""
        try:
            coverage = load_coverage(cfg, episode_id)
        except FileNotFoundError as e:
            raise _artifacts_missing(episode_id, e)
        curate_path = episode_dir(cfg, episode_id) / "curate.json"
        curate = read_json(curate_path) if curate_path.exists() else {}
        notes_at: dict[int, list] = {}
        for g in curate.get("grammar", []):
            idx, pattern = g.get("sentence_idx"), g.get("pattern")
            if idx is None or not (pattern or g.get("proposed_pattern")):
                continue
            note = {"pattern": pattern or g["proposed_pattern"],
                    "note": g.get("form_note") or g.get("gloss") or ""}
            if not pattern:
                note["proposed"] = True
            notes_at.setdefault(idx, []).append(note)
        # the curate pass's whole-line glosses (manga pass `lines`: what a
        # hard or slangy bubble means, plain English) — the popup's foot
        line_gloss = {}
        read_lines = episode_dir(cfg, episode_id) / "read" / "lines.json"
        if read_lines.exists():  # the AI read's bubble meanings (tools.manga)
            for ln in read_json(read_lines).get("lines", []):
                if isinstance(ln.get("idx"), int) and ln.get("gloss"):
                    line_gloss[ln["idx"]] = ln["gloss"]
        for ln in curate.get("lines", []):  # the curate pass overrides
            idx, gloss = ln.get("idx"), (ln.get("gloss") or "").strip()
            if isinstance(idx, int) and gloss:
                line_gloss[idx] = gloss
        units_at = episode_grammar(ledger_conn(), episode_id, coverage)
        grammar_at: dict[int, list] = {}
        for idx in set(units_at) | set(notes_at):
            entries = [dict(u) for u in units_at.get(idx, [])]
            by_pattern = {e["pattern"]: e for e in entries}
            for n in notes_at.get(idx, []):
                hit = by_pattern.get(n["pattern"])
                if hit is not None:
                    if n["note"]:
                        hit["note"] = n["note"]
                else:
                    entries.append(n)  # curate-only: no span, still a line note
            grammar_at[idx] = entries
        patterns_here = {e["pattern"] for es in grammar_at.values() for e in es}
        gstatus = lc.grammar_statuses(ledger_conn(), patterns_here)
        for es in grammar_at.values():
            for e in es:
                if "start" in e:
                    e["status"] = gstatus.get(e["pattern"], "unknown")
        phrases_at = episode_phrases(
            coverage, curate, live_phrases(ledger_conn(), coverage))
        statuses = lc.phrase_statuses(
            ledger_conn(), {p["canonical"] for ps in phrases_at.values() for p in ps})
        interest = lc.active_interest(ledger_conn())
        confirm = lc.confirm_words(ledger_conn())
        should = lc.should_know(ledger_conn(), cfg.get("should_know_window", 100))
        here = {t.get("l") for s in coverage["sentences"] for t in s["tokens"]}
        # ~300k rows, ~0.5s to load — cache it; freq only changes when
        # build_freq reruns (offline, rare), which warrants a server restart
        if not freq_cache:
            freq_cache.update(
                ledger_conn().execute("SELECT lemma, rank FROM freq").fetchall())
        freq = freq_cache

        def tok(t):
            rank = freq.get(t.get("l"))
            return {**t, "f": rank} if rank is not None else t

        def sent(s):
            d = {"idx": s["idx"], "start": s["start"],
                 "end": s["end"], "cls": s.get("classification"),
                 "tokens": [tok(t) for t in s["tokens"]]}
            if s["idx"] in grammar_at:
                d["grammar"] = grammar_at[s["idx"]]
            if s["idx"] in line_gloss:
                d["gloss"] = line_gloss[s["idx"]]
            if s["idx"] in phrases_at:
                # each phrase as one unit: its token span (so the player
                # paints 血が騒いだ as a whole and the popup opens a phrase
                # layer from any token in it) + the ledger status snapshot
                d["phrases"] = []
                for p in phrases_at[s["idx"]]:
                    entry = {**p, "status": statuses.get(p["canonical"], "unknown")}
                    span = phrase_span(s["tokens"], p["canonical"], p.get("surface"))
                    if span and span[1] - span[0] < 2:
                        continue  # landed on a single token: a word, not a unit
                    if span:
                        entry["start"], entry["end"] = span
                    d["phrases"].append(entry)
            return d

        return {"episode_id": episode_id,
                # curated: the curate pass has run, so grammar/phrases (and the
                # curate-authored defs in /definitions) are as good as they
                # get — the app uses this to stop refreshing its sidecars
                "curated": bool(curate),
                # gloss + JLPT tier for every grammar pattern on any line —
                # the popup's grammar layer reads these (GRAMMAR.md)
                "grammar_points": lc.grammar_glosses(ledger_conn(), patterns_here),
                "candidates": [c["lemma"] for c in coverage.get("candidates", [])],
                "interest": sorted(interest & here),
                "confirm": sorted(confirm & here),
                # "you should know this": the most frequent unknowns (green)
                "should_know": [l for l in should if l in here],
                "sentences": [sent(s) for s in coverage["sentences"]]}

    @app.get("/words", dependencies=[Depends(auth)])
    def get_words(rev: int | None = None):
        """The list every word is on — the phone's one source for colouring
        (ledger/wordlists.py): `{rev, words, phrases, grammar}`, each
        `{item: known|confirm|interest|should_know}`; an item that is absent
        is unknown. Not per episode: a word is on one list everywhere. With
        `rev` = the copy the phone holds and nothing moved since, just
        `{rev, same: true}`."""
        conn = ledger_conn()
        if rev is not None and rev == wordlists.rev(conn):
            return {"rev": rev, "same": True}
        return wordlists.snapshot(conn)

    @app.get("/episodes/{episode_id}/paint", dependencies=[Depends(auth)])
    def get_paint(episode_id: str):
        """Live paint state for one episode/page — the ledger lists the app
        overlays on its cached sidecars, so highlighting tracks the ledger
        *now* rather than the moment coverage ran (token `k`) or the phone
        pulled the transcript (`confirm`/`interest`). Narrowed to this
        episode's lemmas / curated grammar patterns, so it's tiny.
        `known` is additive (words that have become known); `confirm` /
        `interest` replace the sidecar's lists. The grammar axis
        (`grammar_known` / `grammar_confirm` / `grammar_interest` /
        `grammar_unknown`) is narrowed to the patterns the matcher found in
        this episode plus the curate pass's tags, so each painted unit
        tracks the ledger the way a word does (GRAMMAR.md)."""
        try:
            coverage = load_coverage(cfg, episode_id)
        except FileNotFoundError as e:
            raise _artifacts_missing(episode_id, e)
        here = {t.get("l") for s in coverage["sentences"] for t in s["tokens"]} - {None}
        curate_path = episode_dir(cfg, episode_id) / "curate.json"
        curate = read_json(curate_path) if curate_path.exists() else {}
        patterns = {g.get("pattern") or g.get("proposed_pattern")
                    for g in curate.get("grammar", [])} - {None}
        conn = ledger_conn()
        patterns |= {u["pattern"] for us in episode_grammar(conn, episode_id, coverage).values()
                     for u in us}
        glists = lc.grammar_lists(conn)
        phrases = {p["canonical"] for ps in episode_phrases(
            coverage, curate, live_phrases(conn, coverage)).values() for p in ps}
        interest = lc.active_interest(conn)
        return {"episode_id": episode_id,
                "known": sorted(lc.known_words(conn) & here),
                # words the user ✗'d that the ledger no longer calls known —
                # the one paint that must *subtract*: the sidecar's token
                # `k` froze at coverage time, and `known` only ever adds
                "unknown": sorted(lc.marked_unknown(conn) & here),
                "confirm": sorted(lc.confirm_words(conn) & here),
                "interest": sorted(interest & here),
                "should_know": [l for l in lc.should_know(
                    conn, cfg.get("should_know_window", 100)) if l in here],
                "grammar_confirm": sorted(glists["confirm"] & patterns),
                "grammar_known": sorted(glists["known"] & patterns),
                "grammar_interest": sorted(glists["interest"] & patterns),
                "grammar_unknown": sorted(glists["unknown"] & patterns),
                # the phrase axis (GRAMMAR.md): a phrase is its own item, so
                # its paint is independent of its component words' —
                # known/blue/purple over the sidecar's status snapshot
                "phrase_known": sorted(lc.known_phrases(conn) & phrases),
                "phrase_confirm": sorted(lc.confirm_phrases(conn) & phrases),
                "phrase_interest": sorted(interest & phrases),
                "at": lc.now_iso()}

    @app.get("/definitions/{episode_id}", dependencies=[Depends(auth)])
    def get_definitions(episode_id: str):
        """JMdict entries for EVERY lemma in the episode — the player's
        any-word dictionary popup. Keyed by the Sudachi lemma the transcript
        tokens already carry, so the client needs no deinflection. All
        tokens, not just content/vocab ones: the popup answers "what did the
        user tap", and taps land on particles, pronouns, aux-position verbs
        and names just as often as on card-worthy vocabulary (JMdict covers
        most function words; junk keys simply find nothing).
        Curate-authored `defs` merge in flagged `ai`: sole entry for words
        JMdict lacks (names, onomatopoeia, compounds), prepended episode-
        sense entry for words it has (context-first popup).
        {} until `tools.jmdict build` has produced <work_dir>/jmdict.db."""
        try:
            coverage = load_coverage(cfg, episode_id)
        except FileNotFoundError as e:
            raise _artifacts_missing(episode_id, e)
        curate_path = episode_dir(cfg, episode_id) / "curate.json"
        curate = read_json(curate_path) if curate_path.exists() else {}
        repair_path = episode_dir(cfg, episode_id) / "repair.json"
        repair = read_json(repair_path) if repair_path.exists() else {}
        path = jmdict.db_path(cfg)
        if not path.exists():
            return jmdict.merge_repair_names(
                jmdict.merge_curate_defs({}, curate), repair)
        lemmas = {t["l"] for s in coverage["sentences"]
                  for t in s["tokens"] if t.get("l")}
        # the line's phrases too (血が騒ぐ) — JMdict headwords by construction,
        # keyed by canonical so the popup's phrase layer can gloss them
        lemmas |= {p["canonical"] for ps in episode_phrases(
            coverage, curate, live_phrases(ledger_conn(), coverage)).values() for p in ps}
        conn = jmdict.open_db(path)  # per-request: sqlite handles are thread-bound
        try:
            # how each lemma is read on the page — the entry that matches
            # the line leads (and makes the cut) over a commoner homograph
            seen = {}
            for s_ in coverage["sentences"]:
                for t in s_["tokens"]:
                    if t.get("l") and t.get("r"):
                        seen.setdefault(t["l"], set()).add((t["s"], t["r"]))
            result = jmdict.lookup_many(conn, lemmas, seen=seen)
            # spans Sudachi splits (帝王切開, そういう, 気を付ける) — keyed by
            # the joined run; the player reconstructs the key on tap
            for key, entries in jmdict.compound_entries(
                    conn, coverage["sentences"]).items():
                result.setdefault(key, entries)
            return jmdict.merge_repair_names(
                jmdict.merge_curate_defs(result, curate), repair)
        finally:
            conn.close()

    def media_auth(request: Request, token_q: str | None):
        """The app's Filesystem.downloadFile can't always send headers —
        media endpoints also accept ?t=. Tailnet-only traffic, so a query
        token is fine."""
        if not token:
            return
        if request.headers.get("Authorization") == f"Bearer {token}":
            return
        if token_q == token:
            return
        raise HTTPException(401, "bad or missing token")

    restores = {}  # episode_id → thread re-pulling an evicted series episode
    RESTORE_RETRY_AFTER = "10"  # seconds; the phone's downloader polls on it

    def _restore_series(job, video=True):
        """An evicted series episode (tools.series evict [--artifacts]) comes
        back from the media server in the background — the archived
        artifacts, and with `video` the 480p stage copy too (tools.series
        materialize does both, artifacts first). The phone retries on the
        503 + Retry-After it got meanwhile; a failure surfaces on its next
        request as a 404 and is then forgotten so a later tap tries again."""
        ep = job["episode_id"]
        t = restores.get(ep)
        if t and t.is_alive():
            return
        slug, ep_no = series_tool.parse_series_source(job["source"])

        def run():
            try:
                if video:
                    series_tool.materialize(cfg, slug, ep_no, log=lambda m: None)
                    durations.pop(ep, None)
                elif not series_tool.restore_artifacts(cfg, slug, ep, log=lambda m: None):
                    raise FileNotFoundError("nothing archived for this episode")
                if restores.get(ep) is t:
                    restores.pop(ep, None)  # done; a later eviction starts afresh
            except Exception as e:  # surfaced on the next GET as a 404
                restores[ep] = e
        t = threading.Thread(target=run, daemon=True, name=f"restore-{ep}")
        restores[ep] = t
        t.start()

    def _restoring(job, what, video):
        """503 (+ Retry-After) while the episode is pulled back, 404 with the
        reason when the last attempt failed."""
        ep = job["episode_id"]
        prev = restores.get(ep)
        if isinstance(prev, Exception):
            restores.pop(ep, None)
            return HTTPException(404, f"restoring {what} from the media server failed: {prev}")
        _restore_series(job, video=video)
        return HTTPException(503, f"{what} is being restored from the media server — retry shortly",
                             headers={"Retry-After": RESTORE_RETRY_AFTER})

    def _artifacts_missing(episode_id, err):
        """A derived file is gone: for a series episode whose artifacts were
        evicted to the archive that means 'restoring' (503), not 'no such
        episode' (404)."""
        job = q.get_job(queue_conn(), episode_id)
        if job and job.get("series"):
            return _restoring(job, "the episode's prep", video=False)
        return HTTPException(404, str(err))

    archive_locks = {}  # series slug → Lock: one archive pass per series at a time

    def _archive_series_episode(job):
        """Mirror a series episode's artifacts (and park its stage copy) on
        the media server in the background — run when it flips to watched,
        the moment its derived files are final and the phone is about to
        free its copy. Best-effort; the daily backup's `archive --all`
        catches anything this misses."""
        if not job or not job.get("series") or not lib.archive_dir(cfg):
            return None
        manga = manga_tool.parse_manga_source(job["source"])
        parsed = manga or series_tool.parse_series_source(job["source"])
        if not parsed:
            return None
        slug, ep_no = parsed
        lock = archive_locks.setdefault(slug, threading.Lock())

        def run():
            with lock:
                try:
                    if manga:  # a manga volume: reads, voice clips, coverage → t7 (tools.manga archive)
                        manga_tool.archive(cfg, slug, vol_nos={ep_no}, log=lambda m: None)
                    else:
                        series_tool.archive(cfg, slug, ep_nos={ep_no}, log=lambda m: None)
                except Exception as e:  # the share is off, the disk is full …
                    print(f"archive {slug} e{ep_no} failed: {str(e)[:200]}", file=sys.stderr)
        t = threading.Thread(target=run, daemon=True, name=f"archive-{slug}-{ep_no}")
        t.start()
        return t

    app.state.archive_threads = []  # tests join these
    app.state.archive_series_episode = _archive_series_episode

    def _archive_after_watch(job):
        t = _archive_series_episode(job)
        if t:
            app.state.archive_threads.append(t)

    @app.get("/video/{episode_id}")
    def get_video(episode_id: str, request: Request, t: str | None = None):
        media_auth(request, t)
        path = video_file(cfg, episode_id)  # series: straight off the media server
        if path is None:
            job = q.get_job(queue_conn(), episode_id)
            if job and job.get("series"):
                raise _restoring(job, "the video", video=True)
            raise HTTPException(404, f"no staged video for {episode_id}")
        return FileResponse(path, media_type="video/mp4")  # starlette serves ranges

    @app.get("/video/{episode_id}/subs")
    def get_subs(episode_id: str, request: Request, t: str | None = None):
        media_auth(request, t)
        path = episode_dir(cfg, episode_id) / "sentences.srt"
        if not path.exists():
            raise _artifacts_missing(episode_id, f"no subs for {episode_id}")
        return FileResponse(path, media_type="text/plain; charset=utf-8")

    # --- taps / watched (the reconcile round-trip) --------------------------------

    # States at or past the watch close-out. Feedback is allowed at any time
    # (taps are ledger evidence, order-independent), but it must never drag a
    # row backwards out of one of these — `reconciled` is a *pre*-watch state,
    # and regressing it un-does the watch on the phone (and re-arms delete).
    POST_WATCH_STATES = ("pushing", "watched")

    def _mark_job(episode_id, state):
        conn = queue_conn()
        job = q.get_job(conn, episode_id)
        if job and job["state"] not in POST_WATCH_STATES:
            q.set_state(conn, job["id"], state,
                        episode_id=job["episode_id"], title=job.get("title"))

    @app.post("/taps", dependencies=[Depends(auth)])
    def post_taps(payload: dict):
        """Pre-watch feedback: known taps → ledger evidence, high-interest
        taps → card selection. Does NOT imply watched — watching is a later,
        separate step (the workflow decided 2026-07-05: review → feedback →
        watch → mark-watched pushes the cards).

        Feedback and mark-watched are independent and may arrive in either
        order (they also flush from the offline outbox in whatever order they
        were queued). Taps always land in the ledger; what's skipped once the
        episode is past the watch close-out is the *episode-local* half —
        re-running card selection (those cards are already pushed) and moving
        the queue row back to the pre-watch `reconciled` state."""
        episode_id = payload.get("episode_id")
        if not episode_id:
            raise HTTPException(422, "missing episode_id")
        job = q.get_job(queue_conn(), episode_id)
        post_watch = bool(job) and job["state"] in POST_WATCH_STATES
        conn = ledger_conn()
        result = lc.apply_taps(conn, payload, anki_call=None, watched=False)
        if not result["duplicate"]:
            if q.is_text_kind(episode_id):
                # pages / manga mint no cards: taps are pure ledger evidence,
                # and the row's state stays put (read is the whole lifecycle)
                result["cards_selected"] = None
                result["page"] = True
            elif post_watch:
                # the deck for this episode is already decided; the taps are
                # still knowledge evidence and steer *future* episodes
                result["cards_selected"] = None
                result["post_watch"] = True
            else:
                # run card selection from the full tap set (k prunes, h prioritizes)
                # plus the standing high-interest set carried over from prior shows
                try:
                    from tools.select import run_select
                    interest = lc.active_interest(conn)
                    final = run_select(cfg, episode_id, payload.get("taps", []), interest)
                    result["cards_selected"] = len(final)
                except FileNotFoundError:
                    result["cards_selected"] = None  # no coverage staged (blob-only)
                _mark_job(episode_id, "reconciled")
        return result

    def _close_out(episode_id, picks):
        """The slow tail of mark-watched, off the request thread: cut clips +
        push cards (an ffmpeg encode and several AnkiConnect round-trips per
        card), poll lapses (grows with the collection), promote. Progress
        lands on the queue row; the terminal state is `watched`, carrying the
        push error if there was one (the phone offers retry — a re-POST of
        /watched is safe, AnkiConnect skips duplicates)."""
        qconn = q.open_queue(queue_db_path(cfg))  # own handles: thread-bound
        lconn = lc.open_db(cfg["ledger_db"])
        try:
            _close_out_inner(episode_id, picks, qconn, lconn)
        finally:
            for c in (qconn, lconn):
                try:
                    c.close()
                except Exception:
                    pass

    def _close_out_inner(episode_id, picks, qconn, lconn):
        job = q.get_job(qconn, episode_id)

        def progress(msg):
            if job:
                q.set_progress(qconn, job["id"], msg)

        error = None
        ungossed = []
        evidence_to = lconn.execute("SELECT COALESCE(MAX(id), 0) FROM evidence").fetchone()[0]
        if picks:
            try:
                from tools.deck import push_cards
                res = push_cards(cfg, episode_id, picks, conn=lconn,
                                 log=lambda m: None, on_progress=progress)
                ungossed = res.get("ungossed") or []
            except Exception as e:
                # watched still stands; the queue row surfaces this for retry
                error = f"cards failed: {str(e)[:300]}"
        progress("polling Anki for lapses…")
        try:
            from functools import partial
            from ledger.anki_known import anki_request
            url = cfg.get("anki_connect_url", "http://localhost:8765")
            lc.poll_lapses(lconn, partial(anki_request, url=url))
        except Exception:
            pass  # best-effort, as before: the next close-out catches up
        try:
            lc.promote(lconn, keys=lc.episode_items(lconn, episode_id) | {
                r[0] for r in lconn.execute(
                    "SELECT DISTINCT lemma FROM evidence WHERE id > ?", (evidence_to,))})
        except Exception as e:
            error = error or f"promote failed: {str(e)[:200]}"
        if ungossed and not error:
            # Not a failure — but silence here is what let blank-backed cards
            # go unnoticed for weeks. Surface the words that wanted a card and
            # couldn't get one, so /immerse can gloss them.
            error = ("needs gloss (no card minted): " + ", ".join(ungossed[:12])
                     + (f" +{len(ungossed) - 12} more" if len(ungossed) > 12 else ""))
        if job:
            q.set_state(qconn, job["id"], "watched",
                        episode_id=job["episode_id"], title=job.get("title"),
                        error=error)
            _archive_after_watch(job)

    closeouts = {}  # episode_id → Thread; lets tests (and debuggers) join
    app.state.closeouts = closeouts

    @app.post("/watched/{episode_id}", dependencies=[Depends(auth)])
    def post_watched(episode_id: str, body: dict | None = None):
        """Post-watch close-out: activate exposures now, then hand the slow
        tail (clip cutting, Anki push, lapse poll) to a background thread so
        the phone gets its answer immediately. The queue row narrates the
        tail (state `pushing`, progress "card 3/12") and flips to `watched`
        when done — a push failure lands on the row's error, and a re-POST
        retries it (duplicates are skipped by AnkiConnect, so it's safe).
        Body {"cards": false} is the disliked-it branch: exposures still
        activate (you did watch it), but nothing lands in the deck."""
        qconn = queue_conn()
        job = q.get_job(qconn, episode_id)
        if job and job["state"] == "pushing":
            raise HTTPException(409, "close-out already running for this episode")
        conn = ledger_conn()
        try:
            result = lc.mark_watched(conn, episode_id)
        except KeyError as e:
            raise HTTPException(404, str(e))

        picks = None
        if q.is_text_kind(episode_id):
            # a read page / volume: exposures activate like any watch, but
            # text kinds never mint cards regardless of what the client sent
            result["cards"] = {"queued": 0, "note": f"{q.job_kind(episode_id)} — no cards"}
        elif not (body or {}).get("cards", True):
            result["cards"] = {"queued": 0, "note": "declined — cards skipped"}
        else:
            # cards: feedback-selected picks; if none were staged (watched with
            # no pre-watch feedback), still run selection so the standing
            # high-interest set prioritizes wanted words — falling back to raw
            # curated picks only when there's no coverage (blob-only episode).
            ep_dir = episode_dir(cfg, episode_id)
            picks_path = ep_dir / "final_picks.json"
            if picks_path.exists():
                picks = read_json(picks_path)
            elif (ep_dir / "picks.json").exists():
                try:
                    from tools.select import run_select
                    interest = lc.active_interest(conn)
                    picks = run_select(cfg, episode_id, [], interest)
                except FileNotFoundError:
                    picks = read_json(ep_dir / "picks.json")
            result["cards"] = ({"queued": len(picks)} if picks
                               else {"queued": 0, "note": "no picks staged"})

        if job:
            q.set_state(qconn, job["id"], "pushing",
                        episode_id=job["episode_id"], title=job.get("title"),
                        progress_msg=(f"pushing {len(picks)} cards…" if picks
                                      else "closing out…"))
        t = threading.Thread(target=_close_out, args=(episode_id, picks),
                             name=f"closeout-{episode_id}", daemon=True)
        closeouts[episode_id] = t
        t.start()
        return result

    @app.post("/episodes/{episode_id}/rating", dependencies=[Depends(auth)])
    def post_rating(episode_id: str, body: dict):
        """Post-watch survey → append-only taste_events (DESIGN.md — Taste
        metadata; SURVEY.md — the survey). Body:
        {"rating": 1-5|null, "tags": [...], "axes": {"topic_pull": 1-5, ...},
         "follow": "block|less|neutral|more", "note": "...", "review_id"?}.
        Re-POST appends a new review (the on-read verdict takes the latest);
        `follow` is a channel intent kept even when rating is null. An optional
        client "review_id" makes the POST idempotent (offline-outbox replays
        dedupe instead of double-appending)."""
        try:
            return lc.record_rating(ledger_conn(), episode_id,
                                    body.get("rating"), body.get("tags"),
                                    review_id=body.get("review_id"),
                                    axes=body.get("axes"), follow=body.get("follow"),
                                    note=body.get("note"))
        except ValueError as e:
            raise HTTPException(422, str(e))
        except KeyError as e:
            raise HTTPException(404, str(e))

    holdings = app.state.holdings = holdings_tool.shows(cfg)

    @app.get("/series/library", dependencies=[Depends(auth)])
    def get_series_library():
        """Shows and films on the media server that were never ingested
        (tools.holdings): {items: [{title, year, kind, episodes}], scanning}."""
        entries, scanning = holdings.get()
        return {"items": holdings_tool.not_ingested(cfg, entries), "scanning": scanning}

    @app.get("/series/{slug}/poster")
    def get_series_poster(slug: str, request: Request, t: str | None = None):
        """The series' picture (tools.posters), a small JPEG; the first
        request cuts it. 404 while its video cannot be reached."""
        media_auth(request, t)
        path = posters_tool.grab(cfg, slug)
        if path is None:
            raise HTTPException(404, f"no picture for {slug}")
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=2592000"})

    @app.post("/series/{slug}/rating", dependencies=[Depends(auth)])
    def post_series_rating(slug: str, body: dict):
        """Thumbs verdict for a whole box set (2026-09-20): body
        {"rating": -2|-1|1|2|null, "review_id"?}. Appended to the ledger's
        series_taste log (re-POST appends; the latest row is the verdict);
        a client review_id makes outbox replays idempotent. Rides back on
        every episode of the series as `series_rating` (GET /jobs)."""
        try:
            return lc.record_series_rating(ledger_conn(), slug, body.get("rating"),
                                           review_id=body.get("review_id"))
        except ValueError as e:
            raise HTTPException(422, str(e))
        except KeyError as e:
            raise HTTPException(404, str(e))

    # --- immersion time log (MOBILE.md — viewing time) -------------------------------

    @app.post("/viewtime", dependencies=[Depends(auth)])
    def post_viewtime(body: dict):
        """Store one phone-recorded playback session: {id, episode_id, kind:
        watch|listen|read, day (device-local YYYY-MM-DD), start, secs, reached?,
        duration?, title?, played?: [[from, to], ...]}. `played` — the media
        ranges that actually ran — is what credits the episode's word
        exposures (ledger load_coverage): a word was seen when its line
        played, nothing more and nothing less. Idempotent on the client-minted
        id (outbox replays dedupe). The episode need not exist — time spent
        is kept even after the row is deleted, so a stale episode never 404s
        the outbox."""
        conn = ledger_conn()
        try:
            result = lc.record_view_session(conn, body)
        except ValueError as e:
            raise HTTPException(422, str(e))
        # "Finished" is known from play time, not a button (2026-09-10): once
        # the sittings carry an episode past PLAY_ACTIVATION_FRACTION the
        # ledger's finished marker flips and the queue row follows, so the
        # phone's lists / backlog / series progress read the truth. That flag
        # is display only — exposure credit comes from `played` above.
        # `POST /watched` is now the mint-cards / passive step.
        if (not result.get("duplicate") and body.get("kind") == "watch"
                and (body.get("source") or "app") == "app"):
            clip_wake.set()  # newly heard lines: their clips can be cut / served
        if not result.get("duplicate"):
            projector.submit(body.get("episode_id"))  # its words were met again
        if not result.get("duplicate") and body.get("kind") in lc.ACTIVE_VIEW_KINDS:
            lc.activate_played_episodes(conn)
            ep = body.get("episode_id")
            row = conn.execute("SELECT watched FROM episodes WHERE id = ?", (ep,)).fetchone()
            if row and row["watched"]:
                qconn = queue_conn()
                job = q.get_job(qconn, ep)
                if job and job["state"] in ("staged", "reconciled"):
                    q.set_state(qconn, job["id"], "watched",
                                episode_id=job["episode_id"], title=job.get("title"))
                    result["job_watched"] = True
                    _archive_after_watch(job)
        return result

    @app.delete("/viewtime/{sid}", dependencies=[Depends(auth)])
    def delete_viewtime(sid: str):
        """Drop one session (the app's ✕ on a hand-typed entry). Idempotent."""
        return lc.delete_view_session(ledger_conn(), sid)

    @app.get("/viewtime", dependencies=[Depends(auth)])
    def get_viewtime(since: str | None = None):
        """Every stored session (optionally from device-day `since`), oldest
        first — the app merges them by id into its local log (reinstall
        backfill) and renders its own days/weeks."""
        return {"sessions": lc.query_view_sessions(ledger_conn(), since=since)}

    # --- journal (the phone's Journal tab) ---------------------------------------------

    @app.post("/events", dependencies=[Depends(auth)])
    def post_event(body: dict):
        """One behaviour event from the phone (schema.sql — behavior_events).
        Today: `{id, kind: "choice", episode_id, at, surface, offered:[{id,
        on_phone}], series?}` — a video was started, and `offered` is every
        ready, unwatched video that was on offer at that moment. Idempotent
        on the client-minted `id` (outbox replay). Never judged, never shown:
        raw material for learning what the user reaches for."""
        kind = (body.get("kind") or "").strip()
        ep = (body.get("episode_id") or "").strip()
        if kind not in ("choice", "skip", "clip", "clip_flag"):
            raise HTTPException(422, f"unknown event kind: {kind!r}")
        if not ep:
            raise HTTPException(422, "missing episode_id")
        if kind == "clip":
            # the Clips feed: one clip left the screen — {clip, secs on it,
            # loops completed, dur, opened: the meaning was revealed}
            if not body.get("clip"):
                raise HTTPException(422, "missing clip")
            data = {k: body.get(k) for k in ("clip", "secs", "loops", "dur")}
            data["opened"] = bool(body.get("opened"))
        elif kind == "clip_flag":
            # the Clips feed's 👎: this clip is no good — out of the rotation
            # for good (tools.clips.flagged); its ★ / should-know words get
            # another line on the next sweep
            if not body.get("clip"):
                raise HTTPException(422, "missing clip")
            data = {"clip": body["clip"]}
            clip_wake.set()
        elif kind == "skip":
            # the player's skip button: {fraction, secs, to, series}
            data = {k: body.get(k) for k in ("fraction", "secs", "to")}
            data["series"] = bool(body.get("series"))
        else:
            offered = body.get("offered") or []
            if not isinstance(offered, list) or len(offered) > 500:
                raise HTTPException(422, "offered must be a list")
            data = {"surface": body.get("surface"), "offered": offered,
                    "series": bool(body.get("series")),
                    "via": body.get("via") if body.get("via") in ("auto", "skip") else "list"}
        return lc.record_behavior(ledger_conn(), kind, ep, data,
                                  event_id=body.get("id"), ts=body.get("at"))

    @app.get("/upnext", dependencies=[Depends(auth)])
    def get_upnext():
        """What the player should roll on to after a standalone video
        (tools.engage.upnext): the ready, unwatched videos in the order the
        engagement model would try them — a randomised ranking (better bets
        earlier, but everything gets its turn), reshuffled once a day.
        `{order: [episode_id…], scores: {id: p}, policy}`; an install with no
        model yet answers a plain shuffle. The lists themselves are not
        reordered: this only feeds autoplay and the skip button."""
        from tools import engage
        ready = [j["episode_id"] for j in q.list_jobs(queue_conn())
                 if j["state"] in ("prepared", "curating", "staged", "reconciled")
                 and j["kind"] == "episode" and not j.get("light")
                 and not j.get("series") and not j.get("passive")]
        return engage.upnext(ledger_conn(), ready)

    # --- clips (the phone's swipe feed — tools.clips) -------------------------------

    clip_wake = threading.Event()
    clip_lock = threading.Lock()  # one sweep at a time

    def _with_conns(fn):
        """Run `fn` outside a request with the request helpers' connection
        tracking, closing whatever it opened."""
        conns = []
        tok = _request_conns.set(conns)
        try:
            return fn()
        finally:
            _request_conns.reset(tok)
            for conn in conns:
                try:
                    conn.close()
                except Exception:
                    pass

    def _clip_sweep(wait=False):
        """Cut every clip that can be cut now (tools.clips — what is cut, and
        when). Returns the number cut; 0 at once when a sweep is running —
        unless `wait`, which lets that one finish and then sweeps again."""
        from tools import clips as clips_tool
        if not clip_lock.acquire(blocking=wait):
            return 0
        try:
            def plan():
                lconn = ledger_conn()
                coverage = lc.load_coverage(lconn)
                watched = {r["id"] for r in lconn.execute(
                    "SELECT id FROM episodes WHERE watched = 1")}
                jobs = [j for j in q.list_jobs(queue_conn())
                        if j.get("episode_id") and j["kind"] == "episode"
                        and not j.get("light")
                        and j["state"] in ("staged", "reconciled", "pushing", "watched")]
                return coverage, watched, jobs
            coverage, watched, jobs = _with_conns(plan)
            # warm the feed's ledger snapshot first: the first GET /clips
            # after a restart must not pay for it inside the phone's deadline
            _with_conns(lambda: clips_tool.ledger_snapshot(cfg, ledger_conn()))
            cut = 0
            for job in jobs:
                ep = job["episode_id"]
                only = None
                if job.get("series"):
                    # the video stays on the media server: cut what was heard
                    if ep not in coverage and ep not in watched:
                        continue
                    only = lambda t, ep=ep: clips_tool.heard(coverage, watched, ep, t)
                if not clips_tool.load_picks(cfg, ep):
                    continue
                video = video_file(cfg, ep)
                if video is None:
                    continue
                meta = {"title": job.get("title"), "series": job.get("series"),
                        "series_title": job.get("series_title"), "ep_no": job.get("ep_no")}
                try:
                    cut += _with_conns(lambda: clips_tool.cut_episode(
                        cfg, ep, video, get_transcript, get_definitions, meta,
                        only_heard=only,
                        log=lambda m: print(m, file=sys.stderr)))
                except HTTPException:
                    continue  # artifacts evicted / being restored — a later sweep
                except Exception as e:
                    print(f"clip sweep {ep} failed: {str(e)[:200]}", file=sys.stderr)
            # …then lines for the ★ / should-know words (tools.clips —
            # plan_targets): heard occurrences in episodes we can still read
            by_ep = {j["episode_id"]: j for j in jobs}
            videos = {}

            def has_video(ep):
                if ep not in videos:
                    videos[ep] = video_file(cfg, ep) if ep in by_ep else None
                return videos[ep] is not None
            plan = _with_conns(lambda: clips_tool.plan_targets(
                cfg, ledger_conn(), coverage, watched, has_video))
            for ep, items in plan.items():
                job = by_ep[ep]
                meta = {"title": job.get("title"), "series": job.get("series"),
                        "series_title": job.get("series_title"), "ep_no": job.get("ep_no")}
                try:
                    cut += _with_conns(lambda: clips_tool.cut_targets(
                        cfg, ep, items, videos[ep], get_transcript, get_definitions,
                        meta, log=lambda m: print(m, file=sys.stderr)))
                except HTTPException:
                    continue
                except Exception as e:
                    print(f"clip sweep (listed words) {ep} failed: {str(e)[:200]}",
                          file=sys.stderr)
            return cut
        finally:
            clip_lock.release()

    def _clip_loop():
        while True:
            try:
                _clip_sweep()
            except Exception as e:  # never let the cutter die for good
                print(f"clip sweep failed: {str(e)[:200]}", file=sys.stderr)
            clip_wake.wait(900)
            clip_wake.clear()

    app.state.clip_sweep = _clip_sweep
    app.state.clip_loop = _clip_loop

    @app.get("/clips", dependencies=[Depends(auth)])
    def get_clips(limit: int = 30):
        """The Clips feed (tools.clips.feed): the next clips to swipe through
        — ~30 s cuts around curated i+1 picks whose line has already been
        heard and whose word is still not known; never-shown first.
        `{clips: [{id, episode_id, title, secs, start, pick, sentences,
        grammar_points, defs}], pool, lists}`. Each clip's video is
        GET /clips/<episode_id>/<sentence_idx>.mp4."""
        from tools import clips as clips_tool
        return clips_tool.feed(cfg, ledger_conn(), limit=max(1, min(limit, 100)))

    @app.post("/clips/sync", dependencies=[Depends(auth)])
    def sync_clips(body: dict):
        """The set of clips the phone should hold (tools.clips.sync): body
        `{have: [clip id…], limit}` — what it holds unshown, and how many it
        keeps. Answers like GET /clips with each clip by name only (id, focus,
        why; `due_at` on one not due yet) — POST /clips/bundles has the rest.
        The phone fetches the files it lacks and removes the rest."""
        from tools import clips as clips_tool
        have = [x for x in (body.get("have") or []) if isinstance(x, str)][:2000]
        try:
            limit = int(body.get("limit", 100))
        except (TypeError, ValueError):
            limit = 100
        return clips_tool.sync(cfg, ledger_conn(), have=have, limit=max(1, min(limit, 1000)))

    @app.post("/clips/bundles", dependencies=[Depends(auth)])
    def clip_bundles(body: dict):
        """The feed bundles of up to 50 clips named by a sync: body
        `{ids: [clip id…]}`, answer as GET /clips."""
        from tools import clips as clips_tool
        ids = [x for x in (body.get("ids") or []) if isinstance(x, str)][:50]
        return clips_tool.bundles(cfg, ledger_conn(), ids)

    @app.post("/clips/sweep", dependencies=[Depends(auth)])
    def post_clip_sweep():
        """Cut everything that can be cut, now, and answer when it is done
        (`tools.clips sweep` — the night run calls it once its videos are
        staged, rather than leave them to the 15-minute timer). Minutes when
        there is a lot to cut. `{cut}`."""
        return {"cut": _clip_sweep(wait=True)}

    @app.get("/clips/{episode_id}/{name}")
    def get_clip_video(episode_id: str, name: str, request: Request, t: str | None = None):
        media_auth(request, t)
        from tools import clips as clips_tool
        root = clips_tool.clips_root(cfg).resolve()
        path = (root / episode_id / name).resolve()
        if path.suffix != ".mp4" or not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, f"no such clip: {episode_id}/{name}")
        return FileResponse(path, media_type="video/mp4")

    # --- chat (the phone's Chat tab — tools.chat, server.chat) ---------------------

    app.state.chat = chat_runner_mod.ChatRunner(cfg)

    @app.get("/chat", dependencies=[Depends(auth)])
    def get_chats():
        """Every conversation, newest first: `{conversations: [{id, title,
        created_at, updated_at, messages, busy}]}`."""
        return {"conversations": chat_tool.summaries(cfg)}

    @app.get("/chat/{cid}", dependencies=[Depends(auth)])
    def get_chat(cid: str):
        """One conversation (tools.chat): `{id, episode_id, title, about?,
        rev, busy, page_secs, block_count, messages}`. A user message carries `state`
        (pending → answered | failed); an assistant message carries `fix`
        (the user's message as a native would write it, or null), `text` and
        `blocks` — runs of sentence idxs into `/transcript/<episode_id>`,
        which with `/definitions`, `/episodes/{id}/paint`, `/taps` and
        `/viewtime` serve a conversation like any text kind. `busy` = the
        agent still owes an answer; the phone polls `rev` while it is."""
        try:
            conv = chat_tool.load(cfg, cid)
        except chat_tool.ChatError as e:
            raise HTTPException(422, str(e))
        if conv is None:
            raise HTTPException(404, f"no conversation {cid}")
        return chat_tool.public(conv)

    @app.post("/chat/{cid}/messages", dependencies=[Depends(auth)])
    def post_chat_message(cid: str, body: dict):
        """The user said something: `{id, text, at?, about?}` (ids minted on
        the phone — the conversation's own on its first message). `about`
        `{episode_id, at?, title?}` on the first message makes it a
        conversation about that video / manga volume / news item: the agent
        is handed its text and where the user is in it. Stored, then
        handed to the conversation's agent session off the request thread;
        the answer arrives on GET /chat/{cid}. Idempotent on the message id;
        re-posting a failed message tries it again."""
        if not chat_runner_mod.settings(cfg)["enabled"]:
            raise HTTPException(409, "chat is turned off on the server (config chat.enabled)")
        try:
            conv, _ = chat_tool.add_user_message(
                cfg, cid, body.get("id"), body.get("text"), at=body.get("at"),
                about=body.get("about"))
        except chat_tool.ChatError as e:
            raise HTTPException(422, str(e))
        if chat_tool.pending(conv):
            app.state.chat.wake(cid)
        return chat_tool.public(conv)

    @app.post("/journal", dependencies=[Depends(auth)])
    def post_journal(body: dict):
        """Store or update one free-text entry {id, text, created_at,
        updated_at}. Upsert on the client-minted id (the phone autosaves
        as you type); an older updated_at than what's stored is ignored."""
        try:
            return lc.record_journal_entry(ledger_conn(), body)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.delete("/journal/{eid}", dependencies=[Depends(auth)])
    def delete_journal(eid: str):
        """Drop one entry. Idempotent."""
        return lc.delete_journal_entry(ledger_conn(), eid)

    @app.get("/journal", dependencies=[Depends(auth)])
    def get_journal():
        """Every entry, newest first — the app merges by id into its local
        copy (reinstall backfill)."""
        return {"entries": lc.query_journal(ledger_conn())}

    # --- ledger reads ---------------------------------------------------------------

    FREQ_BANDS = (1000, 2000, 5000, 10000)

    @app.get("/stats", dependencies=[Depends(auth)])
    def get_stats():
        """Progress dashboard for the app's Stats tab: the ledger's headline
        counts plus frequency-band coverage — of the N most common corpus
        lemmas (show-penetration rank), how many are known. Ledger-only (no
        AnkiConnect), so it stays fast and works with Anki closed."""
        conn = ledger_conn()
        summary = lc.query_summary(conn)
        by_status = summary["lemmas_by_status"]  # words only (GRAMMAR.md §5)
        by_source = summary["evidence_by_source"]

        # frequency-band coverage: known WORDS ∩ corpus ranks, bucketed —
        # phrases/grammar have no corpus rank and must not dilute the join.
        # Corpus (show_graph) rows only: Leeds fallback rows keep their Leeds
        # rank as-is (build_freq, P7), so that rank space overlaps the corpus
        # one and particles like の/は at Leeds rank 0..8 would push a band
        # past 100%. Ranks are 0-based, so "top N" is rank < N.
        # Join known (~few k rows) against freq — cheap despite freq's ~300k.
        known_ranks = [r[0] for r in conn.execute(
            "SELECT f.rank FROM lemmas l JOIN freq f ON f.lemma = l.lemma "
            "WHERE l.status = 'known' AND l.kind = 'word' "
            "AND f.source = 'show_graph' AND f.rank IS NOT NULL")]
        bands = [{"band": b,
                  "known": sum(1 for r in known_ranks if r < b),
                  "total": b}
                 for b in FREQ_BANDS]

        distinct_exposed = conn.execute(
            "SELECT COUNT(DISTINCT lemma) FROM evidence "
            "WHERE source = 'exposure' AND kind = 'word'").fetchone()[0]

        phrases = summary["phrases"]
        grammar = summary["grammar"]
        return {
            "known": by_status.get("known", 0),  # words only, meaning unchanged
            "learning": by_status.get("learning", 0),
            "episodes_watched": summary["episodes"]["watched"],
            "episodes_total": summary["episodes"]["total"],
            "cards_minted": summary["cards_minted"],
            "needs_review": summary["needs_review"],
            "confirm_candidates": summary["confirm_candidates"],  # all kinds
            "words_encountered": distinct_exposed,
            "want_to_learn": len(lc.active_interest(conn)),
            "should_know": len(lc.should_know(conn, cfg.get("should_know_window", 100))),
            "freq_bands": bands,
            "evidence_by_source": by_source,
            # sibling axes (GRAMMAR.md): tracked phrases + grammar points
            "phrases_known": phrases["by_status"].get("known", 0),
            "phrases_learning": phrases["by_status"].get("learning", 0),
            "phrases_confirm_candidates": phrases["confirm_candidates"],
            "grammar_known": grammar["by_status"].get("known", 0),
            "grammar_learning": grammar["by_status"].get("learning", 0),
            "grammar_confirm_candidates": grammar["confirm_candidates"],
            "grammar_proposed": grammar["proposed"],
            # watching / reading / listening side by side (2026-09-22):
            # time, words seen, unique words, lookups, marks, status changes
            "media": lc.query_media(conn),
        }

    def _with_senses(rows):
        """JMdict senses onto word rows (when jmdict.db exists)."""
        lookup = {r["lemma"] for r in rows if r.get("kind") != "grammar"}
        path = jmdict.db_path(cfg)
        if lookup and path.exists():
            jconn = jmdict.open_db(path)  # per-request: sqlite handles are thread-bound
            try:
                defs = jmdict.lookup_many(jconn, lookup)
            finally:
                jconn.close()
            for r in rows:
                if r.get("kind") != "grammar":
                    r["senses"] = defs.get(r["lemma"], [])
        return rows

    @app.get("/lists/{name}", dependencies=[Depends(auth)])
    def get_word_list(name: str):
        """The other two global word lists, reviewable like the confirm queue
        (LIVE_REVIEW.md §1). `interest` = the standing ★ want-to-learn set
        (common words first); `should_know` = the should_know_window most
        frequent corpus words not yet known, in rank order. Rows carry the
        confirm-queue shape (reading, furigana segs, rank, exposures,
        watched-episode titles, JMdict senses) so the phone reuses one card."""
        conn = ledger_conn()
        if name == "interest":
            lemmas = sorted(lc.active_interest(conn))
            rows = lc.query_word_list(conn, lemmas)
            rows.sort(key=lambda r: (r["freq_rank"] is None, r["freq_rank"] or 0,
                                     -r["exposure_count"]))
        elif name == "should_know":
            rows = lc.query_word_list(
                conn, lc.should_know(conn, cfg.get("should_know_window", 100)))
        else:
            raise HTTPException(404, f"no such list: {name}")
        return {"list": name, "words": _with_senses(rows)}

    @app.post("/lists/mark", dependencies=[Depends(auth)])
    def post_list_mark(body: dict):
        """A mark made from a list review rather than inside an episode:
        {"lemma", "mark": "k"|"h"|"u"} — the same tap semantics as POST /taps
        (LIVE_REVIEW.md §5a: ✓ on a ★ / green word → tap_known → known; ★ on
        a green word → tap_interest → the ★ list; ✗ → tap_unknown → out of
        known, and straight onto blue / green if it already qualifies). No
        episode, no card selection; optional `batch_id` makes an outbox
        re-flush idempotent."""
        lemma = (body.get("lemma") or "").strip()
        mark = body.get("mark")
        if not lemma:
            raise HTTPException(422, "missing lemma")
        if mark not in ("k", "h", "u"):
            raise HTTPException(422, f"unknown mark: {mark}")
        conn = ledger_conn()
        result = lc.apply_taps(conn, {"batch_id": body.get("batch_id"),
                                      "taps": [[lemma, mark]]}, watched=False)
        row = conn.execute("SELECT status FROM lemmas WHERE lemma = ?",
                           (lemma,)).fetchone()
        return {"lemma": lemma, "mark": mark,
                "status": row["status"] if row else None,
                "interest": lemma in lc.active_interest(conn),
                "duplicate": result["duplicate"]}

    @app.get("/confirm", dependencies=[Depends(auth)])
    def get_confirm():
        """The exposure-confirmation queue: items whose watched exposures
        cleared their bar, surfaced for a human "do you know this?" instead of
        being auto-promoted. Typed — every candidate carries `kind`
        (word|phrase|grammar). Words and phrases are enriched with JMdict
        senses (when jmdict.db exists; phrase headwords are JMdict keys too);
        grammar rows carry pattern/level/gloss from the taxonomy."""
        conn = ledger_conn()
        return {"candidates": _with_senses(lc.query_confirm_queue(conn))}

    @app.post("/confirm", dependencies=[Depends(auth)])
    def post_confirm(body: dict):
        """Answer one confirmation. {"kind", "key", "known": true} promotes the
        item (confirm_known → known); {"known": false} is "not yet"
        (confirm_defer → stays learning, snoozed until a fresh qualifying
        exposure). Bare {"lemma", "known"} is accepted as kind='word' for
        older clients."""
        kind = (body.get("kind") or "word").strip()
        key = (body.get("key") or body.get("lemma") or "").strip()
        if not key:
            raise HTTPException(422, "missing key")
        if kind not in ("word", "phrase", "grammar"):
            raise HTTPException(422, f"unknown kind: {kind}")
        conn = ledger_conn()
        if kind == "grammar":
            # Only taxonomy patterns are confirmable — a typo'd pattern must
            # not mint a tracked key via the confirm path.
            if not conn.execute("SELECT 1 FROM grammar_points WHERE pattern = ?",
                                (key,)).fetchone():
                raise HTTPException(404, f"not a grammar point: {key}")
        known = bool(body.get("known", True))
        if known:
            lc.confirm_known_lemma(conn, key, kind=kind)
        else:
            lc.defer_known_lemma(conn, key, kind=kind)
        table, col = (("grammar_points", "pattern") if kind == "grammar"
                      else ("lemmas", "lemma"))
        row = conn.execute(
            f"SELECT status FROM {table} WHERE {col} = ?", (key,)).fetchone()
        return {"kind": kind, "key": key, "lemma": key, "known": known,
                "status": row["status"] if row else None}

    @app.get("/coverage", dependencies=[Depends(auth)])
    def get_coverage():
        conn = ledger_conn()
        return {
            "summary": lc.query_summary(conn),
            "needs_review": lc.query_needs_review(conn),
            "unwatched": lc.query_unwatched(conn),
            "ratings": lc.query_ratings(conn),
        }

    return app


def resolve_host(host):
    """config host "tailscale" → this machine's tailnet IPv4 (bind to the
    mesh interface only, per MOBILE.md)."""
    if host != "tailscale":
        return host
    import subprocess
    try:
        out = subprocess.run(["tailscale", "ip", "-4"], capture_output=True,
                             text=True, check=True)
        return out.stdout.strip().splitlines()[0]
    except Exception as e:
        print(f"WARNING: could not resolve tailscale IP ({e}); "
              "binding to 127.0.0.1", file=sys.stderr)
        return "127.0.0.1"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config")
    ap.add_argument("--host", help="override config server.host")
    ap.add_argument("--port", type=int, help="override config server.port")
    ap.add_argument("--no-worker", action="store_true",
                    help="serve only; don't drain the queue")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    srv = cfg.get("server", {})
    host = resolve_host(args.host or srv.get("host", "tailscale"))
    port = args.port or srv.get("port", 8321)

    import uvicorn
    print(f"fullPipe server on http://{host}:{port} "
          f"(token {'set' if srv.get('token') else 'NOT SET'})")
    uvicorn.run(create_app(cfg, start_worker=not args.no_worker),
                host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
