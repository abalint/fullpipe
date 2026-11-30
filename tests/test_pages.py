"""5ch thread helper (tools.pages — the newsroom's reader): URL parsing,
thread HTML → posts, and the server refusing a thread URL at enqueue. Fixture
markup mirrors the live classic read.cgi structure (asahi.5ch.io, 2026-08)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import jobqueue as q
from tools import pages as PG
from tests.test_server import ServerTestBase

URL = "https://itest.5ch.io/asahi/test/read.cgi/newsplus/1787045314"
PAGE_EP = "page_5ch_newsplus_1787045314"

THREAD_HTML = """
<html><head><title>t</title></head><body>
<h1 id="threadtitle">【テスト】犬が公園で走る  [記者★]
</h1>
<div id="1" data-date="NG" data-userid="ID:abc123" data-id="1" class="clear post">
<div open="" class="post-header"><div><span class="postid">1</span>
<span class="postusername"><b>記者 ★</b></span></div>
<span><span class="date">2026/08/18(火) 18:28:34.19</span>
<span class="uid">ID:abc123</span></span></div>
<div class="post-content"> 犬が走る。公園へ行く。 <br>  <br> 詳しくは
<a href="https://example.com/x" rel="noopener" target="_blank">リンク</a> </div></div>
<div id="2" data-date="NG" data-userid="ID:def456" data-id="2" class="clear post">
<div open="" class="post-header"><div><span class="postid">2</span>
<span class="postusername">名無しどんぶらこ</span></div>
<span><span class="date">2026/08/18(火) 18:29:47.15</span>
<span class="uid">ID:def456</span></span></div>
<div class="post-content"> <a href="../test/read.cgi/newsplus/1787045314/1"
rel="noopener noreferrer" target="_blank" class="reply_link">&gt;&gt;1</a> <br>
猫のほうが速い！ </div></div>
</body></html>
"""


class TestUrlParsing(unittest.TestCase):
    def test_itest_and_classic_forms_agree(self):
        for u in (URL,
                  "https://asahi.5ch.net/test/read.cgi/newsplus/1787045314/",
                  "https://asahi.5ch.io/test/read.cgi/newsplus/1787045314/l50"):
            self.assertEqual(PG.page_episode_id(u), PAGE_EP, u)

    def test_non_page_sources_pass_through(self):
        for u in ("https://www.youtube.com/watch?v=abcDEF12345",
                  "https://itest.5ch.io/subback/newsplus",
                  "/Users/x/video.mp4", ""):
            self.assertIsNone(PG.page_episode_id(u), u)

    def test_derive_job_id_routes_pages(self):
        self.assertEqual(q.derive_job_id(URL), PAGE_EP)
        # different URL forms of the same thread → same job (idempotent enqueue)
        self.assertEqual(
            q.derive_job_id("https://asahi.5ch.net/test/read.cgi/newsplus/1787045314/"),
            PAGE_EP)

    def test_job_dict_kind_from_prefix(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            conn = q.open_queue(Path(tmp) / "queue.db")
            page_job, _ = q.enqueue(conn, URL)
            vid_job, _ = q.enqueue(conn, "https://youtu.be/abcDEF12345")
            self.assertEqual(page_job["kind"], "page")
            self.assertEqual(vid_job["kind"], "episode")


class TestParseThread(unittest.TestCase):
    def test_posts_and_bodies(self):
        t = PG.parse_thread(THREAD_HTML)
        self.assertEqual(t["title"], "【テスト】犬が公園で走る  [記者★]")
        self.assertEqual(len(t["posts"]), 2)
        p1, p2 = t["posts"]
        self.assertEqual((p1["n"], p1["name"], p1["uid"]),
                         (1, "記者 ★", "abc123"))
        # sentences intact, blank line kept, anchor collapsed to its href
        self.assertEqual(p1["body"].split("\n"),
                         ["犬が走る。公園へ行く。", "",
                          "詳しくは", "https://example.com/x"])
        self.assertEqual(p2["replies_to"], [1])
        self.assertTrue(p2["body"].startswith(">>1"))

    def test_empty_thread_raises(self):
        with self.assertRaises(RuntimeError):
            PG.parse_thread("<html><body>nothing here</body></html>")

    def test_split_sentences(self):
        self.assertEqual(PG.split_sentences("犬が走る。公園へ行く。"),
                         ["犬が走る。", "公園へ行く。"])
        self.assertEqual(PG.split_sentences("ｷﾀ━━━━(ﾟ∀ﾟ)━━━━!!"),
                         ["ｷﾀ━━━━(ﾟ∀ﾟ)━━━━!!"])


class TestThreadsAreNotQueued(ServerTestBase):
    """The standalone thread reader is gone: 5ch comes through the news."""

    def test_enqueue_refuses_a_thread_url(self):
        r = self.client.post("/jobs", headers=self.auth, json={"source": URL})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("news", r.json()["detail"])
        self.assertEqual(self.client.get("/jobs", headers=self.auth).json(), [])
        self.assertEqual(
            self.client.get(f"/page/{PAGE_EP}", headers=self.auth).status_code, 404)



if __name__ == "__main__":
    unittest.main()
