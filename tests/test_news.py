"""News tests: article validation, the block / sentence structure, staging
(real coverage, temp ledger), the edition index, and the news-aware server
routes. No network anywhere — an article is authored, not fetched."""

import copy
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc
from server import jobqueue as q
from tools import news as N
from tools._staging import episode_dir, read_json
from tests.test_server import ServerTestBase

ARTICLE = {
    "date": "2026-11-28",
    "desk": "local",
    "form": "written",
    "key": "park-dog",
    "headline": "公園で犬が走る。",
    "summary": "犬が公園へ行く。猫も行く。",
    "note": "町の話。",
    "body": ["犬が走る。公園へ行く。", "", "猫のほうが速い！\n犬は遅い。"],
    "reactions": [
        {"text": "犬が好き。", "site": "5ch", "native": True, "camp": "犬"},
        {"text": "猫が好き。", "site": "reddit", "native": False, "camp": "猫"},
    ],
    "sources": [{"title": "Dogs in the park", "url": "https://example.com/dogs", "lang": "en"}],
    "story": "park-animals",
    "rank": 20,
}
EP = "news_20261128_park-dog"


def article(**over):
    a = copy.deepcopy(ARTICLE)
    a.update(over)
    return a


class TestValidate(unittest.TestCase):
    def test_good_article_passes(self):
        N.validate(article())

    def test_every_problem_is_reported_at_once(self):
        with self.assertRaises(N.ArticleError) as cm:
            N.validate({"date": "28/11/2026", "form": "essay", "body": []})
        msg = str(cm.exception)
        for part in ("date", "desk", "form", "headline", "summary", "body"):
            self.assertIn(part, msg)

    def test_created_item_needs_a_source(self):
        with self.assertRaises(N.ArticleError) as cm:
            N.validate(article(sources=[]))
        self.assertIn("at least one source", str(cm.exception))

    def test_native_item_needs_its_origin(self):
        with self.assertRaises(N.ArticleError):
            N.validate(article(form="native", sources=[]))
        N.validate(article(form="native", sources=[],
                           origin={"site": "NHK", "url": "https://example.jp/a"}))

    def test_reaction_must_say_whose_japanese_it_is(self):
        with self.assertRaises(N.ArticleError) as cm:
            N.validate(article(reactions=[{"text": "犬。", "site": "reddit"}]))
        self.assertIn("native", str(cm.exception))

    def test_bad_key_refused(self):
        with self.assertRaises(N.ArticleError):
            N.validate(article(key="../../etc"))


class TestStructure(unittest.TestCase):
    def test_id_from_key_or_stable_hash(self):
        self.assertEqual(N.article_id(article()), EP)
        a, b = article(key=None), article(key=None)
        self.assertEqual(N.article_id(a), N.article_id(b))
        self.assertNotEqual(N.article_id(a), N.article_id(article(key=None, headline="別の話。")))
        self.assertTrue(N.is_news_id(N.article_id(a)))

    def test_blocks_index_the_sentence_track(self):
        sentences, blocks = N.build_blocks(article())
        self.assertEqual([b["role"] for b in blocks],
                         ["headline", "summary", "note", "body", "body", "reaction", "reaction"])
        texts = [t for _, t in sentences]
        # summary: one line, two sentences
        self.assertEqual(blocks[1]["lines"], [[texts.index("犬が公園へ行く。"), texts.index("猫も行く。")]])
        # the blank paragraph is dropped; a paragraph's own line break is kept
        self.assertEqual(len(blocks[4]["lines"]), 2)
        # every sentence belongs to exactly one block, in order
        flat = [i for b in blocks for line in b["lines"] for i in line]
        self.assertEqual(flat, list(range(len(sentences))))
        # a sentence's block is the block that lists it
        for bi, b in enumerate(blocks):
            for line in b["lines"]:
                for i in line:
                    self.assertEqual(sentences[i][0], bi)

    def test_reactions_carry_native_flag_and_camp(self):
        _, blocks = N.build_blocks(article())
        r1, r2 = blocks[-2], blocks[-1]
        self.assertEqual((r1["site"], r1["native"], r1["camp"]), ("5ch", True, "犬"))
        self.assertEqual((r2["site"], r2["native"]), ("reddit", False))

    def test_job_kind_and_text_kind(self):
        self.assertEqual(q.job_kind(EP), "news")
        self.assertTrue(q.is_text_kind(EP))


class TestStaging(ServerTestBase):
    def test_proofed_readings_reach_the_tokens_and_survive_a_re_add(self):
        from tools import units as U
        from engine import lemma as L
        row = N.add(article(), self.cfg, log=lambda m: None)
        self.assertFalse(row["proofed"])
        ep_dir = episode_dir(self.cfg, EP)
        sents = read_json(ep_dir / "transcript.json")["sentences"]
        # answer every mark with the draft, and re-read 公園 in the headline
        text, marks = U.sheet(self.cfg, EP)
        self.assertIn("公園[こうえん]", text)
        checks = dict(marks)
        ti = next(i for i, t in enumerate(L.tokenize(sents[0]["text"])) if t.surface == "公園")
        checks[f"0.{ti}"] = "ぱーく"
        st = U.apply(self.cfg, EP, {"episode_id": EP, "checks": checks, "fixes": []},
                     log=lambda m: None)
        self.assertTrue(st["proofed"])
        cov = read_json(ep_dir / "coverage.json")
        self.assertEqual(cov["sentences"][0]["tokens"][ti]["r"], "ぱーく")
        self.assertTrue(cov["units"]["proofed"])
        it = N.load_edition(self.cfg, "2026-11-28")["items"][0]
        self.assertTrue(it["proofed"] and it["updated_at"])
        self.assertEqual(N.unproofed(self.cfg, "2026-11-28"), [])
        # a marked token left unanswered is refused
        with self.assertRaises(U.UnitsError):
            U.apply(self.cfg, EP, {"checks": {"0.99": "あ"}, "fixes": []}, log=lambda m: None)
        # a re-add with one sentence changed keeps the rest, and says so
        row = N.add(article(summary="犬が公園を走る。"), self.cfg, log=lambda m: None)
        self.assertFalse(row["proofed"])
        cov = read_json(ep_dir / "coverage.json")
        self.assertEqual(cov["sentences"][0]["tokens"][ti]["r"], "ぱーく")
        self.assertEqual(cov["units"]["sentences"] - cov["units"]["proofed_sentences"], 1)

    def test_add_stages_episode_and_edition(self):
        row = N.add(article(), self.cfg, log=lambda m: None)
        self.assertEqual(row["id"], EP)
        ep_dir = episode_dir(self.cfg, EP)
        transcript = read_json(ep_dir / "transcript.json")
        doc = read_json(ep_dir / "news.json")
        cov = read_json(ep_dir / "coverage.json")
        self.assertEqual(read_json(ep_dir / "article.json")["headline"], ARTICLE["headline"])

        self.assertEqual(transcript["episode"]["kind"], "news")
        self.assertEqual(transcript["episode"]["source"], "https://example.com/dogs")
        self.assertEqual(len(cov["sentences"]), len(transcript["sentences"]))
        # pseudo-time: a sentence starts at its block's slot
        self.assertEqual(doc["page_secs"], N.BLOCK_SECS)
        self.assertEqual(doc["duration"], doc["block_count"] * N.BLOCK_SECS)
        for bi, b in enumerate(doc["blocks"]):
            for line in b["lines"]:
                for i in line:
                    self.assertEqual(transcript["sentences"][i]["start"], bi * N.BLOCK_SECS)

        # ledger: a read-kind episode, inert until read, page words stamped
        conn = lc.open_db(self.cfg["ledger_db"])
        r = conn.execute("SELECT kind, watched FROM episodes WHERE id=?", (EP,)).fetchone()
        self.assertEqual((r["kind"], r["watched"]), ("news", 0))
        self.assertEqual(lc.episode_medium("news"), "read")

        edition = N.load_edition(self.cfg, "2026-11-28")
        self.assertEqual([it["id"] for it in edition["items"]], [EP])
        self.assertEqual(edition["items"][0]["blocks"], doc["block_count"])
        self.assertEqual(N.latest_edition_date(self.cfg), "2026-11-28")
        # never a queue row
        self.assertIsNone(q.get_job(q.open_queue(Path(self.cfg["work_dir"]) / "queue.db"), EP))

    def test_re_add_replaces_instead_of_duplicating(self):
        N.add(article(), self.cfg, log=lambda m: None)
        N.add(article(summary="犬が公園を走る。"), self.cfg, log=lambda m: None)
        edition = N.load_edition(self.cfg, "2026-11-28")
        self.assertEqual(len(edition["items"]), 1)
        self.assertIn("updated_at", edition["items"][0])
        texts = [s["text"] for s in read_json(episode_dir(self.cfg, EP) / "transcript.json")["sentences"]]
        self.assertIn("犬が公園を走る。", texts)
        self.assertNotIn("猫も行く。", texts)

    def test_edition_order_urgent_then_rank(self):
        N.add(article(key="b", headline="二番。", rank=20), self.cfg, log=lambda m: None)
        N.add(article(key="a", headline="一番。", rank=10), self.cfg, log=lambda m: None)
        N.add(article(key="u", headline="大雪。", rank=90, urgent=True), self.cfg, log=lambda m: None)
        ids = [it["id"] for it in N.load_edition(self.cfg, "2026-11-28")["items"]]
        self.assertEqual(ids, ["news_20261128_u", "news_20261128_a", "news_20261128_b"])

    def test_edition_deals_the_desks_out_in_turn(self):
        rows = [dict(desk=d, rank=r, id=f"{d}{r}") for d, r in
                [("japan", 40), ("japan", 41), ("local", 5), ("local", 6), ("local", 7),
                 ("games", 90), ("comics", 95), ("zzz", 1)]]
        rows.append(dict(desk="japan", rank=99, id="alert", urgent=True))
        self.assertEqual([r["id"] for r in N._order(rows)], [
            "alert",                                       # urgent first
            "local5", "games90", "comics95", "japan40",    # one per desk, in rotation
            "zzz1",                                        # an unlisted desk after them
            "local6", "japan41", "local7"])

    def test_check_reports_without_staging_or_recording(self):
        out = N.check(article(), self.cfg)
        self.assertEqual(out["id"], EP)
        self.assertEqual(out["known_share"], 0.0)  # empty ledger: nothing known
        lemmas = {u["lemma"] for u in out["unknown"]}
        self.assertTrue({"犬", "公園", "猫"} <= lemmas)
        self.assertEqual(out["unknown"][0]["lemma"], "犬")  # most frequent first
        self.assertIn("body", out["known_share_by_role"])
        self.assertFalse(episode_dir(self.cfg, EP).exists())
        conn = lc.open_db(self.cfg["ledger_db"])
        self.assertIsNone(conn.execute("SELECT 1 FROM episodes WHERE id=?", (EP,)).fetchone())

    def test_dismiss_is_a_reversible_flag_that_survives_a_correction(self):
        N.add(article(), self.cfg, log=lambda m: None)
        row = N.set_dismissed(self.cfg, EP)
        self.assertTrue(row["dismissed"])
        self.assertTrue(episode_dir(self.cfg, EP).exists())  # nothing deleted
        N.add(article(summary="犬が公園を走る。"), self.cfg, log=lambda m: None)
        self.assertTrue(N.load_edition(self.cfg, "2026-11-28")["items"][0]["dismissed"])
        row = N.set_dismissed(self.cfg, EP, False)
        self.assertNotIn("dismissed", row)
        with self.assertRaises(KeyError):
            N.set_dismissed(self.cfg, "news_20261128_nope")
        with self.assertRaises(KeyError):
            N.set_dismissed(self.cfg, "yt_abc")

    def test_status_row_can_stand_alone(self):
        N.set_status(self.cfg, "2026-11-29", "built 0 · failed: reddit unreachable")
        edition = N.load_edition(self.cfg, "2026-11-29")
        self.assertEqual(edition["items"], [])
        self.assertIn("reddit", edition["status"])


class TestClips(ServerTestBase):
    def test_window_reaches_back_and_one_day_forward(self):
        self.assertEqual(N.clip_window("2026-11-28", 2), ("20261126", "20261129"))
        self.assertEqual(N.clip_window("2026-12-01", 2), ("20261129", "20261202"))

    def test_find_clips_keeps_only_recent_story_clips(self):
        flat = {"entries": [
            {"id": "aaaaaaaaaaa", "title": "三軒茶屋で男性死亡(2026年11月29日)", "duration": 83},
            {"id": "bbbbbbbbbbb", "title": "【ニュースライブ】きょうのニュース", "duration": 300},   # live
            {"id": "ccccccccccc", "title": "三軒茶屋 特集", "duration": 4000},                     # too long
            {"id": "ddddddddddd", "title": "三軒茶屋 去年の事件", "duration": 60},                  # old
        ]}
        dates = {"aaaaaaaaaaa": "20261129", "ddddddddddd": "20251101"}
        looked_up = []

        class FakeYDL:
            def __init__(self, flat_mode): self.flat_mode = flat_mode
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def extract_info(self, url, download=False):
                if self.flat_mode:
                    return flat
                vid = url.split("v=")[1]
                looked_up.append(vid)
                return {"upload_date": dates[vid], "title": f"full {vid}", "duration": 83}

        with unittest.mock.patch.object(N, "_ydl", lambda flat, playlistend=None: FakeYDL(flat)):
            out = N.find_clips("三軒茶屋", "2026-11-28", channels={"ANN": "UCx"},
                               pause=0, log=lambda m: None)
        self.assertEqual([c["id"] for c in out], ["aaaaaaaaaaa"])
        self.assertEqual(out[0]["channel"], "ANN")
        self.assertEqual(out[0]["upload_date"], "20261129")
        # the live stream and the over-long video cost no lookup
        self.assertEqual(looked_up, ["aaaaaaaaaaa", "ddddddddddd"])

    def test_attach_queues_a_light_job_and_pairs_the_item(self):
        N.add(article(), self.cfg, log=lambda m: None)
        out = N.attach(self.cfg, EP, "https://www.youtube.com/watch?v=abcDEF12345",
                       log=lambda m: None)
        self.assertEqual(out["video"], "yt_abcDEF12345")
        self.assertTrue(out["queued"])
        conn = q.open_queue(Path(self.cfg["work_dir"]) / "queue.db")
        job = q.get_job(conn, "yt_abcDEF12345")
        self.assertTrue(job["light"])
        self.assertEqual(job["state"], "queued")
        self.assertEqual(read_json(episode_dir(self.cfg, EP) / "news.json")["video"], "yt_abcDEF12345")
        row = N.load_edition(self.cfg, "2026-11-28")["items"][0]
        self.assertEqual(row["video"], "yt_abcDEF12345")
        self.assertIn("updated_at", row)
        # a correction re-added from the stored article keeps the pairing
        N.add(read_json(episode_dir(self.cfg, EP) / "article.json"), self.cfg, log=lambda m: None)
        self.assertEqual(N.load_edition(self.cfg, "2026-11-28")["items"][0]["video"], "yt_abcDEF12345")
        # idempotent; bare ids and yt_ ids accepted; junk refused
        self.assertFalse(N.attach(self.cfg, EP, "yt_abcDEF12345", log=lambda m: None)["queued"])
        with self.assertRaises(N.ArticleError):
            N.attach(self.cfg, EP, "not a video", log=lambda m: None)
        with self.assertRaises(KeyError):
            N.attach(self.cfg, "news_20261128_nope", "abcDEF12345", log=lambda m: None)

    def test_light_job_stages_without_curation_and_is_not_stock(self):
        from server import worker as W
        from tools import stock
        conn = q.open_queue(Path(self.cfg["work_dir"]) / "queue.db")
        job, _ = q.enqueue(conn, "https://www.youtube.com/watch?v=abcDEF12345", light=True)
        heavy, _ = q.enqueue(conn, "https://www.youtube.com/watch?v=zzzZZZ99999")
        self.assertFalse(stock.is_youtube_job(job))
        self.assertTrue(stock.is_youtube_job(heavy))
        record = {"episode": {"id": "yt_abcDEF12345", "title": "クリップ", "kind": "youtube"}}
        with unittest.mock.patch.object(W, "acquire", return_value=record), \
             unittest.mock.patch.object(W, "stage_video", return_value=None), \
             unittest.mock.patch.object(W, "run_coverage", return_value={}):
            W.process_job(self.cfg, conn, job, log=lambda m: None)
            record["episode"]["id"] = "yt_zzzZZZ99999"
            W.process_job(self.cfg, conn, heavy, log=lambda m: None)
        self.assertEqual(q.get_job(conn, job["id"])["state"], "staged")
        self.assertEqual(q.get_job(conn, heavy["id"])["state"], "prepared")


class TestRoutes(ServerTestBase):
    def test_frontpage_empty_install(self):
        r = self.client.get("/frontpage", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])
        self.assertEqual(r.json()["dates"], [])
        self.assertEqual(self.client.get("/frontpage").status_code, 401)

    def test_frontpage_item_read_and_taps(self):
        N.add(article(), self.cfg, log=lambda m: None)
        N.add(article(date="2026-11-27", key="old", headline="昨日の話。"),
              self.cfg, log=lambda m: None)
        N.set_status(self.cfg, "2026-11-28", "built 1")

        fp = self.client.get("/frontpage", headers=self.auth).json()
        self.assertEqual(fp["date"], "2026-11-28")  # latest by default
        self.assertEqual(fp["status"], "built 1")
        self.assertEqual(fp["dates"], ["2026-11-28", "2026-11-27"])
        self.assertEqual([(it["id"], it["read"]) for it in fp["items"]], [(EP, False)])
        old = self.client.get("/frontpage?date=2026-11-27", headers=self.auth).json()
        self.assertEqual(old["items"][0]["id"], "news_20261127_old")
        self.assertEqual(
            self.client.get("/frontpage?date=nope", headers=self.auth).status_code, 422)

        doc = self.client.get(f"/news/{EP}", headers=self.auth)
        self.assertEqual(doc.status_code, 200)
        self.assertEqual(doc.json()["blocks"][0]["role"], "headline")
        self.assertEqual(self.client.get("/news/news_nope", headers=self.auth).status_code, 404)
        self.assertEqual(self.client.get("/news/yt_nope", headers=self.auth).status_code, 404)

        # the shared sidecars work for a news id with no queue row behind it
        t = self.client.get(f"/transcript/{EP}", headers=self.auth)
        self.assertEqual(t.status_code, 200)
        self.assertTrue(t.json()["sentences"][0]["tokens"])

        # taps: ledger evidence only — no card selection
        r = self.client.post("/taps", headers=self.auth, json={
            "episode_id": EP, "batch_id": "n1", "taps": [["公園", "k"]]})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["page"])
        self.assertIsNone(r.json()["cards_selected"])

        # finished reading: exposures activate, never cards; the row reads back
        r = self.client.post(f"/watched/{EP}", headers=self.auth, json={"cards": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["cards"]["note"], "news — no cards")
        self.join_closeout(EP)
        fp = self.client.get("/frontpage", headers=self.auth).json()
        self.assertTrue(fp["items"][0]["read"])

        # swipe it away and bring it back
        r = self.client.post(f"/news/{EP}/dismiss", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.client.get("/frontpage", headers=self.auth).json()["items"][0]["dismissed"])
        r = self.client.post(f"/news/{EP}/dismiss", headers=self.auth, json={"dismissed": False})
        self.assertNotIn("dismissed", r.json())
        self.assertEqual(self.client.post("/news/news_20261128_nope/dismiss",
                                          headers=self.auth).status_code, 404)


if __name__ == "__main__":
    unittest.main()


class TestThumbs(ServerTestBase):
    """tools.thumbs — a picture per front-page item, for the phone's feed."""

    PAGE = ('<html><head><meta name="twitter:image" content="/tw.png">'
            "<meta content='https://img.example/a.jpg?x=1&amp;y=2' property='og:image'>"
            "</head></html>")

    @staticmethod
    def _png(w, h, flat=False):
        import io
        from PIL import Image
        buf = io.BytesIO()
        im = Image.new("RGBA", (w, h), (200, 30, 30, 255))
        if not flat:  # a picture has more than one colour in it
            px = im.load()
            for x in range(w):
                for y in range(0, h, 4):
                    px[x, y] = (x * 255 // w, y * 255 // h, 90, 255)
                    if y + 1 < h:
                        px[x, y + 1] = (y * 255 // h, 40, x * 255 // w, 255)
        im.save(buf, "PNG")
        return buf.getvalue()

    def test_page_image_prefers_og_and_resolves(self):
        from tools import thumbs as T
        self.assertEqual(T.page_image(self.PAGE, "https://site.example/a/b"),
                         "https://img.example/a.jpg?x=1&y=2")
        self.assertEqual(T.page_image('<meta name="twitter:image" content="/tw.png">',
                                      "https://site.example/a/b"), "https://site.example/tw.png")
        self.assertIsNone(T.page_image("<html></html>", "https://site.example"))

    def test_ensure_stores_a_small_jpeg_and_remembers_a_miss(self):
        from tools import thumbs as T
        N.add(article(), self.cfg, log=lambda m: None)
        calls = []

        def get(url, limit):
            calls.append(url)
            if url.startswith("https://img.example/"):
                return self._png(1600, 900), "image/png"
            return self.PAGE.encode(), "text/html; charset=utf-8"

        self.assertIsNone(T.state(self.cfg, EP))
        path = T.ensure(self.cfg, EP, get=get)
        self.assertTrue(path.is_file())
        from PIL import Image
        with Image.open(path) as im:
            self.assertEqual((im.format, im.size), ("JPEG", (640, 360)))
        self.assertIs(T.state(self.cfg, EP), True)
        n = len(calls)
        T.ensure(self.cfg, EP, get=get)  # found once, never asked again
        self.assertEqual(len(calls), n)

        # a logo is not a picture → remembered as "none"
        N.add(article(date="2026-11-27", key="old", headline="昨日の話。"),
              self.cfg, log=lambda m: None)
        tiny = lambda url, limit: ((self._png(64, 64), "image/png") if "img.example" in url
                                   else (self.PAGE.encode(), "text/html"))
        self.assertIsNone(T.ensure(self.cfg, "news_20261127_old", get=tiny))
        self.assertIs(T.state(self.cfg, "news_20261127_old"), False)
        # so is a site's logo card: flat colour, or named as the default
        self.assertIsNone(T.to_jpeg(self._png(1200, 630, flat=True)))
        self.assertIsNotNone(T.to_jpeg(self._png(1200, 630)))
        self.assertTrue(T._GENERIC_RE.search("https://s.yimg.jp/images/news/ogp_default.png"))

    def test_unreachable_source_is_tried_again(self):
        from tools import thumbs as T
        N.add(article(), self.cfg, log=lambda m: None)

        def down(url, limit):
            raise T.Unreachable("offline")

        self.assertIsNone(T.ensure(self.cfg, EP, get=down))
        self.assertIsNone(T.state(self.cfg, EP))  # no "none" marker

    def test_frontpage_image_flag_and_thumb_route(self):
        from tools import thumbs as T
        N.add(article(), self.cfg, log=lambda m: None)
        with unittest.mock.patch.object(T, "warm", return_value=None):
            fp = self.client.get("/frontpage", headers=self.auth).json()
            self.assertIsNone(fp["items"][0]["image"])
            self.assertEqual(self.client.get(f"/thumb/{EP}", headers=self.auth).status_code, 404)
            T.thumb_path(self.cfg, EP).write_bytes(b"\xff\xd8jpeg")
            fp = self.client.get("/frontpage", headers=self.auth).json()
            self.assertIs(fp["items"][0]["image"], True)
        r = self.client.get(f"/thumb/{EP}", headers=self.auth)
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"))
        self.assertEqual(self.client.get(f"/thumb/{EP}").status_code, 401)
        self.assertEqual(self.client.get("/thumb/yt_abcDEF12345", headers=self.auth).status_code, 404)

    def test_grab_looks_again_and_honours_the_named_picture(self):
        from tools import thumbs as T
        N.add(article(), self.cfg, log=lambda m: None)
        none = lambda url, limit: (b"<html></html>", "text/html")
        self.assertFalse(T.grab(self.cfg, EP, get=none))
        self.assertIs(T.state(self.cfg, EP), False)
        # a re-add that names a picture: looked for again, that one first
        N.add(article(image="https://cdn.example/pick.png"), self.cfg, log=lambda m: None)
        asked = []

        def get(url, limit):
            asked.append(url)
            return self._png(800, 450), "image/png"

        self.assertTrue(T.grab(self.cfg, EP, get=get))
        self.assertEqual(asked, ["https://cdn.example/pick.png"])
        # naming another one replaces it; the same one is left alone
        N.add(article(image="https://cdn.example/other.png"), self.cfg, log=lambda m: None)
        self.assertTrue(T.grab(self.cfg, EP, get=get))
        self.assertTrue(T.grab(self.cfg, EP, get=get))
        self.assertEqual(asked[1:], ["https://cdn.example/other.png"])
        with self.assertRaises(N.ArticleError):
            N.validate(article(image="pick.png"))
