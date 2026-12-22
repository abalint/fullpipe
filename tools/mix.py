#!/usr/bin/env python3
"""mix — which videos to send next, decided from what was done with the last ones.

`/recommend`'s judge finds candidates and vouches for their quality (real
voice, speech, craft). It does NOT decide what the user is in the mood for:
this tool does, from behaviour alone, every pass, with no prose in between.

How it works
    reward      every video sent gets a number in [0, 1] once the user has
                dealt with it: thumbed up / replayed ≈ 1, finished ≈ 0.7,
                dropped part-way ≈ 0.35, dropped early / thumbed down ≈ 0.1,
                deleted without being played = 0 (deleted after a look counts
                as dropped where it was dropped, at once). Unplayed and still waiting
                = no evidence yet.
    features    what curation recorded about the video: genre, format, the
                two together, its topic tags, the channel, the channel's
                presenter profile (solo / duo / ensemble, energy), audio or
                video — plus how it was found (a sideways step from a watched
                video, a feed, a keyword search) and how that starting video
                fared.
    model       ONE regression over all of it, fitted fresh each run, recent
                weeks counting most (half-life 21 days). Fitted jointly, so
                blame goes where it explains the most: when a tech review
                is deleted and other tech reviews were liked, the miss lands
                on that channel, not on tech reviews. A video can be bad
                without its kind being unwanted. The channel term is the
                loosest in the model for exactly that reason.
    choice      Thompson sampling: draw one plausible version of the model
                from its uncertainty, score every candidate with it, take
                the best. A channel, topic or kind never seen before gets
                its own wide draw — that is all the exploring there is.
    variety     every time a kind is taken its siblings are discounted, and
                everything still unwatched on the phone counts as already
                taken. So a slate cannot fill with one shape, a channel
                cannot appear every day, and a kind that was just sent is
                not sent again until the user has shown what he does with it.
    two shelves the unwatched stock is kept above a floor of audio hours and
                a floor of video hours (config `mix.audio_min_hours`,
                `mix.video_min_hours`).

Nothing here names a genre, a channel or a topic. There are no lanes and no
quotas; a statement by the user can be entered as a few fading observations
(`nudge`), which behaviour then confirms or overrides.

CLI
    python -m tools.mix state [--hours H]       what it believes, what is on the
                                                phone, what to go looking for
    python -m tools.mix choose --hours H --candidates FILE [--dry-run]
                                                pick the slate from a judged longlist
    python -m tools.mix why <episode id>        what the model made of one video
    python -m tools.mix nudge <feature> <up|down> [--weight W] [--note TEXT]
    python -m tools.mix backtest                how well past beliefs predicted
                                                what then happened

Candidate file: a JSON list of
    {"id": "<video id>", "title": …, "channel": …, "channel_id": …,
     "minutes": 42, "genre": "review", "format": "voiceover",
     "topics": ["smartphones", "samsung"], "cast": "single", "audio": false}
`genre` / `format` / `topics` use the labels curation uses (`state` prints
the ones in use); `cast` = single | duo | ensemble | narration; `audio` = it
can be followed with the screen off.
"""

import argparse
import collections
import json
import math
import random
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc  # noqa: E402
from tools import engage  # noqa: E402

DAY = 86400.0
HALF_LIFE_DAYS = 21.0
MIN_SECS = 300            # shorter than this is a news clip, not a pick
SETTLE_DAYS = 2           # a started-but-unfinished video may still be finished
RECENT_SENT_WEIGHT = 0.25  # a video dealt with this week still counts a little as "had some"

# How far each kind of feature is allowed to move the odds (prior variance of
# its weight). The channel is the loosest: one video's fate is first of all
# about that video and its maker, and only then about its kind.
VARIANCE = {"c": 1.5, "gf": 0.5, "g": 0.4, "t": 0.4, "f": 0.3, "e": 0.4,
            "p": 0.2, "m": 0.15, "via": 1.0}
# What one more video of the same kind is worth, per feature it shares with
# something already taken or still unwatched.
REPEAT = {"c": 0.35, "gf": 0.7, "g": 0.75, "f": 0.85, "t": 0.85}

AUDIO_FORMATS = {"radio", "podcast", "audio-only", "audio-drama", "audiobook",
                 "audiobook-reading", "narration"}
AUDIO_GENRES = {"talk-radio", "podcast", "audio-drama", "audiobook"}
FORMAT_ALIASES = {"talk radio": "radio", "radio talk": "radio", "talk-radio": "radio"}
STAR = {1: 0.0, 2: 0.15, 3: 0.5, 4: 0.85, 5: 1.0}


def _norm(s, fmt=False):
    s = (s or "").strip().lower()
    return (FORMAT_ALIASES.get(s, s) if fmt else s) or "?"


def is_audio(genre, fmt):
    return _norm(fmt, True) in AUDIO_FORMATS or _norm(genre) in AUDIO_GENRES


def feats(item):
    """The feature keys an episode or candidate carries, as (group, key) pairs."""
    g, f = _norm(item.get("genre")), _norm(item.get("format"), True)
    audio = item.get("audio")
    if audio is None:
        audio = is_audio(g, f)
    out = [("m", "m:audio" if audio else "m:video")]
    if g != "?":
        out.append(("g", f"g:{g}"))
    if f != "?":
        out.append(("f", f"f:{f}"))
    if g != "?" and f != "?":
        out.append(("gf", f"gf:{g}/{f}"))
    ch = item.get("channel") or item.get("channel_id")
    if ch:
        out.append(("c", f"c:{ch}"))
    for t in dict.fromkeys(_norm(t) for t in (item.get("topics") or [])):
        if t != "?":
            out.append(("t", f"t:{t}"))
    if item.get("cast"):
        out.append(("p", f"p:cast={_norm(item['cast'])}"))
    if item.get("energy"):
        try:
            e = int(item["energy"])
            out.append(("p", f"p:energy={'low' if e <= 2 else 'mid' if e == 3 else 'high'}"))
        except (TypeError, ValueError):
            pass
    if item.get("edge"):
        # how it was found, and whether the channel was new at the time:
        # "related|new" is a sideways step from something already watched
        out.append(("e", f"e:{item['edge']}|{'new' if item.get('new_channel') else 'known'}"))
    return out


def shelf(item):
    return "audio" if ("m", "m:audio") in feats(item) else "video"


def reward(r, now):
    """[0, 1] for a video the user has dealt with, None while there is nothing
    to read yet. Thumbs outrank what the player saw, in either direction."""
    age = (now - r["t"]) / DAY if r.get("t") else 0.0
    base = None
    if r["removed_unwatched"]:
        base = 0.0
    elif r["started"]:
        if r["replayed"]:
            base = 1.0
        elif r["finished"]:
            base = 0.7
        elif age < SETTLE_DAYS and not r["skipped_out"] and not r.get("removed"):
            base = None             # may still be finished; a delete settles it at once
        elif r["completion"] < 0.3:
            base = 0.1
        else:
            base = 0.35
        if base is not None and r["skipped_out"] and not r["finished"]:
            base = min(base, 0.2)
    elif r["passed_over"] >= 5 and age >= 5:
        base = 0.3
    star = STAR.get(r.get("rating"))
    if star is None:
        return base
    if base is None:
        return star
    if r["rating"] <= 2:
        return min(base, star)
    if r["rating"] >= 4:
        return max(base, star)
    return (base + star) / 2


def _sig(z):
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


class Model:
    """Weighted ridge logistic regression of reward on the features, with a
    Laplace approximation of its uncertainty for Thompson sampling.

    rows   engage.outcomes rows, optionally enriched with topics / cast / energy
    edges  video id -> (edge, seed) from the discovery store
    """

    def __init__(self, rows, now, nudges=(), half_life=HALF_LIFE_DAYS, edges=None):
        import numpy as np
        self.np = np
        self.now = now
        self.edges = edges or {}
        self.channels = set()       # every channel ever sent
        self.by_video = {}          # video id -> reward, for the sideways credit
        self.count = collections.defaultdict(float)   # decayed evidence per feature
        self.liked = collections.defaultdict(float)
        data = []
        for r in sorted(rows, key=lambda r: r.get("t") or 0):
            if not r.get("t") or r["t"] > now or float(r.get("duration") or 0) < MIN_SECS:
                continue
            item = self._enrich(r, str(r["id"])[3:])
            ch = r.get("channel") or r.get("channel_id")
            if ch:
                self.channels.add(ch)
            y = reward(r, now)
            if y is None:
                continue
            w = 0.5 ** ((now - r["t"]) / DAY / half_life)
            self.by_video[str(r["id"])[3:]] = y
            fs = feats(item)
            for _, k in fs:
                self.count[k] += w
                self.liked[k] += w * y
            data.append((fs, item.get("via_y"), w, y, r))
        for n in nudges:        # a statement = a few fading observations on one feature
            ts = engage._ts(n.get("ts"))
            if ts is None or ts > now:
                continue
            w = float(n.get("weight", 3.0)) * 0.5 ** ((now - ts) / DAY / half_life)
            group = n["feature"].split(":", 1)[0]
            data.append(([(group, n["feature"])], None, w, 1.0 if n.get("direction") == "up" else 0.0, None))
            self.count[n["feature"]] += w
            self.liked[n["feature"]] += w * (1.0 if n.get("direction") == "up" else 0.0)
        self.examples = data
        tot = sum(w for _, _, w, _, _ in data)
        self.base = min(0.9, max(0.1, sum(w * y for _, _, w, y, _ in data) / tot)) if tot else 0.5
        self._fit()

    def _enrich(self, r, video_id):
        edge, seed = self.edges.get(video_id, (r.get("edge"), r.get("via")))
        ch = r.get("channel") or r.get("channel_id")
        item = {**r, "edge": edge, "new_channel": ch not in self.channels}
        if edge == "related" and seed in self.by_video:
            item["via_y"] = self.by_video[seed]
        return item

    def _vector(self, fs, via_y):
        x = self.np.zeros(len(self.index) + 2)
        x[0] = 1.0
        if via_y is not None:
            x[1] = via_y - self.base
        for _, k in fs:
            j = self.index.get(k)
            if j is not None:
                x[j] = 1.0
        return x

    def _fit(self):
        np = self.np
        keys = sorted({k for fs, *_ in self.examples for _, k in fs})
        self.index = {k: i + 2 for i, k in enumerate(keys)}
        self.group = {k: k.split(":", 1)[0] for k in keys}
        d = len(keys) + 2
        prec = np.zeros(d)
        prec[0] = 1e-3
        prec[1] = 1.0 / VARIANCE["via"]
        for k, j in self.index.items():
            prec[j] = 1.0 / VARIANCE.get(self.group[k], 0.3)
        self.w = np.zeros(d)
        self.w[0] = math.log(self.base / (1 - self.base))
        if not self.examples:
            self.cov = np.diag(1.0 / prec)
            return
        X = np.array([self._vector(fs, v) for fs, v, *_ in self.examples])
        sw = np.array([w for _, _, w, _, _ in self.examples])
        y = np.array([yy for _, _, _, yy, _ in self.examples])
        for _ in range(30):
            p = 1.0 / (1.0 + np.exp(-np.clip(X @ self.w, -30, 30)))
            grad = X.T @ (sw * (p - y)) + prec * self.w
            H = (X * (sw * p * (1 - p))[:, None]).T @ X + np.diag(prec)
            step = np.linalg.solve(H, grad)
            self.w = self.w - step
            if float(np.abs(step).max()) < 1e-6:
                break
        p = 1.0 / (1.0 + np.exp(-np.clip(X @ self.w, -30, 30)))
        H = (X * (sw * p * (1 - p))[:, None]).T @ X + np.diag(prec)
        self.cov = np.linalg.inv(H)

    def effect(self, key):
        j = self.index.get(key)
        return float(self.w[j]) if j is not None else 0.0

    def sample(self, rng):
        """One plausible version of the model. Features it has never seen get
        their own draw from the prior, remembered so siblings share it."""
        np = self.np
        seed = rng.getrandbits(32)
        w = np.random.default_rng(seed).multivariate_normal(self.w, self.cov, method="svd")
        fresh = {}

        def score(item):
            item = self._enrich(item, item.get("id"))
            z = w[0]
            if item.get("via_y") is not None:
                z += w[1] * (item["via_y"] - self.base)
            for group, k in feats(item):
                j = self.index.get(k)
                if j is not None:
                    z += w[j]
                else:
                    if k not in fresh:
                        fresh[k] = rng.gauss(0.0, math.sqrt(VARIANCE.get(group, 0.3)))
                    z += fresh[k]
            return _sig(z)
        return score

    def expect(self, item):
        """(expected reward, why) under the fitted model."""
        item = self._enrich(item, item.get("id"))
        z = float(self.w[0])
        why = []
        if item.get("via_y") is not None:
            c = float(self.w[1]) * (item["via_y"] - self.base)
            z += c
            why.append({"on": "sideways from a watched video", "its_reward": round(item["via_y"], 2),
                        "pull": round(c, 2)})
        for _, k in feats(item):
            j = self.index.get(k)
            if j is None:
                why.append({"on": k, "pull": 0.0, "new": True})
                continue
            z += float(self.w[j])
            why.append({"on": k, "pull": round(float(self.w[j]), 2),
                        "seen": round(self.count[k], 1)})
        why.sort(key=lambda x: -abs(x["pull"]))
        return _sig(z), why


def exposure_from(items, weight=1.0, into=None):
    exp = into if into is not None else collections.defaultdict(float)
    for it in items:
        for group, key in feats(it):
            if group in REPEAT:
                exp[key] += weight
    return exp


def discount(item, exp):
    d = 1.0
    for group, key in feats(item):
        if group in REPEAT and exp.get(key):
            d *= REPEAT[group] ** exp[key]
    return d


def choose(model, candidates, hours, stock=(), recent=(), audio_min=0.0, video_min=0.0,
           rng=None, overshoot=1.3):
    """Thompson draw + diminishing returns, until `hours` are filled and the
    unwatched stock has its floor of audio and of video. Returns the picks in
    the order they were taken."""
    rng = rng or random.Random()
    exp = exposure_from(stock)
    exposure_from(recent, RECENT_SENT_WEIGHT, exp)
    have = {"audio": 0.0, "video": 0.0}
    for it in stock:
        have[shelf(it)] += float(it.get("minutes") or 0) / 60
    score = model.sample(rng)
    pool = [{"cand": c, "draw": score(c), "shelf": shelf(c)} for c in candidates]
    picks, total = [], 0.0
    floors = {"audio": audio_min, "video": video_min}
    while pool:
        short = {s: floors[s] - have[s] for s in floors if have[s] < floors[s]
                 and any(p["shelf"] == s for p in pool)}
        if total >= hours and not short:
            break
        if total >= hours * overshoot:
            break
        eligible = pool
        if short:
            need = max(short, key=short.get)
            eligible = [p for p in pool if p["shelf"] == need]
        best = max(eligible, key=lambda p: p["draw"] * discount(p["cand"], exp))
        pool.remove(best)
        c = best["cand"]
        h = float(c.get("minutes") or 0) / 60
        expected, why = model.expect(c)
        enriched = model._enrich(c, c.get("id"))
        picks.append({
            "id": c["id"], "title": c.get("title"), "channel": c.get("channel"),
            "genre": _norm(c.get("genre")), "format": _norm(c.get("format"), True),
            "topics": c.get("topics") or [], "cast": c.get("cast"),
            "shelf": best["shelf"], "minutes": c.get("minutes"),
            "found_by": f"{enriched.get('edge') or '?'}|{'new' if enriched['new_channel'] else 'known'}",
            "expected": round(expected, 2), "draw": round(best["draw"], 2),
            "repeat_discount": round(discount(c, exp), 2),
            "why": why[:6],
        })
        exposure_from([c], 1.0, exp)
        have[best["shelf"]] += h
        total += h
    return {"hours": round(total, 2), "shelves_after": {k: round(v, 2) for k, v in have.items()},
            "picks": picks, "left_out": len(pool)}


# ---- reading the world ------------------------------------------------------

def _paths(cfg):
    wd = Path(cfg["work_dir"])
    return wd / "mix-picks.jsonl", wd / "mix-nudges.jsonl"


def _jsonl(path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def load_edges(cfg):
    path = Path(cfg["work_dir"]) / "discover.db"
    if not path.exists():
        return {}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT video_id, edge, seed FROM candidates")}
    finally:
        conn.close()


def _labels(cfg):
    """Labels given at choice time, by episode id — a pick is on the phone's
    shelf (and can be deleted) before curation has written anything to the ledger."""
    out = {}
    for line in _jsonl(_paths(cfg)[0]):
        for p in line.get("picks", []):
            out["yt_" + p["id"]] = p
    return out


def curated(conn):
    """What curation recorded, by episode id: topics, and the channel's
    presenter profile (cast, energy). Plain reads."""
    profiles = {}
    for r in conn.execute("SELECT channel_id, channel, profile FROM channels WHERE profile IS NOT NULL"):
        try:
            p = json.loads(r[2] or "{}")
        except ValueError:
            continue
        for key in (r[0], r[1]):
            if key:
                profiles[key] = p
    out = {}
    for r in conn.execute("SELECT id, title, genre, format, channel, channel_id, metadata FROM episodes"):
        try:
            m = json.loads(r[6] or "{}")
        except ValueError:
            m = {}
        p = profiles.get(r[5]) or profiles.get(r[4]) or {}
        out[r[0]] = {"title": r[1], "genre": r[2], "format": r[3], "channel": r[4], "channel_id": r[5],
                     "topics": m.get("topics") or [], "cast": p.get("cast"), "energy": p.get("energy")}
    return out, profiles


def enrich_rows(rows, cur, labels):
    """Add curated metadata to outcome rows. A video deleted before curation
    finished is known only by the labels given when it was chosen."""
    out = []
    for r in rows:
        c = cur.get(r["id"]) or {}
        lab = labels.get(r["id"]) or {}
        out.append({**r,
                    "genre": r.get("genre") or lab.get("genre"),
                    "format": r.get("format") or lab.get("format"),
                    "channel": r.get("channel") or lab.get("channel"),
                    "topics": c.get("topics") or lab.get("topics") or [],
                    "cast": c.get("cast") or lab.get("cast"), "energy": c.get("energy")})
    return out


def stock_items(cfg, rep, by_id):
    """Everything sent and not yet dealt with, as feature-bearing items.
    `rep` is a tools.stock report; `by_id` maps episode id -> a row with
    genre / format / channel / title / topics (and `finished`, when known)."""
    labels = _labels(cfg)
    items = []
    for bucket in ("staged", "to_curate", "in_flight"):
        for row in rep[bucket]:
            r = by_id.get(row["episode_id"]) or {}
            lab = labels.get(row["episode_id"]) or {}
            if r.get("finished"):
                continue
            items.append({
                "id": row["episode_id"], "title": r.get("title") or row.get("title") or lab.get("title"),
                "genre": r.get("genre") or lab.get("genre"), "format": r.get("format") or lab.get("format"),
                "channel": r.get("channel") or lab.get("channel"),
                "channel_id": r.get("channel_id") or lab.get("channel_id"),
                "topics": r.get("topics") or lab.get("topics") or [],
                "minutes": round((row.get("secs") or 0) / 60),
                "audio": None if (r.get("genre") or r.get("format")) else (
                    lab.get("shelf") == "audio" if lab else None),
            })
    return items


def shelf_hours(items):
    have = {"audio": 0.0, "video": 0.0}
    for it in items:
        have[shelf(it)] += float(it.get("minutes") or 0) / 60
    return {k: round(v, 2) for k, v in have.items()}


def shelves_for_report(cfg, rep):
    """Audio / video hours of a tools.stock report, with the floors — a
    plain read of the ledger, no schema side effects (tools.stock calls this)."""
    by_id = {}
    path = Path(cfg["ledger_db"])
    if path.exists():
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            by_id, _ = curated(conn)
        finally:
            conn.close()
    s = _settings(cfg)
    return {"hours": shelf_hours(stock_items(cfg, rep, by_id)),
            "floors": {"audio": s["audio_min_hours"], "video": s["video_min_hours"]}}


def load(cfg, now=None):
    from tools import stock as stock_tool
    now = now or datetime.now().timestamp()
    conn = lc.open_db(cfg["ledger_db"])
    cur, profiles = curated(conn)
    rows = enrich_rows(engage.outcomes(conn), cur, _labels(cfg))
    model = Model(rows, now, nudges=_jsonl(_paths(cfg)[1]), edges=load_edges(cfg))
    by_id = {r["id"]: r for r in rows}
    stock = stock_items(cfg, stock_tool.report(cfg), by_id)
    in_stock = {s["id"] for s in stock}
    recent = [r for r in rows if r.get("t") and now - r["t"] <= 7 * DAY
              and float(r.get("duration") or 0) >= MIN_SECS and r["id"] not in in_stock
              and reward(r, now) is not None]
    return model, stock, recent, rows, profiles


def with_profile(cands, profiles):
    """A candidate on a channel curation already knows inherits its cast/energy."""
    out = []
    for c in cands:
        p = profiles.get(c.get("channel_id")) or profiles.get(c.get("channel")) or {}
        out.append({**c, "cast": c.get("cast") or p.get("cast"), "energy": c.get("energy") or p.get("energy")})
    return out


def _settings(cfg):
    s = {"audio_min_hours": 4.0, "video_min_hours": 4.0}
    s.update({k: v for k, v in (cfg.get("mix") or {}).items() if k in s})
    return s


def state(cfg, hours=None, now=None):
    now = now or datetime.now().timestamp()
    model, stock, recent, rows, _ = load(cfg, now)
    exp = exposure_from(stock)
    exposure_from(recent, RECENT_SENT_WEIGHT, exp)

    def table(prefix, min_seen=1.0, top=None):
        group = prefix.rstrip(":")
        out = []
        for key, seen in model.count.items():
            if not key.startswith(prefix) or seen < min_seen:
                continue
            out.append({"kind": key.split(":", 1)[1],
                        "pull": round(model.effect(key), 2),
                        "liked": round(model.liked[key] / seen, 2), "seen": round(seen, 1),
                        "waiting_or_recent": round(exp.get(key, 0.0), 1),
                        "repeat_discount": round(REPEAT.get(group, 1.0) ** exp.get(key, 0.0), 2)})
        out.sort(key=lambda x: -x["pull"])
        if top and len(out) > 2 * top:
            out = out[:top] + out[-top:]
        return out

    liked = [(r, reward(r, now)) for r in rows if float(r.get("duration") or 0) >= MIN_SECS]
    liked = [(r, y) for r, y in liked if y is not None and y >= 0.8 and r["id"].startswith("yt_")]
    rng = random.Random(datetime.fromtimestamp(now).strftime("seeds:%Y-%m-%d"))
    seeds = []
    pool = [(r, y * 0.5 ** ((now - r["t"]) / DAY / 45)) for r, y in liked if r.get("t")]
    while pool and len(seeds) < 12:
        pick = rng.choices(range(len(pool)), weights=[w for _, w in pool])[0]
        r, _ = pool.pop(pick)
        seeds.append({"video_id": r["id"][3:], "title": (r.get("title") or "")[:50],
                      "kind": f"{_norm(r.get('genre'))}/{_norm(r.get('format'), True)}"})
    s = _settings(cfg)
    return {
        "how_to_read": "pull = how much this feature moves the odds once everything else about the "
                       "video is accounted for (log-odds; 0 = no effect). liked = the plain recent "
                       "average, for comparison. A low `liked` with a pull near 0 means the misses "
                       "were explained by something else (usually the channel).",
        "base_rate": round(model.base, 2),
        "shelves_hours": shelf_hours(stock),
        "shelf_floors": {"audio": s["audio_min_hours"], "video": s["video_min_hours"]},
        "hours_asked": hours,
        "unwatched": [{"title": (i.get("title") or "")[:50],
                       "kind": f"{_norm(i.get('genre'))}/{_norm(i.get('format'), True)}",
                       "topics": i.get("topics"), "channel": i.get("channel"),
                       "minutes": i.get("minutes")} for i in stock],
        "kinds": table("gf:"),
        "genres": table("g:"),
        "formats": table("f:"),
        "topics": table("t:", 1.0, top=25),
        "presenters": table("p:"),
        "channels": table("c:", 0.8, top=15),
        "found_by": table("e:"),
        "sideways_credit": round(float(model.w[1]), 2),
        "related_seeds": seeds,
        "labels_in_use": {"genre": sorted(k[2:] for k in model.count if k.startswith("g:")),
                          "format": sorted(k[2:] for k in model.count if k.startswith("f:")),
                          "topics": [k[2:] for k, _ in sorted(
                              ((k, v) for k, v in model.count.items() if k.startswith("t:")),
                              key=lambda kv: -kv[1])[:150]]},
    }


def why(cfg, episode_id, now=None):
    now = now or datetime.now().timestamp()
    model, _, _, rows, _ = load(cfg, now)
    r = next((r for r in rows if r["id"] == episode_id or r["id"] == "yt_" + episode_id), None)
    if r is None:
        return {"error": f"no such episode: {episode_id}"}
    expected, parts = model.expect({**r, "id": r["id"][3:]})
    return {"title": r.get("title"), "channel": r.get("channel"),
            "what_he_did": reward(r, now), "model_now_expects": round(expected, 2), "made_of": parts}


def backtest(cfg, days=21, now=None):
    """For each of the last `days` days: believe only what was known that
    morning, score the videos sent that day, compare with what happened."""
    now = now or datetime.now().timestamp()
    conn = lc.open_db(cfg["ledger_db"])
    cur, _ = curated(conn)
    rows = [r for r in enrich_rows(engage.outcomes(conn), cur, _labels(cfg))
            if r.get("t") and float(r.get("duration") or 0) >= MIN_SECS]
    edges = load_edges(cfg)
    pairs = []
    for d in range(days, 0, -1):
        start = now - d * DAY
        # what the morning could know: videos sent at least a day earlier,
        # with what had been done to them by now (a little hindsight on the
        # slow ones — good enough to see whether the signal is there)
        model = Model([r for r in rows if r["t"] < start - DAY], start, edges=edges)
        for r in rows:
            if start <= r["t"] < start + DAY:
                y = reward(r, now)
                if y is None:
                    continue
                p, _ = model.expect({**r, "id": r["id"][3:]})
                pairs.append((p, y, r))
    if not pairs:
        return {"n": 0}
    good = [p for p, y, _ in pairs if y >= 0.6]
    bad = [p for p, y, _ in pairs if y <= 0.2]
    auc = None
    if good and bad:
        auc = sum((g > b) + 0.5 * (g == b) for g in good for b in bad) / (len(good) * len(bad))
    pairs.sort(key=lambda x: x[0])
    third = max(1, len(pairs) // 3)
    mean = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    return {
        "n": len(pairs), "liked": len(good), "rejected": len(bad),
        "auc_liked_vs_rejected": round(auc, 3) if auc is not None else None,
        "actual_reward_by_predicted_third": {
            "lowest": mean([y for _, y, _ in pairs[:third]]),
            "middle": mean([y for _, y, _ in pairs[third:2 * third]]),
            "highest": mean([y for _, y, _ in pairs[2 * third:]])},
    }


def main(argv=None):
    from lib_config import load_config
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("state")
    p.add_argument("--hours", type=float)
    p = sub.add_parser("choose")
    p.add_argument("--hours", type=float, required=True)
    p.add_argument("--candidates", required=True)
    p.add_argument("--seed")
    p.add_argument("--dry-run", action="store_true", help="do not record the picks")
    p = sub.add_parser("why")
    p.add_argument("episode_id")
    p = sub.add_parser("nudge")
    p.add_argument("feature", help="g:<genre> | f:<format> | gf:<genre>/<format> | t:<topic> | "
                                   "c:<channel> | m:audio|video")
    p.add_argument("direction", choices=("up", "down"))
    p.add_argument("--weight", type=float, default=3.0)
    p.add_argument("--note", default="")
    p = sub.add_parser("backtest")
    p.add_argument("--days", type=int, default=21)
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    picks_path, nudges_path = _paths(cfg)

    if args.cmd == "state":
        out = state(cfg, hours=args.hours)
    elif args.cmd == "backtest":
        out = backtest(cfg, days=args.days)
    elif args.cmd == "why":
        out = why(cfg, args.episode_id)
    elif args.cmd == "nudge":
        rec = {"ts": lc.now_iso(), "feature": args.feature, "direction": args.direction,
               "weight": args.weight, "note": args.note}
        with nudges_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out = rec
    else:
        cands = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
        model, stock, recent, _, profiles = load(cfg)
        in_stock = {s["id"] for s in stock}
        cands = with_profile([c for c in cands if "yt_" + c["id"] not in in_stock], profiles)
        s = _settings(cfg)
        seed = args.seed or lc.now_iso()
        out = choose(model, cands, args.hours, stock=stock, recent=recent,
                     audio_min=s["audio_min_hours"], video_min=s["video_min_hours"],
                     rng=random.Random(seed))
        out["seed"] = seed
        if not args.dry_run and out["picks"]:
            by_cand = {c["id"]: c for c in cands}
            with picks_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": lc.now_iso(), "hours": args.hours, "picks": [
                    {k: p[k] for k in ("id", "title", "channel", "genre", "format", "topics", "cast",
                                       "shelf", "minutes", "found_by", "expected", "draw")}
                    | {"channel_id": by_cand[p["id"]].get("channel_id")}
                    for p in out["picks"]]}, ensure_ascii=False) + "\n")
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
