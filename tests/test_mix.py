"""tools.mix — the behaviour-driven draw."""
import random

from tools import mix

NOW = 1_800_000_000.0


def row(i, genre, fmt, channel, days_ago, *, finished=False, removed=False, replayed=False,
        rating=None, completion=None, title=None, topics=(), deleted_after_look=False):
    started = finished or replayed or completion is not None
    return {"id": f"yt_v{i}", "title": title or f"{genre} {i}", "channel": channel, "channel_id": None,
            "genre": genre, "format": fmt, "duration": 1800, "rating": rating, "topics": list(topics),
            "started": started, "finished": finished or replayed, "replayed": replayed,
            "completion": completion if completion is not None else (1.0 if started else 0.0),
            "removed_unwatched": removed, "removed": removed or deleted_after_look,
            "skipped_out": 0, "passed_over": 0, "t": NOW - days_ago * mix.DAY}


def cand(i, genre, fmt, channel, minutes=30, **kw):
    return {"id": f"c{i}", "title": f"cand {i}", "channel": channel, "genre": genre,
            "format": fmt, "minutes": minutes, **kw}


def expect(m, c):
    return m.expect(c)[0]


def test_reward_order():
    r = lambda **kw: mix.reward(row(1, "g", "f", "ch", 10, **kw), NOW)  # noqa: E731
    assert r(removed=True) == 0.0
    assert r(completion=0.1) < r(completion=0.5) < r(finished=True) < r(replayed=True)
    assert r(finished=True, rating=2) < 0.2          # a thumb down outranks finishing
    assert r(completion=0.5, rating=5) == 1.0
    assert r() is None                               # unplayed, still waiting
    assert mix.reward(row(1, "g", "f", "ch", 1, completion=0.5), NOW) is None   # may still finish
    # ...but a delete after a look settles it the same day
    assert mix.reward(row(1, "g", "f", "ch", 0.2, completion=0.1, deleted_after_look=True), NOW) == 0.1


def test_deleting_a_kind_sinks_it_the_next_day():
    rows = [row(i, "interview", "talking-head", f"ch{i}", 1, removed=True) for i in range(4)]
    rows += [row(10 + i, "documentary", "live-action", f"d{i}", 3, replayed=True) for i in range(4)]
    m = mix.Model(rows, NOW)
    assert expect(m, cand(1, "interview", "talking-head", "new")) < 0.35
    assert expect(m, cand(2, "documentary", "live-action", "new2")) > 0.65


def test_one_bad_video_blames_its_channel_not_its_kind():
    """Five tech reviews liked, one deleted: the miss belongs to that channel."""
    rows = [row(i, "review", "talking-head", f"good{i}", 6, replayed=True, topics=["smartphones"])
            for i in range(5)]
    rows += [row(9, "review", "talking-head", "bad channel", 1, removed=True, topics=["smartphones"])]
    rows += [row(20 + i, "vlog", "live-action", f"v{i}", 5, completion=0.5) for i in range(5)]
    m = mix.Model(rows, NOW)
    fresh = expect(m, cand(1, "review", "talking-head", "never seen", topics=["smartphones"]))
    again = expect(m, cand(2, "review", "talking-head", "bad channel", topics=["smartphones"]))
    assert fresh > 0.7                      # tech reviews are still wanted
    assert again < fresh - 0.15             # that channel is not
    assert m.effect("c:bad channel") < 2 * min(0.0, m.effect("gf:review/talking-head")) - 0.3


def test_topics_separate_videos_of_the_same_kind():
    rows = [row(i, "interview", "talking-head", f"a{i}", 4, replayed=True, topics=["game-development"])
            for i in range(5)]
    rows += [row(10 + i, "interview", "talking-head", f"b{i}", 4, removed=True, topics=["poetry"])
             for i in range(5)]
    m = mix.Model(rows, NOW)
    assert (expect(m, cand(1, "interview", "talking-head", "x", topics=["game-development"]))
            > expect(m, cand(2, "interview", "talking-head", "y", topics=["poetry"])) + 0.2)


def test_old_evidence_fades():
    liked = [row(50 + i, "vlog", "live-action", f"v{i}", 3, replayed=True) for i in range(5)]
    old = mix.Model(liked + [row(i, "comedy", "stage", f"c{i}", 120, removed=True) for i in range(5)], NOW)
    new = mix.Model(liked + [row(i, "comedy", "stage", f"c{i}", 2, removed=True) for i in range(5)], NOW)
    assert expect(new, cand(1, "comedy", "stage", "x")) < expect(old, cand(1, "comedy", "stage", "x"))


def test_slate_does_not_fill_with_one_kind_or_channel():
    rows = [row(i, "interview", "talking-head", "fav", 5 + i, replayed=True) for i in range(8)]
    rows += [row(20 + i, k, "live-action", f"o{i}", 6, finished=True)
             for i, k in enumerate(["vlog", "documentary", "comedy", "review"])]
    m = mix.Model(rows, NOW)
    cands = [cand(i, "interview", "talking-head", "fav") for i in range(10)]
    cands += [cand(20 + i, k, "live-action", f"n{i}")
              for i, k in enumerate(["vlog", "documentary", "comedy", "review", "variety"])]
    for seed in range(5):
        out = mix.choose(m, cands, hours=3, rng=random.Random(seed))
        assert len(out["picks"]) == 6
        assert sum(1 for p in out["picks"] if p["channel"] == "fav") <= 2


def test_unwatched_stock_counts_as_already_taken():
    rows = [row(i, "interview", "talking-head", f"ch{i}", 5, finished=True) for i in range(6)]
    rows += [row(10 + i, "vlog", "live-action", f"v{i}", 5, finished=True) for i in range(6)]
    m = mix.Model(rows, NOW)
    stock = [{"id": f"s{i}", "genre": "interview", "format": "talking-head", "channel": f"s{i}",
              "minutes": 40} for i in range(8)]
    cands = [cand(1, "interview", "talking-head", "a"), cand(2, "vlog", "live-action", "b")]
    wins = sum(mix.choose(m, cands, hours=0.5, stock=stock, rng=random.Random(s))["picks"][0]["genre"] == "vlog"
               for s in range(20))
    assert wins >= 19


def test_shelf_floor_is_filled_first():
    rows = [row(i, "vlog", "live-action", f"v{i}", 4, replayed=True) for i in range(8)]
    m = mix.Model(rows, NOW)
    cands = [cand(i, "vlog", "live-action", f"n{i}") for i in range(6)]
    cands += [cand(10 + i, "news", "radio", f"r{i}", minutes=60) for i in range(3)]
    out = mix.choose(m, cands, hours=3, audio_min=2.0, rng=random.Random(3))
    assert out["shelves_after"]["audio"] >= 2.0
    assert [p["shelf"] for p in out["picks"][:2]] == ["audio", "audio"]


def test_found_by_is_learned():
    rows = [row(i, f"g{i}", "f", f"s{i}", 4, removed=True) for i in range(6)]
    rows += [row(10 + i, f"h{i}", "f", f"r{i}", 4, finished=True, rating=5) for i in range(6)]
    edges = {f"v{i}": ("search", "q") for i in range(6)}
    edges |= {f"v{10 + i}": ("related", "x") for i in range(6)}
    edges |= {"a": ("search", "q"), "b": ("related", "zzz")}
    m = mix.Model(rows, NOW, edges=edges)
    assert (expect(m, {"id": "b", "channel": "brand new", "minutes": 20})
            > expect(m, {"id": "a", "channel": "brand new", "minutes": 20}) + 0.15)


def test_a_new_channel_is_a_wider_gamble_than_a_known_one():
    rows = [row(i, "vlog", "live-action", "known", 3 + i, finished=True) for i in range(10)]
    m = mix.Model(rows, NOW)

    def spread(c):
        xs = [m.sample(random.Random(s))(c) for s in range(200)]
        mu = sum(xs) / len(xs)
        return (sum((x - mu) ** 2 for x in xs) / len(xs)) ** 0.5
    assert spread(cand(1, "vlog", "live-action", "unknown")) > spread(cand(2, "vlog", "live-action", "known"))
