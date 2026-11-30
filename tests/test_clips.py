"""Clips feed (tools.clips): the window around a pick, the fade-out
schedule, feed order, and the server round trip — sweep cuts, GET /clips
serves only heard lines, a clip sitting credits lines without finishing the
episode."""

import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc
from server import jobqueue as q
from server.app import queue_db_path
from tools import clips
from tools._staging import episode_dir, write_json
from tests.test_server import EP, ServerTestBase


def sents(*spans):
    return [{"idx": i, "start": a, "end": b} for i, (a, b) in enumerate(spans)]


class WindowTest(unittest.TestCase):
    def test_grows_to_about_half_a_minute_with_more_lead_in(self):
        s = sents(*[(i * 4.0, i * 4.0 + 3.5) for i in range(40)])
        lo, hi = clips.window(s, 20)
        span = s[hi]["end"] - s[lo]["start"]
        self.assertGreaterEqual(span, clips.TARGET_SECS)
        self.assertLessEqual(span, clips.MAX_SECS)
        self.assertGreater(20 - lo, hi - 20)

    def test_does_not_cross_a_scene_gap(self):
        s = sents((0, 3), (4, 7), (30, 33), (34, 37), (38, 41), (70, 73))
        self.assertEqual(clips.window(s, 3), (2, 4))

    def test_unknown_sentence(self):
        self.assertIsNone(clips.window(sents((0, 1)), 9))


class FadeTest(unittest.TestCase):
    def test_schedule(self):
        t0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
        iso = lambda d: (t0 + timedelta(days=d)).isoformat()
        at = lambda d: t0 + timedelta(days=d)
        self.assertEqual(clips.fade_due(None, [], at(5)), "retired")
        self.assertEqual(clips.fade_due(iso(0), [], at(0.5)), "wait")
        self.assertEqual(clips.fade_due(iso(0), [], at(1.1)), "due")
        # a showing from before the word was known does not count
        self.assertEqual(clips.fade_due(iso(0), [iso(-3)], at(1.1)), "due")
        # shown once at day 2 → next is 3 days after that
        self.assertEqual(clips.fade_due(iso(0), [iso(2)], at(4)), "wait")
        self.assertEqual(clips.fade_due(iso(0), [iso(2)], at(5.1)), "due")
        shows = [iso(d) for d in range(1, len(clips.FADE_DAYS) + 1)]
        self.assertEqual(clips.fade_due(iso(0), shows, at(900)), "retired")


class OrderTest(unittest.TestCase):
    def test_unseen_first_and_neighbours_differ(self):
        e = lambda i, ep, w: {"id": i, "episode_id": ep, "focus": w, "phase": "learn"}
        entries = [e("a1", "A", "x"), e("a2", "A", "y"), e("b1", "B", "z"), e("b2", "B", "w")]
        out = clips.order(entries, {"a1": ["t", "t"]})
        self.assertNotEqual(out[0]["id"], "a1")
        self.assertGreaterEqual([x["id"] for x in out].index("a1"), 2)
        self.assertNotEqual(out[0]["episode_id"], out[1]["episode_id"])


class ServerClipsTest(ServerTestBase):
    def setUp(self):
        super().setUp()
        self.stage_episode(with_curate=True)
        d = episode_dir(self.cfg, EP)
        write_json(d / "picks.json", [{
            "lemma": "公園", "sentence_idx": 1, "reading": "こうえん",
            "english": "Going to the park.", "notes": "n", "context": "c"}])
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
             "-i", "testsrc=duration=4:size=320x180:rate=5",
             "-f", "lavfi", "-i", "sine=duration=4", "-shortest",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
             str(d / "video.mp4")], check=True)
        conn = q.open_queue(queue_db_path(self.cfg))
        job, _ = q.enqueue(conn, "https://youtu.be/" + EP[3:])
        q.set_state(conn, job["id"], "staged", episode_id=EP, title="犬の話")
        lconn = lc.open_db(self.cfg["ledger_db"])
        lc.record_exposure(lconn, {"id": EP, "title": "犬の話", "source": "x",
                                   "kind": "youtube"}, {})
        lc.update_episode_meta(lconn, EP, columns={"duration": 600.0})

    def sitting(self, sid, played, source=None, secs=4.0):
        body = {"id": sid, "episode_id": EP, "kind": "watch", "day": "2026-11-29",
                "start": "2026-11-29T10:00:00Z", "secs": secs, "reached": played[-1][1],
                "duration": 600.0, "played": played}
        if source:
            body["source"] = source
        r = self.client.post("/viewtime", headers=self.auth, json=body)
        self.assertEqual(r.status_code, 200, r.text)

    def test_cut_serve_and_credit(self):
        self.assertEqual(self.app.state.clip_sweep(), 1)
        self.assertEqual(self.app.state.clip_sweep(), 0)  # nothing left to cut
        mp4, js = clips.clip_paths(self.cfg, EP, 1)
        self.assertTrue(mp4.exists() and js.exists())
        # cut, but the line has not been heard: not served
        self.assertEqual(self.client.get("/clips", headers=self.auth).json()["clips"], [])
        self.sitting("v1", [[0.0, 4.0]])
        feed = self.client.get("/clips", headers=self.auth).json()
        self.assertEqual(len(feed["clips"]), 1)
        c = feed["clips"][0]
        self.assertEqual((c["focus"], c["why"], c["title"]), ("公園", "pick", "犬の話"))
        self.assertEqual([s["idx"] for s in c["sentences"]], [0, 1])
        self.assertIn("tokens", c["sentences"][1])
        r = self.client.get(f"/clips/{EP}/1.mp4?t=sekrit")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(f"/clips/{EP}/..%2f..%2fledger.db?t=sekrit").status_code, 404)
        # a clip sitting: its lines are credited, the episode is not "finished"
        for i in range(200):
            self.sitting(f"c{i}", [[0.0, 4.0]], source="clip")
        lconn = lc.open_db(self.cfg["ledger_db"])
        self.assertEqual(len(lc.load_coverage(lconn)[EP]["ranges"]), 201)
        self.assertEqual(lconn.execute(
            "SELECT watched FROM episodes WHERE id = ?", (EP,)).fetchone()[0], 0)
        # the event
        r = self.client.post("/events", headers=self.auth, json={
            "id": "e1", "kind": "clip", "episode_id": EP, "clip": c["id"],
            "secs": 12, "loops": 2, "dur": 4.6, "opened": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(list(clips.shown_log(lconn)), [c["id"]])
        # 👎: out of the rotation, and no longer one of its word's clips
        r = self.client.post("/events", headers=self.auth, json={
            "id": "f1", "kind": "clip_flag", "episode_id": EP, "clip": c["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(clips.flagged(lconn), {c["id"]})
        self.assertEqual(self.client.get("/clips", headers=self.auth).json()["clips"], [])
        self.assertEqual(self.app.state.clip_sweep(), 0)  # the pick is not re-cut

    def test_sweep_on_request(self):
        conn = q.open_queue(queue_db_path(self.cfg))
        self.assertEqual(clips.uncut(self.cfg, q.list_jobs(conn)), {EP: [1, 1]})
        self.assertEqual(self.client.post("/clips/sweep").status_code, 401)
        r = self.client.post("/clips/sweep", headers=self.auth)
        self.assertEqual((r.status_code, r.json()), (200, {"cut": 1}))
        self.assertEqual(self.client.post("/clips/sweep", headers=self.auth).json(), {"cut": 0})
        self.assertEqual(clips.uncut(self.cfg, q.list_jobs(conn)), {})

    def test_clips_outlive_the_episode(self):
        self.app.state.clip_sweep()
        self.sitting("v1", [[0.0, 4.0]])
        self.assertEqual(self.client.delete(f"/jobs/{EP}", headers=self.auth).status_code, 200)
        self.join_purge(EP)
        self.assertTrue(clips.clip_paths(self.cfg, EP, 1)[0].exists())

    def test_known_word_fades_instead_of_vanishing(self):
        self.app.state.clip_sweep()
        self.sitting("v1", [[0.0, 4.0]])
        lconn = lc.open_db(self.cfg["ledger_db"])
        now = datetime.now(timezone.utc)
        entry = clips.load_index(self.cfg)[0]
        known = lambda *_: {"公園"}
        with unittest.mock.patch.object(lc, "known_words", known):
            self.assertEqual(clips.servable(self.cfg, lconn, now), [])  # no log row: retired
            lconn.execute(
                "INSERT INTO status_log (lemma, kind, from_status, to_status, ts) "
                "VALUES ('公園', 'word', 'learning', 'known', ?)",
                ((now - timedelta(days=2)).isoformat(),))
            got = clips.servable(self.cfg, lconn, now)
            self.assertEqual([(e["id"], e["phase"]) for e in got], [(entry["id"], "fade")])
            self.assertEqual(clips.servable(self.cfg, lconn, now - timedelta(days=1.5)), [])

    def test_sync_names_the_set_the_phone_holds(self):
        self.app.state.clip_sweep()
        self.sitting("v1", [[0.0, 4.0]])
        post = lambda **body: self.client.post("/clips/sync", headers=self.auth, json=body)
        self.assertEqual(self.client.post("/clips/sync", json={}).status_code, 401)
        entry = clips.load_index(self.cfg)[0]
        got = post(have=[], limit=50).json()
        self.assertEqual([c["id"] for c in got["clips"]], [entry["id"]])
        self.assertEqual(got["clips"][0], {"id": entry["id"], "episode_id": EP, "sentence_idx": 1,
                                           "focus": "公園", "why": "pick"})
        full = self.client.post("/clips/bundles", headers=self.auth, json={"ids": [entry["id"], "x:1"]}).json()
        self.assertEqual([c["id"] for c in full["clips"]], [entry["id"]])
        self.assertIn("tokens", full["clips"][0]["sentences"][1])
        # the word turns known today: nothing to show now, but the clip's
        # first fade-out showing is a day off — it rides along, dated
        lconn = lc.open_db(self.cfg["ledger_db"])
        now = datetime.now(timezone.utc)
        lconn.execute(
            "INSERT INTO status_log (lemma, kind, from_status, to_status, ts) "
            "VALUES ('公園', 'word', 'learning', 'known', ?)", (now.isoformat(),))
        with unittest.mock.patch.object(lc, "known_words", lambda *_: {"公園"}):
            snap = clips.ledger_snapshot(self.cfg, lconn, fresh=True)
            self.assertEqual(clips.feed(self.cfg, lconn)["clips"], [])
            got = clips.sync(self.cfg, lconn, have=[entry["id"]], limit=50)
            self.assertEqual([(c["id"], c["why"]) for c in got["clips"]], [(entry["id"], "fade")])
            due = datetime.fromisoformat(got["clips"][0]["due_at"].replace("Z", "+00:00"))
            self.assertAlmostEqual((due - now).total_seconds(), 86400, delta=5)
            # too far off to hold yet
            far = now - timedelta(days=30)
            self.assertEqual(clips.sync(self.cfg, lconn, limit=50, now=far)["clips"], [])
            self.assertTrue(snap["known"])

    def test_sync_keeps_what_the_phone_holds_and_tops_up(self):
        E = lambda i, **kw: {"id": f"e{i}:{i}", "episode_id": f"e{i}", "sentence_idx": i,
                             "focus": f"w{i}", "phase": "learn", **kw}
        ready = [E(i) for i in range(6)] + [E(6, phase="fade")]
        soon = [E(7, phase="fade", due_at="2026-12-03T00:00:00Z"),
                E(8, phase="fade", due_at="2026-12-02T00:00:00Z"),
                E(9, phase="fade", due_at="2026-12-04T00:00:00Z", focus="w8")]
        snap = {"known": set(), "unknown": set(), "interest": set(), "should": [], "confirm": set()}
        with unittest.mock.patch.object(clips, "servable", lambda *a, **k: ready + soon), \
                unittest.mock.patch.object(clips, "ledger_snapshot", lambda *a, **k: snap), \
                unittest.mock.patch.object(clips, "shown_log", lambda *a: {}), \
                unittest.mock.patch.object(clips, "_serve", lambda cfg, snap, chosen, pool: {"clips": chosen}):
            got = [e["id"] for e in clips.sync(self.cfg, None, have=["e3:3", "e4:4", "gone:1"], limit=5)["clips"]]
        # held ones stay, the due fade-out and the soonest dated one come, one seat is left to the feed
        self.assertEqual(len(got), 5)
        self.assertTrue({"e3:3", "e4:4", "e6:6", "e8:8"} <= set(got))
        self.assertEqual(got[-1], "e8:8")   # dated clips last
        self.assertNotIn("e9:9", got)       # one clip a word


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
