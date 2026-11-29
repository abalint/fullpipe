"""Engagement outcomes and models: derivation from sittings and behaviour
events on a temp ledger, and the fit on synthetic history."""

import collections
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc
from tools import engage as E


class EngageBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = lc.open_db(str(Path(self.tmp.name) / "ledger.db"))
        self.n = 0

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def episode(self, ep, dur=600.0, genre="vlog", fmt="live-action", ch="c1", day=1):
        self.conn.execute(
            "INSERT INTO episodes (id, title, source, kind, processed_at, duration, genre, format, "
            "channel, channel_id) VALUES (?, ?, 'x', 'youtube', ?, ?, ?, ?, ?, ?)",
            (ep, ep, f"2026-09-{day:02d}T10:00:00+00:00", dur, genre, fmt, ch, ch))
        self.conn.commit()

    def sitting(self, ep, secs, reached, played, kind="watch"):
        self.n += 1
        self.conn.execute(
            "INSERT INTO view_sessions (id, episode_id, title, kind, day, start, secs, reached, "
            "duration, received_at, source, played) VALUES (?, ?, '', ?, '2026-09-02', "
            "'2026-09-02T12:00:00+00:00', ?, ?, 600, 'x', 'app', ?)",
            (f"s{self.n}", ep, kind, secs, reached, json.dumps(played)))
        self.conn.commit()

    def row(self, ep):
        return next(r for r in E.outcomes(self.conn) if r["id"] == ep)


class TestOutcomes(EngageBase):
    def test_finished_abandoned_skipped_replayed(self):
        self.episode("yt_full")
        self.sitting("yt_full", 590, 598, [[0, 598]])
        self.episode("yt_drop")
        self.sitting("yt_drop", 120, 120, [[0, 120]])
        self.episode("yt_skip")
        self.sitting("yt_skip", 300, 590, [[0, 100], [390, 590]])   # scrubbed over 290 s
        self.episode("yt_loop")
        self.sitting("yt_loop", 600, 600, [[0, 600]])
        self.sitting("yt_loop", 300, 300, [[0, 300]], kind="listen")
        self.episode("yt_peek")
        self.sitting("yt_peek", 20, 20, [[0, 20]])                  # a glance is not a start
        self.episode("yt_never")

        full, drop, skip = self.row("yt_full"), self.row("yt_drop"), self.row("yt_skip")
        self.assertTrue(full["finished"])
        self.assertIsNone(full["abandoned_at"])
        self.assertEqual(full["skipped"], 0.0)
        self.assertFalse(drop["finished"])
        self.assertEqual(drop["abandoned_at"], 0.2)
        self.assertTrue(skip["finished"])
        self.assertAlmostEqual(skip["skipped"], 290 / 590, places=2)
        loop = self.row("yt_loop")
        self.assertEqual(loop["plays"], 1.5)
        self.assertTrue(loop["replayed"])
        self.assertFalse(full["replayed"])
        self.assertFalse(self.row("yt_peek")["started"])
        self.assertFalse(self.row("yt_never")["started"])
        self.assertEqual(self.row("yt_never")["completion"], 0.0)

    def test_choices_count_picked_and_passed_over_but_not_box_sets(self):
        for ep in ("yt_a", "yt_b", "yt_c"):
            self.episode(ep)
        offered = [{"id": "yt_a"}, {"id": "yt_b"}, {"id": "yt_c"}]
        lc.record_behavior(self.conn, "choice", "yt_a", {"offered": offered})
        lc.record_behavior(self.conn, "choice", "yt_a", {"offered": offered})
        lc.record_behavior(self.conn, "choice", "yt_b", {"offered": offered})
        lc.record_behavior(self.conn, "choice", "yt_c", {"offered": offered, "series": True})
        self.assertEqual((self.row("yt_a")["picked"], self.row("yt_a")["passed_over"]), (2, 1))
        self.assertEqual((self.row("yt_b")["picked"], self.row("yt_b")["passed_over"]), (1, 2))
        self.assertEqual((self.row("yt_c")["picked"], self.row("yt_c")["passed_over"]), (0, 3))

    def test_auto_advance_is_not_a_pick_and_skips_are_counted(self):
        for ep in ("yt_a", "yt_b"):
            self.episode(ep)
        offered = [{"id": "yt_a"}, {"id": "yt_b"}]
        lc.record_behavior(self.conn, "choice", "yt_a", {"offered": offered, "via": "list"})
        lc.record_behavior(self.conn, "choice", "yt_b", {"offered": offered, "via": "auto"})
        lc.record_behavior(self.conn, "choice", "yt_b", {"offered": offered, "via": "skip"})
        lc.record_behavior(self.conn, "skip", "yt_a", {"fraction": 0.4, "to": "yt_b"})
        lc.record_behavior(self.conn, "skip", "yt_a", {"fraction": 0.1, "to": "yt_b"})
        a, b = self.row("yt_a"), self.row("yt_b")
        self.assertEqual((a["picked"], a["passed_over"]), (1, 0))
        self.assertEqual((b["picked"], b["passed_over"]), (0, 1))   # rolled onto, never chosen
        self.assertEqual((a["skipped_out"], a["skipped_out_at"]), (2, 0.1))
        self.assertEqual(b["skipped_out"], 0)

    def test_upnext_orders_every_ready_video_and_holds_for_the_day(self):
        import datetime as dt
        for i in range(6):
            self.episode(f"yt_{i}")
        ready = [f"yt_{i}" for i in range(6)]
        now = dt.datetime(2026, 11, 29, 12).timestamp()
        a = E.upnext(self.conn, ready, now=now)
        self.assertEqual(sorted(a["order"]), sorted(ready))          # nothing ranked out
        self.assertEqual(a["policy"]["name"], "shuffle")             # no model stored yet
        self.assertEqual(E.upnext(self.conn, list(reversed(ready)), now=now + 3600)["order"],
                         a["order"])                                 # same day → same order
        orders = {tuple(E.upnext(self.conn, ready, now=now + d * 86400)["order"]) for d in range(1, 8)}
        self.assertGreater(len(orders), 1)                           # reshuffled overnight
        self.assertEqual(E.upnext(self.conn, [], now=now)["order"], [])

    def test_deleted_unwatched_survives_as_a_tombstone(self):
        self.episode("yt_gone")
        snap = lc.episode_snapshot(self.conn, "yt_gone")
        lc.record_behavior(self.conn, "removed", "yt_gone", snap)
        lc.purge_episode(self.conn, "yt_gone")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM episodes WHERE id='yt_gone'").fetchone())
        gone = self.row("yt_gone")
        self.assertTrue(gone["removed_unwatched"])
        self.assertEqual(gone["genre"], "vlog")
        self.assertFalse(gone["started"])
        self.assertEqual(E.summary(E.outcomes(self.conn))["removed_unwatched"], 1)

    def test_recent_shows_the_mix_and_what_was_done_with_it(self):
        import datetime as dt
        now = dt.datetime(2026, 9, 20, tzinfo=dt.timezone.utc).timestamp()
        self.episode("yt_v1", genre="vlog", day=10)
        self.sitting("yt_v1", 590, 598, [[0, 598]])
        self.episode("yt_v2", genre="vlog", day=12)
        self.sitting("yt_v2", 100, 100, [[0, 100]])                 # dropped at 17 %
        self.episode("yt_t1", genre="talk", day=14)
        self.sitting("yt_t1", 900, 600, [[0, 600]])                 # replayed
        self.episode("yt_gone", genre="vlog", day=15)
        lc.record_behavior(self.conn, "removed", "yt_gone", lc.episode_snapshot(self.conn, "yt_gone"))
        self.episode("yt_ancient", genre="vlog", day=1)
        self.conn.execute("UPDATE episodes SET processed_at='2026-06-01T10:00:00+00:00' WHERE id='yt_ancient'")
        self.conn.commit()
        r = E.recent(self.conn, days=30, now=now)
        self.assertEqual(r["sent"], 4)                               # the June one is outside the window
        vlog = next(m for m in r["by_genre"] if m["name"] == "vlog")
        self.assertEqual((vlog["sent"], vlog["finished"], vlog["removed_unwatched"]), (3, 1, 1))
        self.assertEqual([x["id"] for x in r["removed_unwatched"]], ["yt_gone"])
        self.assertEqual([x["id"] for x in r["abandoned_early"]], ["yt_v2"])
        self.assertEqual([x["id"] for x in r["replayed"]], ["yt_t1"])

    def test_record_behavior_is_idempotent_and_typed(self):
        self.assertFalse(lc.record_behavior(self.conn, "choice", "yt_a", {}, event_id="e1")["duplicate"])
        self.assertTrue(lc.record_behavior(self.conn, "choice", "yt_a", {}, event_id="e1")["duplicate"])
        with self.assertRaises(ValueError):
            lc.record_behavior(self.conn, "applause", "yt_a")


class TestFit(EngageBase):
    def test_learns_a_channel_and_stores_the_model(self):
        # one channel is always finished, the other always dropped; 80 episodes
        for i in range(80):
            good = i % 2 == 0
            ep = f"yt_{i:03d}"
            self.episode(ep, ch="good" if good else "bad", genre="talk" if good else "vlog",
                         day=1 + i % 20)
            self.conn.execute("UPDATE episodes SET processed_at=? WHERE id=?",
                              (f"2026-09-{1 + i // 4:02d}T{10 + i % 4}:00:00+00:00", ep))
            self.sitting(ep, 590 if good else 100, 598 if good else 100,
                         [[0, 598]] if good else [[0, 100]])
        self.conn.commit()
        rows = E.settled(E.outcomes(self.conn))
        self.assertEqual(len(rows), 80)
        m = E.fit_target(rows, "finished")
        self.assertGreater(m["holdout_auc"], 0.9)
        # the same history, scored: finished channel above dropped channel
        scores = E.predict(m, E.features(rows, "finished"))
        late = list(zip(rows, scores))[-20:]
        self.assertGreater(min(s for r, s in late if r["channel"] == "good"),
                           max(s for r, s in late if r["channel"] == "bad"))
        stored = E.fit(self.conn)
        self.assertEqual(stored["finished"]["n"], 80)
        # with a model stored, up-next favours the better bet without burying the other
        self.episode("yt_new_good", ch="good", genre="talk", day=28)
        self.episode("yt_new_bad", ch="bad", genre="vlog", day=28)
        firsts = collections.Counter()
        import datetime as dt
        for d in range(60):
            u = E.upnext(self.conn, ["yt_new_good", "yt_new_bad"],
                         now=dt.datetime(2027, 1, 1).timestamp() + d * 86400)
            firsts[u["order"][0]] += 1
            self.assertEqual(u["policy"]["name"], "replayed-odds-plackett-luce")
        self.assertGreater(firsts["yt_new_good"] + firsts["yt_new_bad"], 0)
        self.assertEqual(set(u["scores"]), {"yt_new_good", "yt_new_bad"})
        names = {r[0] for r in self.conn.execute("SELECT name FROM models")}
        self.assertTrue({"engage_finished", "engage_replayed"} <= names)

    def test_too_little_history_is_not_fitted(self):
        self.episode("yt_one")
        self.sitting("yt_one", 590, 598, [[0, 598]])
        self.assertIn("skipped", E.fit(self.conn)["finished"])


if __name__ == "__main__":
    unittest.main()
