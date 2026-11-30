"""Clips — the phone's vertical swipe feed (MOBILE.md — Clips).

Every curated pick (picks.json: one i+1 sentence the curate pass judged
card-worthy) becomes a ~30 s video clip cut around its sentence: whole
sentences of lead-in, the pick, a little after. The phone swipes through
them; each clip loops with its lines underneath, every word tappable.

A clip is a self-contained pair under <work_dir>/clips/<episode_id>/:

    <sentence_idx>.mp4    480p h264/aac, faststart
    <sentence_idx>.json   the pick, the window's tokenized sentences (clip-
                          relative times), their grammar glosses and the
                          dictionary entries the popup needs

Self-contained on purpose: a finished YouTube episode is deleted overnight
(video, coverage, everything), and its clips must outlive it. They live
outside the episode dir so that delete never touches them.

What is cut, and when (server.app's sweep calls `cut_episode`):
  - a standalone video: every pick, as soon as it is curated — the video is
    only on the Mac until it is watched;
  - a series episode: only picks whose line has already played — the video
    stays on the media server, so the rest can wait until they are heard.

Besides the curated picks, the sweep cuts clips for the two standing word
lists — ★ "want to learn" and the "should know by now" window: for each
such word, up to TARGET_CLIPS_PER_WORD lines it occurs on that have been
heard (the ledger's exposure rows say where), easiest line first.

What is served (`feed`): a clip whose line the user has HEARD (the played
ranges, or the finished flag for an episode from before ranges).
  - While any of its words is not known the clip is in rotation: never-shown
    first, then least shown.
  - Once its words are known it fades out on widening gaps (FADE_DAYS after
    the word turned known / after the last showing), then retires. There is
    no grading — nothing is tested — so this is an expanding-interval
    schedule in the FSRS spirit, not FSRS's memory model. A ✗ on the word
    makes it unknown again and the clip is simply back in rotation.
  - A clip the user thumbed down (the phone's 👎 — a `clip_flag` behaviour
    event) is never served again, and stops counting towards its word's
    TARGET_CLIPS_PER_WORD, so the next sweep looks for another line.
Nothing moves in the ledger because a clip was shown; taps and marks work
exactly as in the player.

    .venv/bin/python -m tools.clips status     # what is cut / servable
    .venv/bin/python -m tools.clips sweep      # have the server cut everything it can, now
    .venv/bin/python -m tools.clips uncut      # staged videos with picks still to cut
    .venv/bin/python -m tools.clips feed       # the next feed, as the phone gets it
"""

import json
import random
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.paths import ffmpeg_path  # noqa: E402
from ledger import ledgerctl as lc  # noqa: E402
from tools._staging import episode_dir, read_json, write_json  # noqa: E402

TARGET_SECS = 26.0     # stop growing the window once it is this long
MAX_SECS = 36.0        # never grow past this
BEFORE_SHARE = 1.8     # lead-in is kept about this many times the tail
SCENE_GAP_SECS = 6.0   # a silence this long is a scene change: don't span it
LEAD_PAD, TAIL_PAD = 0.35, 0.6
CLIP_HEIGHT = 480
FEED_SIZE = 30
TARGET_CLIPS_PER_WORD = 2   # clips cut per ★ / should-know word
# Days between showings of a clip whose word is known: the first comes this
# long after the word turned known, each next one this long after the last.
# After the last entry the clip retires.
FADE_DAYS = (1, 3, 7, 16, 35, 75)

_index_lock = threading.Lock()


def clips_root(cfg):
    return Path(cfg["work_dir"]).expanduser() / "clips"


def clip_id(episode_id, sentence_idx):
    return f"{episode_id}:{sentence_idx}"


def clip_paths(cfg, episode_id, sentence_idx):
    d = clips_root(cfg) / episode_id
    return d / f"{sentence_idx}.mp4", d / f"{sentence_idx}.json"


def window(sentences, target_idx):
    """The run of whole sentences a clip plays: (first, last) positions in
    `sentences` (time-ordered, each with idx/start/end) around the sentence
    whose idx is `target_idx`. Grows backwards and forwards — more lead-in
    than tail, since the pick lands best with its setup — until it is about
    TARGET_SECS long, never past MAX_SECS and never across a scene gap.
    None when the target isn't in the list."""
    at = next((i for i, s in enumerate(sentences) if s["idx"] == target_idx), None)
    if at is None:
        return None
    lo = hi = at
    t0, t1 = sentences[at]["start"], sentences[at]["end"]

    def span(a, b):
        return sentences[b]["end"] - sentences[a]["start"]

    def can_back():
        return (lo > 0 and sentences[lo]["start"] - sentences[lo - 1]["end"] < SCENE_GAP_SECS
                and span(lo - 1, hi) <= MAX_SECS)

    def can_fwd():
        return (hi < len(sentences) - 1
                and sentences[hi + 1]["start"] - sentences[hi]["end"] < SCENE_GAP_SECS
                and span(lo, hi + 1) <= MAX_SECS)

    while span(lo, hi) < TARGET_SECS:
        before = t0 - sentences[lo]["start"]
        after = sentences[hi]["end"] - t1
        back, fwd = can_back(), can_fwd()
        if back and (before <= BEFORE_SHARE * after or not fwd):
            lo -= 1
        elif fwd:
            hi += 1
        else:
            break
    return lo, hi


def cut_video(video_path, start, secs, out_path):
    """Cut [start, start+secs) of the video into a phone-sized mp4. Re-encoded
    (frame-exact start, small file, plays from byte 0)."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".part.mp4")
    # niced: the cutter must never starve the server's request threads
    cmd = ["nice", "-n", "15", ffmpeg_path(), "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{start:.3f}", "-i", str(video_path), "-t", f"{secs:.3f}",
           "-vf", f"scale=-2:'min({CLIP_HEIGHT},ih)'",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "96k", "-ac", "2",
           "-movflags", "+faststart", str(tmp)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg clip cut failed: {result.stderr.strip()[:300]}")
    tmp.replace(out_path)
    return out_path


def _defs_for(sentences, defs, extra=()):
    """The slice of the episode's dictionary a clip's popup can ask for: its
    tokens' lemmas, its phrases, and any compound key that reads off the
    window's text (surface or dictionary form)."""
    lemmas = {t.get("l") for s in sentences for t in s.get("tokens", [])} - {None}
    lemmas |= {p.get("canonical") for s in sentences for p in s.get("phrases", [])} - {None}
    lemmas |= set(extra)
    surface = "".join(t.get("s", "") for s in sentences for t in s.get("tokens", []))
    forms = "".join(t.get("l") or t.get("s", "") for s in sentences for t in s.get("tokens", []))
    return {k: v for k, v in defs.items()
            if k in lemmas or (len(k) > 1 and (k in surface or k in forms))}


def build_bundle(episode_id, pick, transcript, defs, meta=None):
    """The clip's json: (bundle, start, secs) — or None when the pick's
    sentence isn't in the transcript. `transcript` is the server's
    /transcript doc, `defs` its /definitions doc."""
    sents = [s for s in transcript.get("sentences", [])
             if s.get("start") is not None and s.get("end") is not None]
    sents.sort(key=lambda s: s["start"])
    w = window(sents, pick.get("sentence_idx"))
    if w is None:
        return None
    lo, hi = w
    start = max(0.0, sents[lo]["start"] - LEAD_PAD)
    end = sents[hi]["end"] + TAIL_PAD
    lines = []
    for s in sents[lo:hi + 1]:
        line = {k: v for k, v in s.items() if k not in ("start", "end")}
        line["start"] = round(s["start"] - start, 3)   # clip-relative
        line["end"] = round(s["end"] - start, 3)
        line["at"] = s["start"]                        # episode time
        lines.append(line)
    patterns = {g["pattern"] for s in lines for g in s.get("grammar", []) if g.get("pattern")}
    points = transcript.get("grammar_points") or {}
    bundle = {
        "id": clip_id(episode_id, pick["sentence_idx"]),
        "episode_id": episode_id,
        "sentence_idx": pick["sentence_idx"],
        "start": round(start, 3), "end": round(end, 3),
        "secs": round(end - start, 3),
        # every word this clip is in the feed for (the pick's, plus any ★ /
        # should-know word targeted at the same line later)
        "lemmas": [pick["lemma"]],
        "pick": {k: pick.get(k) for k in
                 ("lemma", "reading", "sentence_furigana", "english", "notes", "context")},
        "sentences": lines,
        "grammar_points": {p: points[p] for p in patterns if p in points},
        "defs": _defs_for(lines, defs, extra=[pick.get("lemma")]),
        **(meta or {}),
    }
    return bundle, start, end - start


def load_picks(cfg, episode_id):
    path = episode_dir(cfg, episode_id) / "picks.json"
    if not path.exists():
        return []
    picks = read_json(path)
    return [p for p in picks if isinstance(p, dict)
            and isinstance(p.get("sentence_idx"), int) and p.get("lemma")]


def heard(coverage, watched, episode_id, t):
    """Has the line at episode time `t` played? From the played ranges when
    the episode has recorded sittings; the finished flag when it has none
    (an episode watched before ranges were kept)."""
    c = coverage.get(episode_id)
    if c is None:
        return episode_id in watched
    return lc._plays_at(c["ranges"], t) > 0


def cut_episode(cfg, episode_id, video_path, transcript_of, defs_of, meta=None,
                only_heard=None, log=lambda m: None):
    """Cut every pick of one episode that has no clip yet. `transcript_of` /
    `defs_of` are called (once, lazily) for the server's docs. `only_heard`,
    when given, is a predicate on the pick's episode time: picks it rejects
    are left for a later sweep. Returns the number cut."""
    picks = load_picks(cfg, episode_id)
    todo = [p for p in picks if not all(x.exists() for x in
                                        clip_paths(cfg, episode_id, p["sentence_idx"]))]
    if not todo:
        return 0
    transcript = transcript_of(episode_id)
    at = {s["idx"]: s.get("start") for s in transcript.get("sentences", [])}
    if only_heard is not None:
        todo = [p for p in todo if at.get(p["sentence_idx"]) is not None
                and only_heard(at[p["sentence_idx"]])]
        if not todo:
            return 0
    defs = defs_of(episode_id)
    n = 0
    for p in todo:
        built = build_bundle(episode_id, p, transcript, defs, meta)
        if built is None:
            continue
        bundle, start, secs = built
        mp4, js = clip_paths(cfg, episode_id, p["sentence_idx"])
        try:
            cut_video(video_path, start, secs, mp4)
        except RuntimeError as e:
            log(f"clip {bundle['id']}: {e}")
            continue
        write_json(js, bundle)   # written last: json present = clip complete
        n += 1
    if n:
        refresh_index(cfg)
    return n


# --- index: one small file the feed reads instead of every bundle ------------

def _index_path(cfg):
    return clips_root(cfg) / "index.json"


def refresh_index(cfg):
    """Rebuild <clips>/index.json from the bundles on disk."""
    root = clips_root(cfg)
    with _index_lock:
        entries = []
        for js in sorted(root.glob("*/*.json")):
            if not js.with_suffix(".mp4").exists():
                continue
            try:
                b = read_json(js)
                target = next((x for x in b["sentences"] if x["idx"] == b["sentence_idx"]), None)
                entries.append({
                    "id": b["id"], "episode_id": b["episode_id"],
                    "sentence_idx": b["sentence_idx"],
                    "lemmas": b.get("lemmas") or [b["pick"]["lemma"]],
                    "at": target["at"] if target else b["start"], "secs": b["secs"]})
            except (ValueError, KeyError, TypeError):
                continue
        root.mkdir(parents=True, exist_ok=True)
        write_json(_index_path(cfg), entries)
        return entries


def load_index(cfg):
    path = _index_path(cfg)
    if not path.exists():
        return refresh_index(cfg) if clips_root(cfg).exists() else []
    try:
        return read_json(path)
    except ValueError:
        return refresh_index(cfg)


# --- clips for the standing lists (★ want-to-learn, should-know) ---------------

def _targets_path(cfg):
    return clips_root(cfg) / "targets.json"


def load_targets(cfg):
    """{lemma: {"clips": [clip id…], "tried": [[episode_id, t]…]}} — what the
    sweep has already cut (or failed to place) for each listed word."""
    path = _targets_path(cfg)
    if not path.exists():
        return {}
    try:
        return read_json(path)
    except ValueError:
        return {}


def target_words(cfg, conn):
    """The words the feed goes looking for lines for: ★ + should-know.
    (Also leaves the feed's ledger snapshot warm.)"""
    snap = ledger_snapshot(cfg, conn, fresh=True)
    return set(snap["interest"]) | set(snap["should"])


def plan_targets(cfg, conn, coverage, watched, has_video):
    """{episode_id: [(lemma, t)…]} — the lines to cut next for the listed
    words: for each word still short of TARGET_CLIPS_PER_WORD, its heard
    occurrences in episodes whose video can be read, easiest line first (the
    fewest other unknown words), one per episode, skipping what was tried."""
    words = target_words(cfg, conn)
    bad = flagged(conn)
    # a thumbed-down clip no longer counts as one of its word's clips
    state = {w: {**st, "clips": [c for c in st.get("clips", []) if c not in bad]}
             for w, st in load_targets(cfg).items()}
    words = [w for w in words
             if len(state.get(w, {}).get("clips", [])) < TARGET_CLIPS_PER_WORD]
    plan = {}
    for i in range(0, len(words), 400):
        chunk = words[i:i + 400]
        rows = conn.execute(
            "SELECT lemma, episode_id, context FROM evidence WHERE source = 'exposure' "
            "AND kind = 'word' AND episode_id IS NOT NULL AND lemma IN (%s)"
            % ",".join("?" * len(chunk)), chunk).fetchall()
        by_word = {}
        for r in rows:
            try:
                ctx = json.loads(r["context"] or "{}")
            except ValueError:
                continue
            t = ctx.get("t")
            if not isinstance(t, (int, float)):
                continue
            # ties broken at random, so one show doesn't supply every word
            by_word.setdefault(r["lemma"], []).append(
                (ctx.get("other_unknown_count") or 0, random.random(),
                 r["episode_id"], float(t)))
        for w, cands in by_word.items():
            st = state.get(w, {})
            have = {c.split(":")[0] for c in st.get("clips", [])}
            tried = {(e, round(t, 1)) for e, t in st.get("tried", [])}
            need = TARGET_CLIPS_PER_WORD - len(st.get("clips", []))
            for _n, _r, ep, t in sorted(cands):
                if need <= 0:
                    break
                if ep in have or (ep, round(t, 1)) in tried:
                    continue
                if not heard(coverage, watched, ep, t) or not has_video(ep):
                    continue
                plan.setdefault(ep, []).append((w, t))
                have.add(ep)
                need -= 1
    return plan


def _line_with(sentences, lemma, t):
    """The sentence carrying `lemma` at episode time `t` (the gates may have
    re-split lines since the exposure was recorded, so match on time)."""
    best = None
    for s in sentences:
        if s.get("start") is None or s.get("end") is None:
            continue
        if not any(tok.get("l") == lemma for tok in s.get("tokens", [])):
            continue
        gap = 0.0 if s["start"] - 1.5 <= t <= s["end"] + 1.5 else min(
            abs(s["start"] - t), abs(s["end"] - t))
        if gap <= 4.0 and (best is None or gap < best[0]):
            best = (gap, s)
    return best[1] if best else None


def cut_targets(cfg, episode_id, items, video_path, transcript_of, defs_of,
                meta=None, log=lambda m: None):
    """Cut (or reuse) one clip per (lemma, t) in `items` for this episode and
    record the outcome in targets.json. Returns the number of clips cut."""
    transcript = transcript_of(episode_id)
    defs = None
    state = load_targets(cfg)
    n = 0
    for lemma, t in items:
        st = state.setdefault(lemma, {"clips": [], "tried": []})
        st["tried"].append([episode_id, round(t, 1)])
        line = _line_with(transcript.get("sentences", []), lemma, t)
        if line is None:
            continue
        mp4, js = clip_paths(cfg, episode_id, line["idx"])
        if mp4.exists() and js.exists():   # the line is a clip already: join it
            b = read_json(js)
            if lemma not in b.setdefault("lemmas", [b["pick"]["lemma"]]):
                b["lemmas"].append(lemma)
                write_json(js, b)
        else:
            tok = next(k for k in line["tokens"] if k.get("l") == lemma)
            pick = {"sentence_idx": line["idx"], "lemma": lemma, "reading": tok.get("r")}
            if defs is None:
                defs = defs_of(episode_id)
            built = build_bundle(episode_id, pick, transcript, defs, meta)
            if built is None:
                continue
            bundle, start, secs = built
            try:
                cut_video(video_path, start, secs, mp4)
            except RuntimeError as e:
                log(f"clip {bundle['id']}: {e}")
                continue
            write_json(js, bundle)
            n += 1
        st["clips"].append(clip_id(episode_id, line["idx"]))
    clips_root(cfg).mkdir(parents=True, exist_ok=True)
    write_json(_targets_path(cfg), state)
    refresh_index(cfg)
    return n


# --- the feed ------------------------------------------------------------------

def shown_log(conn):
    """{clip id: [ISO ts…]} — every time a clip was on screen (the phone's
    `clip` events), oldest first."""
    out = {}
    for r in conn.execute(
            "SELECT ts, data FROM behavior_events WHERE kind = 'clip' ORDER BY ts"):
        try:
            cid = json.loads(r["data"]).get("clip")
        except ValueError:
            continue
        if cid:
            out.setdefault(cid, []).append(r["ts"])
    return out


def flagged(conn):
    """Clip ids the user thumbed down (the phone's 👎): out of the rotation
    for good. The files stay — a pick's clip that vanished would be re-cut."""
    out = set()
    for r in conn.execute("SELECT data FROM behavior_events WHERE kind = 'clip_flag'"):
        try:
            cid = json.loads(r["data"]).get("clip")
        except ValueError:
            continue
        if cid:
            out.add(cid)
    return out


def known_since(conn, lemmas):
    """{lemma: ISO ts it last turned known} from the status log."""
    out = {}
    lemmas = list(lemmas)
    for i in range(0, len(lemmas), 400):
        chunk = lemmas[i:i + 400]
        for r in conn.execute(
                "SELECT lemma, MAX(ts) AS ts FROM status_log WHERE kind = 'word' "
                "AND to_status = 'known' AND lemma IN (%s) GROUP BY lemma"
                % ",".join("?" * len(chunk)), chunk):
            out[r["lemma"]] = r["ts"]
    return out


def _dt(iso):
    from datetime import datetime, timezone
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def fade_when(known_at, shows, fade_days=FADE_DAYS):
    """When a known word's clip is next due on the fade-out schedule — a
    datetime, or None once it has retired. `known_at` is when the word turned
    known (None = known since before the log: retired), `shows` every time
    one of its clips was shown (ISO, any order)."""
    from datetime import timedelta
    if not known_at:
        return None
    t0 = _dt(known_at)
    after = sorted(_dt(x) for x in shows if _dt(x) > t0)
    if len(after) >= len(fade_days):
        return None
    return (after[-1] if after else t0) + timedelta(days=fade_days[len(after)])


def fade_due(known_at, shows, now, fade_days=FADE_DAYS):
    """Where a known word's clip stands on the fade-out schedule:
    "due" / "wait" / "retired" (fade_when says when)."""
    at = fade_when(known_at, shows, fade_days)
    return "retired" if at is None else "due" if now >= at else "wait"


_snap = {"at": 0.0, "key": None, "v": None, "busy": False}
SNAPSHOT_TTL = 120.0   # seconds before a ledger snapshot is refreshed


def _compute_snapshot(cfg, conn):
    return {"known": lc.known_words(conn), "unknown": lc.marked_unknown(conn),
            "interest": lc.active_interest(conn),
            "should": lc.should_know(conn, cfg.get("should_know_window", 100)),
            "confirm": lc.confirm_words(conn)}


def ledger_snapshot(cfg, conn, fresh=False):
    """The ledger lists the feed reads — known / ✗'d / ★ / should-know /
    think-you-know. Together they cost seconds on the live ledger
    (2026-11-29: 4.4 s per feed, over the phone's 6 s limit while the cutter
    ran), so a request never computes them when any snapshot exists: it is
    served the one in hand and, past SNAPSHOT_TTL, a background thread
    replaces it. The phone repaints its own fresh marks locally anyway.
    `fresh` computes now, on the caller's thread (the sweep, the CLI)."""
    import time
    key = str(cfg.get("ledger_db"))
    have = _snap["v"] is not None and _snap["key"] == key
    if fresh or not have:
        v = _compute_snapshot(cfg, conn)
        _snap.update(at=time.time(), key=key, v=v)
        return v
    if time.time() - _snap["at"] >= SNAPSHOT_TTL and not _snap["busy"]:
        _snap["busy"] = True

        def refresh():
            try:
                c = lc.open_db(cfg["ledger_db"])
                try:
                    v = _compute_snapshot(cfg, c)
                finally:
                    c.close()
                if _snap["key"] == key:
                    _snap.update(at=time.time(), v=v)
            except Exception as e:
                print(f"clip snapshot refresh failed: {str(e)[:200]}", file=sys.stderr)
            finally:
                _snap["busy"] = False
        threading.Thread(target=refresh, name="clip-snapshot", daemon=True).start()
    return _snap["v"]


def servable(cfg, conn, now=None, snap=None, horizon_days=0):
    """Index entries the feed may show right now, each stamped with `focus`
    (the word it is being shown for) and `phase`: "learn" while any of its
    words is not known, "fade" when all are known and one is due. With
    `horizon_days`, fade-outs coming due within that many days are listed
    too, stamped `due_at` (ISO) — not to be shown before then (the phone
    keeps them so they are there when their day comes)."""
    from datetime import datetime, timedelta, timezone
    now = now or datetime.now(timezone.utc)
    snap = snap or ledger_snapshot(cfg, conn, fresh=True)
    known = snap["known"] - snap["unknown"]
    coverage = lc.load_coverage(conn)
    watched = {r["id"] for r in conn.execute("SELECT id FROM episodes WHERE watched = 1")}
    bad = flagged(conn)
    index = [e for e in load_index(cfg)
             if e["id"] not in bad and heard(coverage, watched, e["episode_id"], e["at"])]
    shown = shown_log(conn)
    by_word = {}   # lemma → every showing of any of its clips
    for e in index:
        for w in e["lemmas"]:
            by_word.setdefault(w, []).extend(shown.get(e["id"], []))
    since = known_since(conn, {w for e in index for w in e["lemmas"] if w in known})
    out = []
    for e in index:
        open_ = [w for w in e["lemmas"] if w not in known]
        if open_:
            out.append({**e, "focus": open_[0], "phase": "learn"})
            continue
        when = sorted((at, w) for w in e["lemmas"]
                      for at in [fade_when(since.get(w), by_word.get(w, []))] if at)
        if not when:
            continue   # every word retired
        at, w = when[0]
        if at <= now:
            out.append({**e, "focus": w, "phase": "fade"})
        elif horizon_days and at <= now + timedelta(days=horizon_days):
            out.append({**e, "focus": w, "phase": "fade",
                        "due_at": at.isoformat().replace("+00:00", "Z")})
    return out


def order(entries, shown, interest=(), rng=None):
    """Feed order: clips never shown and fade-outs that have come due lead,
    then the least shown; a starred word's clip leads its group; otherwise
    shuffled. Neighbours come from different episodes, and a word is not
    repeated back to back, where the pool allows it."""
    rng = rng or random.Random()
    interest = set(interest)

    def key(e):
        n = 0 if e.get("phase") == "fade" else len(shown.get(e["id"], []))
        return (n, e.get("focus") not in interest, rng.random())

    pool = sorted(entries, key=key)
    out = []
    while pool:
        last = out[-1] if out else None
        i = next((i for i, e in enumerate(pool[:12]) if last is None or (
            e["episode_id"] != last["episode_id"] and e.get("focus") != last.get("focus"))), 0)
        out.append(pool.pop(i))
    return out


def _serve(cfg, snap, chosen, pool):
    """The feed answer for the index entries `chosen`: their bundles with
    `focus`, `why`, `due_at` (a fade-out not due yet) and each token's known
    flag as of now, plus the standing lists narrowed to these clips."""
    interest, should = snap["interest"], snap["should"]
    known, unknown = snap["known"], snap["unknown"]
    clips, here = [], set()
    for e in chosen:
        mp4, js = clip_paths(cfg, e["episode_id"], e["sentence_idx"])
        if not (mp4.exists() and js.exists()):
            continue
        b = read_json(js)
        for s in b["sentences"]:
            for t in s.get("tokens", []):
                lemma = t.get("l")
                if lemma is None:
                    continue
                here.add(lemma)
                if lemma in unknown:
                    t["k"] = False
                elif lemma in known:
                    t["k"] = True
        b["focus"] = e["focus"]
        b["why"] = ("fade" if e["phase"] == "fade" else "interest" if e["focus"] in interest
                    else "should_know" if e["focus"] in should else "pick")
        if e.get("due_at"):
            b["due_at"] = e["due_at"]
        clips.append(b)
    return {"clips": clips, "pool": pool,
            "lists": {"interest": sorted(interest & here),
                      "confirm": sorted(snap["confirm"] & here),
                      "should_know": [l for l in should if l in here]},
            "at": lc.now_iso()}


def feed(cfg, conn, limit=FEED_SIZE, rng=None, now=None):
    """What GET /clips answers: `{clips: [bundle…], pool, lists}` — the next
    `limit` clips in feed order. Each bundle carries `focus` (the word it is
    shown for), `why` ("interest" ★ / "should_know" / "pick" / "fade") and
    its tokens' known flags as of now; `lists` are the standing lists
    (think-you-know / ★ / should-know) narrowed to the words on these clips."""
    snap = ledger_snapshot(cfg, conn)
    entries = servable(cfg, conn, now, snap)
    chosen = order(entries, shown_log(conn), snap["interest"], rng)[:limit]
    return _serve(cfg, snap, chosen, len(entries))


SYNC_HORIZON_DAYS = 7    # fade-outs due within this long ride along to the phone
SYNC_SOON_SHARE = 0.25   # …in at most this share of the phone's budget


def sync(cfg, conn, have=(), limit=100, rng=None, now=None):
    """What POST /clips/sync answers: the set of clips the phone should be
    holding — at most `limit` — in the shape of the feed, each clip by name
    only (SYNC_KEYS). `have` are the
    clips it holds and has not shown yet. The set, in the order the budget
    is spent:

      1. what it holds that is still worth showing (so a sync tops the set
         up instead of swapping it for another random draw of the unseen);
      2. fade-outs due now;
      3. fade-outs coming due within SYNC_HORIZON_DAYS, soonest first, each
         stamped `due_at` — on the phone before their day, shown from it on;
      4. the feed's next clips.

    The phone removes every file the answer does not name: clips it has
    shown, clips thumbed down, clips whose word turned known (they come back
    under 3 when their day nears) or retired."""
    snap = ledger_snapshot(cfg, conn)
    entries = servable(cfg, conn, now, snap, horizon_days=SYNC_HORIZON_DAYS)
    ready = order([e for e in entries if not e.get("due_at")],
                  shown_log(conn), snap["interest"], rng)
    soon = sorted((e for e in entries if e.get("due_at")), key=lambda e: e["due_at"])
    have, limit = set(have), max(0, limit)
    picked = []

    def take(group, cap=None):
        ids = {e["id"] for e in picked}
        room = limit - len(picked) if cap is None else min(cap, limit - len(picked))
        for e in group:
            if room <= 0:
                break
            if e["id"] not in ids:
                picked.append(e)
                ids.add(e["id"])
                room -= 1

    take([e for e in ready if e["id"] in have])
    take([e for e in ready if e["phase"] == "fade"])
    # one clip a word: showing it moves the word's whole schedule on
    words, one_each = set(), []
    for e in soon:
        if e["focus"] not in words:
            words.add(e["focus"])
            one_each.append(e)
    take([e for e in one_each if e["id"] in have] + one_each, cap=int(limit * SYNC_SOON_SHARE))
    take(ready)
    ids = {e["id"] for e in picked}
    chosen = [e for e in ready if e["id"] in ids] + [e for e in soon if e["id"] in ids]
    full = _serve(cfg, snap, chosen, len(ready))
    # names only — the phone asks for the bundles it lacks (`bundles`): a
    # thousand of them in one answer is ~50 MB
    full["clips"] = [{k: b[k] for k in SYNC_KEYS if k in b} for b in full["clips"]]
    return full


SYNC_KEYS = ("id", "episode_id", "sentence_idx", "focus", "why", "due_at")


def bundles(cfg, conn, ids, now=None):
    """What POST /clips/bundles answers: the feed bundles of the clips `ids`
    (those still in the set `sync` draws from), as GET /clips gives them."""
    snap = ledger_snapshot(cfg, conn)
    want = set(ids)
    entries = [e for e in servable(cfg, conn, now, snap, horizon_days=SYNC_HORIZON_DAYS)
               if e["id"] in want]
    return _serve(cfg, snap, entries, len(entries))


def status(cfg, conn):
    index = load_index(cfg)
    ok = servable(cfg, conn)
    size = sum(p.stat().st_size for p in clips_root(cfg).glob("*/*.mp4")) if clips_root(cfg).exists() else 0
    return {"cut": len(index), "servable": len(ok), "flagged": len(flagged(conn)),
            "learn": sum(1 for e in ok if e["phase"] == "learn"),
            "fade_due": sum(1 for e in ok if e["phase"] == "fade"),
            "listed_words_with_clips": sum(1 for v in load_targets(cfg).values() if v.get("clips")),
            "episodes": len({e["episode_id"] for e in index}),
            "mb": round(size / 1e6, 1)}


def uncut(cfg, jobs):
    """{episode_id: [missing, picks]} — staged standalone videos some of whose
    picks have no clip yet. These are the ones that cannot wait: the video is
    deleted the night after it is watched. (A pick whose line cannot be
    placed in the transcript is never cut and stays listed.)"""
    out = {}
    for j in jobs:
        ep = j.get("episode_id")
        if (not ep or j.get("kind") != "episode" or j.get("light") or j.get("series")
                or j.get("state") != "staged"):
            continue
        picks = load_picks(cfg, ep)
        missing = sum(1 for p in picks if not all(
            x.exists() for x in clip_paths(cfg, ep, p["sentence_idx"])))
        if missing:
            out[ep] = [missing, len(picks)]
    return out


def request_sweep(cfg, timeout=3600):
    """Ask the running server to sweep now and wait for it (POST
    /clips/sweep). The server does the cutting — it owns the transcripts'
    readers and the one-sweep-at-a-time lock. Returns the number cut."""
    import urllib.request
    from server.app import resolve_host
    srv = cfg.get("server") or {}
    url = f"http://{resolve_host(srv.get('host', 'tailscale'))}:{srv.get('port', 8321)}/clips/sweep"
    req = urllib.request.Request(url, data=b"", method="POST")
    if srv.get("token"):
        req.add_header("Authorization", f"Bearer {srv['token']}")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["cut"]


def _staged_uncut(cfg):
    from server import jobqueue as q
    qconn = q.open_queue(Path(cfg["work_dir"]).expanduser() / "queue.db")
    try:
        return uncut(cfg, q.list_jobs(qconn))
    finally:
        qconn.close()


def main(argv=None):
    import argparse
    from lib_config import load_config
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("status", "feed", "reindex", "sweep", "uncut"))
    args = ap.parse_args(argv)
    cfg = load_config()
    conn = lc.open_db(cfg["ledger_db"])
    if args.cmd == "status":
        print(json.dumps(status(cfg, conn), ensure_ascii=False, indent=1))
    elif args.cmd == "uncut":
        print(json.dumps(_staged_uncut(cfg), ensure_ascii=False))
    elif args.cmd == "sweep":
        try:
            cut = request_sweep(cfg)
        except Exception as e:
            print(json.dumps({"error": f"server sweep failed: {str(e)[:200]}",
                              "uncut": _staged_uncut(cfg)}, ensure_ascii=False))
            sys.exit(1)
        st = status(cfg, conn)
        print(json.dumps({"cut": cut, "total": st["cut"], "servable": st["servable"],
                          "uncut": _staged_uncut(cfg)}, ensure_ascii=False))
    elif args.cmd == "reindex":
        print(len(refresh_index(cfg)), "clips indexed")
    else:
        f = feed(cfg, conn)
        for b in f["clips"]:
            print(f"{b['id']:32} {b['secs']:5.1f}s  {b['why']:11} {b['focus']}  {b['pick'].get('english') or ''}")
        print(f"pool {f['pool']}")


if __name__ == "__main__":
    main()
