import tempfile
import unittest
from pathlib import Path

from server import jobqueue as Q
from tools import daily

SHOW = daily.SHOWS[0]


def feed(_cid):
    return [
        {"video_id": "oldOLDold01", "title": "2026年 12月1日（火）コメンテーター：A",
         "meta": {"published": "2026-12-01T18:46:35+00:00"}},
        {"video_id": "clip", "title": "【切り抜き】特集",
         "meta": {"published": "2026-12-02T03:00:00+00:00"}},
        {"video_id": "newNEWnew02", "title": "2026年 12月2日（水）コメンテーター：B",
         "meta": {"published": "2026-12-01T23:09:21+00:00"}},
    ]


class DailyTest(unittest.TestCase):
    def test_newest_full_episode_only(self):
        self.assertEqual(daily.newest(SHOW, feed)["video_id"], "newNEWnew02")

    def test_enqueue_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"work_dir": d}
            first = daily.run(cfg, True, feed)[0]
            again = daily.run(cfg, True, feed)[0]
            self.assertTrue(first["created"])
            self.assertFalse(again["created"])
            jobs = Q.list_jobs(Q.open_queue(Path(d) / "queue.db"))
            self.assertEqual([j["id"] for j in jobs], ["yt_newNEWnew02"])

    def test_backlog_when_newest_watched(self):
        with tempfile.TemporaryDirectory() as d:
            conn = Q.open_queue(Path(d) / "queue.db")
            Q.enqueue(conn, "https://www.youtube.com/watch?v=newNEWnew02")
            Q.set_state(conn, "yt_newNEWnew02", "watched")
            row = daily.run({"work_dir": d}, True, feed)[0]
            self.assertEqual(row["video_id"], "oldOLDold01")
            self.assertTrue(row["backlog"] and row["created"])
            Q.set_state(conn, "yt_oldOLDold01", "reconciled")
            self.assertIn("error", daily.run({"work_dir": d}, True, feed)[0])

    def test_empty_feed(self):
        row = daily.run({"work_dir": tempfile.mkdtemp()}, False, lambda _c: [])[0]
        self.assertIn("unreadable", row["error"])

    def test_all_watched_is_not_unreadable(self):
        with tempfile.TemporaryDirectory() as d:
            conn = Q.open_queue(Path(d) / "queue.db")
            for v in ("newNEWnew02", "oldOLDold01"):
                Q.enqueue(conn, f"https://www.youtube.com/watch?v={v}")
                Q.set_state(conn, f"yt_{v}", "watched")
            row = daily.run({"work_dir": d}, False, feed)[0]
            self.assertEqual(row["error"], "no unwatched episode in the feed")

    def test_stale_feed_asks_the_channel_page(self):
        with tempfile.TemporaryDirectory() as d:
            conn = Q.open_queue(Path(d) / "queue.db")
            for v in ("newNEWnew02", "oldOLDold01"):
                Q.enqueue(conn, f"https://www.youtube.com/watch?v={v}")
                Q.set_state(conn, f"yt_{v}", "watched")
            fresh = lambda c: [{"video_id": "tomorrow003", "meta": {},
                                "title": "2026年 12月3日（木）コメンテーター：C"}] + feed(c)
            row = daily.run({"work_dir": d}, True, feed, uploads=fresh)[0]
            self.assertEqual(row["video_id"], "tomorrow003")
            self.assertTrue(row["created"])

    def test_feed_falls_back_to_uploads(self):
        calls = []
        rss, up = daily.channel_rss, daily.channel_uploads
        daily.channel_rss = lambda c: calls.append("rss") or []
        daily.channel_uploads = lambda c: calls.append("up") or feed(c)
        try:
            items = daily.channel_feed("x", sleep=lambda s: None)
        finally:
            daily.channel_rss, daily.channel_uploads = rss, up
        self.assertEqual(calls, ["rss", "rss", "rss", "up"])
        self.assertEqual(len(items), 3)


if __name__ == "__main__":
    unittest.main()
