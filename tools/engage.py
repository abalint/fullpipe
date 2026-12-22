#!/usr/bin/env python3
"""engage — what the user did with each video, and a model that learns from it.

The learning half of the recommender (NEWSROOM.md — "Learning from
behaviour"). Nothing here asks the user anything: it reads what the phone
already records and turns it into per-episode outcomes, then fits small
models that predict those outcomes from what is known BEFORE a video is
watched. `/recommend` will use the predictions to steer its lanes; until it
does, this is measurement.

Outcomes, per episode (from view_sessions + behavior_events):
    started        any real play (>= 60 s)
    completion     furthest point reached / duration
    finished       completion >= 0.8
    abandoned_at   where it was dropped (fraction), when not finished
    skipped        share of the stretch up to the furthest point that was
                   never actually played (scrubbing ahead)
    skipped_out    times the player's skip button was pressed on it, and how
                   far in (skipped_out_at)
    plays          total play time / duration (1.0 = one full pass)
    replayed       plays >= 1.3
    picked / passed_over
                   from `choice` events: times it was the one started, and
                   times it was on offer while something else was started
    removed_unwatched
                   deleted from the queue with nothing played

The 2026-11-29 test on 323 episodes: `finished` is predictable but weakly
(the user finishes 76 % of what he starts — little contrast), `replayed`
well, and time-to-start not at all. `picked` vs `passed_over` is the signal
expected to matter most; it only exists from the day choice events began.

CLI:
    python -m tools.engage outcomes [--json]     the outcome table, summarised
    python -m tools.engage fit                   fit + store the models
    python -m tools.engage report                what the stored models say
    python -m tools.engage recent [--days N]     what was sent lately and what he did
                                                 with it (read by /recommend)
"""

import argparse
import collections
import json
import math
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc  # noqa: E402

MIN_PLAY_SECS = 60
FINISHED = 0.8
REPLAYED = 1.3
SETTLE_DAYS = 5      # an episode this new has not had a fair chance yet
TARGETS = ("finished", "replayed")


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def _union(ranges):
    """Total length of the union of [a, b) ranges."""
    total, end = 0.0, None
    for a, b in sorted((float(a), float(b)) for a, b in ranges if b > a):
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total


def outcomes(conn, kinds=("youtube",)):
    """One dict per episode of the given kinds that has a duration, oldest
    first. Episodes deleted unwatched come back too, from their tombstone."""
    marks = ",".join("?" * len(kinds))
    eps = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT id, title, channel, channel_id, genre, format, duration, coverage_pct, "
        f"processed_at, rating FROM episodes WHERE kind IN ({marks}) AND duration > 0", kinds)}
    removed = {}
    for r in conn.execute("SELECT episode_id, ts, data FROM behavior_events WHERE kind = 'removed'"):
        d = json.loads(r["data"] or "{}")
        removed[r["episode_id"]] = (r["ts"], d)
        if r["episode_id"] not in eps and d.get("duration") and (d.get("kind") in kinds or d.get("kind") is None):
            # purged from the ledger: the tombstone is the record
            eps[r["episode_id"]] = {
                "id": r["episode_id"], "title": d.get("title") or d.get("job_title"),
                "channel": d.get("channel"), "channel_id": d.get("channel_id"),
                "genre": d.get("genre"), "format": d.get("format"), "duration": d["duration"],
                "coverage_pct": None, "processed_at": None, "rating": None}
    sess = collections.defaultdict(list)
    for r in conn.execute(
            "SELECT episode_id, kind, secs, reached, start, played FROM view_sessions "
            "WHERE source = 'app' AND kind IN ('watch', 'listen')"):
        sess[r["episode_id"]].append(r)
    picked, passed = collections.Counter(), collections.Counter()
    skips = collections.defaultdict(list)
    for r in conn.execute("SELECT episode_id, data FROM behavior_events WHERE kind = 'skip'"):
        skips[r["episode_id"]].append(json.loads(r["data"] or "{}").get("fraction"))
    for r in conn.execute("SELECT episode_id, data FROM behavior_events WHERE kind = 'choice'"):
        d = json.loads(r["data"] or "{}")
        if d.get("series"):
            continue  # "next in the box set" is not a pick among alternatives
        if d.get("via") in ("auto", "skip"):
            continue  # the player rolled on to it — nothing was chosen
        picked[r["episode_id"]] += 1
        for o in d.get("offered") or []:
            if o.get("id") and o["id"] != r["episode_id"]:
                passed[o["id"]] += 1

    out = []
    for ep_id, e in eps.items():
        S = sess.get(ep_id, [])
        dur = float(e["duration"])
        secs = sum(s["secs"] or 0 for s in S)
        reached = max((s["reached"] or 0 for s in S), default=0.0)
        ranges = []
        for s in S:
            try:
                ranges += [(a, b) for a, b in json.loads(s["played"] or "[]")]
            except (ValueError, TypeError):
                pass
        started = secs >= MIN_PLAY_SECS
        comp = min(1.0, reached / dur) if started else 0.0
        covered = _union([(a, min(b, reached)) for a, b in ranges if a < reached])
        skipped = max(0.0, 1.0 - covered / reached) if (ranges and reached > 0) else None
        rm = removed.get(ep_id)
        out.append({
            **e,
            "started": started,
            "completion": round(comp, 3),
            "finished": started and comp >= FINISHED,
            "abandoned_at": round(comp, 3) if started and comp < FINISHED else None,
            "skipped": round(skipped, 3) if skipped is not None else None,
            "plays": round(secs / dur, 3),
            "replayed": started and secs / dur >= REPLAYED,
            "first_play": min((_ts(s["start"]) for s in S if _ts(s["start"])), default=None),
            "skipped_out": len(skips.get(ep_id, ())),
            "skipped_out_at": min((f for f in skips.get(ep_id, ()) if f is not None), default=None),
            "picked": picked.get(ep_id, 0),
            "passed_over": passed.get(ep_id, 0),
            "removed": bool(rm),
            "removed_unwatched": bool(rm) and not started,
            "t": _ts(e["processed_at"]) or (_ts(rm[0]) if rm else None),
        })
    out.sort(key=lambda r: r["t"] or 0)
    return out


FEATURES = ("len_log", "coverage", "ch_seen", "ch_prior", "genre_prior", "format_prior",
            "days_since_genre", "days_since_format", "same_genre_7d", "same_format_7d", "load_7d")


def features(rows, target):
    """One feature vector per row, from what was known before it was watched:
    history features see only EARLIER rows (rows must be oldest first).
    "How long since the last one like this" and "how many like this lately"
    are inputs, so satiation is learned from behaviour, not coded."""
    X = []
    h_ch, h_g, h_f = (collections.defaultdict(list) for _ in range(3))
    last_g, last_f, recent = {}, {}, []

    def prior(h, k, base, m=3.0):
        v = h[k]
        return (sum(v) + m * base) / (len(v) + m)

    seen = []
    for r in rows:
        t = r["t"] or 0
        g, f = r["genre"] or "?", r["format"] or "?"
        ch = r["channel_id"] or r["channel"] or "?"
        base = (sum(seen) / len(seen)) if seen else 0.5
        wk = [x for x in recent if t - x[0] <= 7 * 86400]
        X.append([
            math.log(max(1.0, float(r["duration"])) / 60.0),
            r["coverage_pct"] if r["coverage_pct"] else 0.72,
            math.log1p(len(h_ch[ch])),
            prior(h_ch, ch, base), prior(h_g, g, base), prior(h_f, f, base),
            min(30.0, (t - last_g[g]) / 86400) if g in last_g else 30.0,
            min(30.0, (t - last_f[f]) / 86400) if f in last_f else 30.0,
            sum(1 for x in wk if x[1] == g), sum(1 for x in wk if x[2] == f), len(wk),
        ])
        y = 1.0 if r[target] else 0.0
        seen.append(y)
        h_ch[ch].append(y); h_g[g].append(y); h_f[f].append(y)
        last_g[g] = t; last_f[f] = t
        recent.append((t, g, f))
    return X


def auc(y, s):
    pos = [b for a, b in zip(y, s) if a >= 0.5]
    neg = [b for a, b in zip(y, s) if a < 0.5]
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def _fit(X, y, l2=1.0, iters=3000, lr=0.05):
    import numpy as np
    X, y = np.asarray(X, float), np.asarray(y, float)
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    w, b = np.zeros(Z.shape[1]), 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        w -= lr * (Z.T @ (p - y) / len(y) + l2 * w / len(y))
        b -= lr * float((p - y).mean())
    return {"w": w.tolist(), "b": b, "mu": mu.tolist(), "sd": sd.tolist()}


def predict(model, X):
    import numpy as np
    Z = (np.asarray(X, float) - np.asarray(model["mu"])) / np.asarray(model["sd"])
    return (1 / (1 + np.exp(-(Z @ np.asarray(model["w"]) + model["b"])))).tolist()


def fit_target(rows, target, holdout=0.3):
    """Fit one model. Judged honestly: trained on the earlier rows, scored on
    the later ones it never saw; then refit on everything for use."""
    X = features(rows, target)
    y = [1.0 if r[target] else 0.0 for r in rows]
    k = int(len(rows) * (1 - holdout))
    test_auc = None
    if k >= 30 and len(rows) - k >= 15:
        m = _fit(X[:k], y[:k])
        test_auc = auc(y[k:], predict(m, X[k:]))
    model = _fit(X, y)
    model.update(features=list(FEATURES), target=target, n=len(rows),
                 base_rate=round(sum(y) / len(y), 3) if y else None,
                 holdout_auc=round(test_auc, 3) if test_auc is not None else None)
    return model


def settled(rows, now=None):
    """Rows old enough to have had a fair chance of being watched, and that
    were started — whether something gets finished or replayed is only
    defined once it has been started."""
    now = now or datetime.now().timestamp()
    return [r for r in rows if r["t"] and now - r["t"] >= SETTLE_DAYS * 86400 and r["started"]]


def fit(conn, now=None):
    rows = settled(outcomes(conn), now)
    stored = {}
    for target in TARGETS:
        if len(rows) < 40:
            stored[target] = {"skipped": f"only {len(rows)} settled episodes"}
            continue
        m = fit_target(rows, target)
        conn.execute(
            "INSERT INTO models (name, params, n_rows, trained_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET params = excluded.params, "
            "n_rows = excluded.n_rows, trained_at = excluded.trained_at",
            (f"engage_{target}", json.dumps(m), m["n"], lc.now_iso()))
        stored[target] = {k: m[k] for k in ("n", "base_rate", "holdout_auc")}
    conn.commit()
    return stored


def upnext(conn, ready_ids, now=None, tau=1.0):
    """The order the player should roll through the ready videos in: a
    Plackett–Luce draw over the model's odds — a better bet is likelier to
    come early, but nothing is ever ranked out, so the system keeps finding
    out how the user responds to what it is unsure about. Seeded by the day,
    so the order holds still while he works through it and reshuffles
    overnight. Scores come from the `replayed` model (the one outcome the
    history predicts); with no model stored it is a plain daily shuffle."""
    import random
    now = now or datetime.now().timestamp()
    day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    rng = random.Random(f"upnext:{day}")
    ready = list(dict.fromkeys(ready_ids))
    row = conn.execute("SELECT params FROM models WHERE name = 'engage_replayed'").fetchone()
    scores = {}
    if row and ready:
        model = json.loads(row["params"])
        rows = outcomes(conn)
        history = settled(rows, now)
        by_id = {r["id"]: r for r in rows}
        for ep in ready:
            cand = by_id.get(ep)
            if not cand:
                continue
            x = features(history + [{**cand, "t": now}], "replayed")[-1]
            scores[ep] = round(predict(model, [x])[0], 4)
    base = (sum(scores.values()) / len(scores)) if scores else 0.5
    weight = {ep: (lambda p: (p / (1 - p)) ** (1 / tau))(min(0.98, max(0.02, scores.get(ep, base))))
              for ep in ready}
    order, pool = [], sorted(ready)  # sorted: the draw depends on the day, not on queue order
    while pool:
        pick = rng.choices(pool, weights=[weight[e] for e in pool])[0]
        order.append(pick)
        pool.remove(pick)
    return {"order": order, "scores": scores,
            "policy": {"name": "replayed-odds-plackett-luce" if scores else "shuffle",
                       "tau": tau, "day": day}}


def recent(conn, days=30, now=None):
    """What was sent lately and what the user did with it — the picker's
    eyes. `/recommend` reads this before choosing, so a batch that was
    deleted unwatched, a kind that keeps getting skipped, or a stretch
    dominated by one format shapes the next pass without anyone having to
    say so. Counts by genre / format / channel for the window, and the
    episodes behind each outcome (newest first, titles for the judge)."""
    now = now or datetime.now().timestamp()
    rows = [r for r in outcomes(conn) if r["t"] and now - r["t"] <= days * 86400]
    rows.sort(key=lambda r: -(r["t"] or 0))

    def brief(r):
        return {"id": r["id"], "title": r["title"], "channel": r["channel"],
                "genre": r["genre"], "format": r["format"],
                "minutes": round(float(r["duration"]) / 60) if r["duration"] else None,
                "completion": r["completion"], "plays": r["plays"]}

    def mix(key):
        c = collections.Counter(r[key] or "?" for r in rows)
        return [{"name": k, "sent": n,
                 "finished": sum(1 for r in rows if (r[key] or "?") == k and r["finished"]),
                 "replayed": sum(1 for r in rows if (r[key] or "?") == k and r["replayed"]),
                 "removed_unwatched": sum(1 for r in rows if (r[key] or "?") == k and r["removed_unwatched"]),
                 "skipped_out": sum(1 for r in rows if (r[key] or "?") == k and r["skipped_out"])}
                for k, n in c.most_common()]

    week = [r for r in rows if now - r["t"] <= 7 * 86400]
    return {
        "window_days": days,
        "sent": len(rows),
        "sent_last_7_days": len(week),
        "by_genre": mix("genre"),
        "by_format": mix("format"),
        "by_channel": [m for m in mix("channel") if m["sent"] >= 2],
        "removed_unwatched": [brief(r) for r in rows if r["removed_unwatched"]],
        "skipped_out": [{**brief(r), "at": r["skipped_out_at"]} for r in rows if r["skipped_out"]],
        "abandoned_early": [brief(r) for r in rows if r["started"] and r["completion"] < 0.3],
        "replayed": [brief(r) for r in rows if r["replayed"]],
        "picked_first": [brief(r) for r in rows if r["picked"] and not r["passed_over"]],
        "passed_over_most": [{**brief(r), "passed_over": r["passed_over"]}
                             for r in sorted(rows, key=lambda r: -r["passed_over"])[:10]
                             if r["passed_over"] >= 2 and not r["started"]],
    }


def summary(rows):
    n = len(rows)
    st = [r for r in rows if r["started"]]
    sk = [r["skipped"] for r in st if r["skipped"] is not None]
    return {
        "episodes": n,
        "started": len(st),
        "finished": sum(1 for r in st if r["finished"]),
        "abandoned_early": sum(1 for r in st if r["completion"] < 0.3),
        "replayed": sum(1 for r in st if r["replayed"]),
        "skipped_ahead_10pct_or_more": sum(1 for v in sk if v >= 0.10),
        "skipped_out": sum(1 for r in rows if r["skipped_out"]),
        "removed_unwatched": sum(1 for r in rows if r["removed_unwatched"]),
        "with_choice_data": sum(1 for r in rows if r["picked"] or r["passed_over"]),
    }


def main(argv=None):
    from lib_config import load_config
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("outcomes")
    p.add_argument("--json", action="store_true", help="every row, not the summary")
    sub.add_parser("fit")
    sub.add_parser("report")
    p = sub.add_parser("recent", help="what was sent lately and what he did with it")
    p.add_argument("--days", type=int, default=30)
    args = ap.parse_args(argv)
    conn = lc.open_db(load_config(args.config)["ledger_db"])
    if args.cmd == "outcomes":
        rows = outcomes(conn)
        out = rows if args.json else summary(rows)
    elif args.cmd == "fit":
        out = fit(conn)
    elif args.cmd == "recent":
        out = recent(conn, days=args.days)
    else:
        out = {}
        for r in conn.execute("SELECT name, params, n_rows, trained_at FROM models "
                              "WHERE name LIKE 'engage_%'"):
            m = json.loads(r["params"])
            out[r["name"]] = {
                "trained_at": r["trained_at"], "n": r["n_rows"],
                "base_rate": m.get("base_rate"), "holdout_auc": m.get("holdout_auc"),
                "weights": dict(sorted(zip(m["features"], (round(w, 2) for w in m["w"])),
                                       key=lambda kv: -abs(kv[1])))}
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
