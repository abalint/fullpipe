"""Manga tests: identity + folder parsing, mokuro blocks → reading-order
sentence track + reader structure, the worker's manga Stage-1 path (pages
off a temp-dir stand-in for the mounted library; the PC's OCR, push and
pull mocked; coverage real), and the manga-aware server routes."""

import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc
from server import jobqueue as q
from server.worker import process_job, scan_stage2
from tools import manga as MG
from tools._staging import episode_dir, read_json, write_json
from tests.test_server import ServerTestBase

SLUG = "dandadan"
VOL_EP = "manga_dandadan_v01"

# two pages of mokuro output: bubbles deliberately listed out of reading order
OCR_P1 = {
    "version": "0.2.5", "img_width": 764, "img_height": 1200,
    "blocks": [
        # tier 2 (lower half), left bubble
        {"box": [80, 700, 200, 900], "vertical": True, "font_size": 20,
         "lines": ["猫のほうが", "速い！"]},
        # tier 1, left bubble
        {"box": [100, 50, 220, 300], "vertical": True, "font_size": 22,
         "lines": ["公園へ ", "行く。"]},
        # tier 1, right bubble (read first) — two sentences in one bubble
        {"box": [500, 40, 640, 320], "vertical": True, "font_size": 22,
         "lines": ["犬が走る。", "速いね。"]},
        # tier 2, right bubble
        {"box": [520, 720, 660, 950], "vertical": True, "font_size": 20,
         "lines": ["行こう"]},
    ],
}
OCR_P2 = {"version": "0.2.5", "img_width": 764, "img_height": 1200,
          "blocks": [{"box": [300, 100, 400, 200], "vertical": False,
                      "font_size": 18, "lines": ["おわり"]}]}


class TestIdentity(unittest.TestCase):
    def test_source_roundtrip(self):
        self.assertEqual(MG.manga_source(SLUG, 3), "manga://dandadan/3")
        self.assertEqual(MG.parse_manga_source("manga://dandadan/3"), (SLUG, 3))
        self.assertEqual(MG.manga_episode_id("manga://dandadan/3"), "manga_dandadan_v03")
        for bad in ("series://x/1", "https://youtu.be/abcDEF12345", "manga://", ""):
            self.assertIsNone(MG.manga_episode_id(bad), bad)

    def test_derive_job_id_and_kind(self):
        self.assertEqual(q.derive_job_id("manga://dandadan/1"), VOL_EP)
        self.assertEqual(q.job_kind(VOL_EP), "manga")
        self.assertEqual(q.job_kind("page_5ch_a_1"), "page")
        self.assertEqual(q.job_kind("yt_x"), "episode")
        self.assertTrue(q.is_text_kind(VOL_EP))
        self.assertFalse(q.is_text_kind("ser_x_e01"))
        with tempfile.TemporaryDirectory() as tmp:
            conn = q.open_queue(Path(tmp) / "queue.db")
            job, _ = q.enqueue(conn, "manga://dandadan/1", title="Dandadan Vol. 1",
                               series=SLUG, series_title="Dandadan", ep_no=1)
            self.assertEqual((job["kind"], job["series"], job["ep_no"]), ("manga", SLUG, 1))

    def test_parse_volume(self):
        cases = {"VOL 1 (JA)": 1, "Vol.01": 1, "v03": 3, "第12巻": 12, "7巻": 7,
                 "Chapter 004": 4, "Dandadan v12 (2023) (Digital)": 12,
                 "extras": None, "Volume 2": 2}
        for name, want in cases.items():
            self.assertEqual(MG.parse_volume(name), want, name)

    def test_group_volumes(self):
        root = "H:\\manga\\Dandadan"
        paths = []
        for v in (2, 1):
            paths += [f"{root}\\VOL {v} (JA)\\{n:03d}.jpg" for n in range(1, 6)]
        paths += [f"{root}\\extras\\{n}.png" for n in range(1, 4)]  # no number
        paths += [f"{root}\\cover.jpg", f"{root}\\VOL 3 (JA)\\only.jpg"]  # too few
        paths += [f"{root}\\VOL 1 (JA)\\._{n:03d}.jpg" for n in range(1, 6)]  # AppleDouble twins
        vols, unparsed = MG.group_volumes(paths, "H:/manga/Dandadan")
        self.assertEqual([(v["vol_no"], v["label"], v["pages"]) for v in vols],
                         [(1, "VOL 1 (JA)", 5), (2, "VOL 2 (JA)", 5)])
        self.assertEqual(unparsed, [f"{root}/extras".replace("\\", "/")])  # normalized

    def test_series_folder_holding_pages_is_one_volume(self):
        paths = [f"H:\\manga\\OneShot\\{n:03d}.jpg" for n in range(1, 9)]
        vols, _ = MG.group_volumes(paths, "H:/manga/OneShot")
        self.assertEqual([(v["vol_no"], v["label"]) for v in vols], [(1, "OneShot")])


class TestBlocks(unittest.TestCase):
    def test_reading_order_right_to_left_top_to_bottom(self):
        ordered = MG.sort_blocks(OCR_P1["blocks"])
        self.assertEqual([b["lines"][0] for b in ordered],
                         ["犬が走る。", "公園へ ", "行こう", "猫のほうが"])

    def test_page_from_ocr(self):
        sentences = []
        page = MG.page_from_ocr(0, "001.jpg", OCR_P1, sentences)
        texts = [s["text"] for s in sentences]
        self.assertEqual(texts, ["犬が走る。", "速いね。", "公園へ行く。", "行こう", "猫のほうが速い！"])
        # bubbles carry per-line char counts (whitespace dropped) + their sentence runs
        b0, b1 = page["blocks"][0], page["blocks"][1]
        self.assertEqual((b0["lines"], b0["sents"]), ([5, 4], [0, 1]))
        self.assertEqual((b1["lines"], b1["sents"]), ([3, 3], [2]))
        # the lines concatenate back to the sentence text exactly
        self.assertEqual(sum(b0["lines"]), len("".join(texts[i] for i in b0["sents"])))
        # pseudo-times: page index × PAGE_SECS, bubbles a tenth apart
        self.assertEqual([s["start"] for s in sentences][:4], [0.0, 0.0, 0.1, 0.2])
        page2 = MG.page_from_ocr(3, "004.jpg", OCR_P2, sentences)
        self.assertEqual(sentences[-1]["start"], 3 * MG.PAGE_SECS)
        self.assertFalse(page2["blocks"][0]["vertical"])

    def test_line_boxes_ride_along_when_polygons_pair_with_the_lines(self):
        ocr = {"img_width": 764, "img_height": 1200, "blocks": [
            {"box": [100, 50, 220, 300], "vertical": True, "font_size": 22,
             "lines": ["公園へ ", "", "行く。"],
             "lines_coords": [[[190, 52], [220, 50], [219, 180], [190, 181]],
                              [[160, 50], [186, 50], [186, 60], [160, 60]],
                              [[100, 50], [130, 50], [130, 300], [100, 300]]]},
            # polygon count off (a furigana column mokuro counted): box only
            {"box": [500, 40, 640, 320], "vertical": True, "font_size": 22,
             "lines": ["犬が走る。"], "lines_coords": [[[500, 40], [640, 40], [640, 320], [500, 320]]] * 2},
        ]}
        sentences = []
        page = MG.page_from_ocr(0, "p.jpg", ocr, sentences)
        b1, b0 = page["blocks"]  # reading order: the right-hand bubble first
        # the empty line is dropped with its polygon; boxes are axis-aligned
        self.assertEqual(b0["lines"], [3, 3])
        self.assertEqual(b0["line_boxes"], [[190.0, 50.0, 220.0, 181.0], [100.0, 50.0, 130.0, 300.0]])
        self.assertNotIn("line_boxes", b1)
        # the AI read pairs by the raw line order too
        read = {"0": {"lines": ["公園へ", "行く。"], "gloss": None}}
        ocr["blocks"][0]["lines_coords"] = ocr["blocks"][0]["lines_coords"][::2]
        page = MG.page_from_ocr(0, "p.jpg", ocr, [], read=read, glosses={})
        self.assertEqual(len(page["blocks"][1]["line_boxes"]), 2)  # the 公園 bubble, read second

    def test_blocks_without_japanese_are_not_dialogue(self):
        ocr = {"img_width": 100, "img_height": 100, "blocks": [
            {"box": [0, 0, 10, 10], "vertical": False, "font_size": 8, "lines": ["ｍａｎｇｏ「ｅｏｄｅｒ．ｔｏ"]},
            {"box": [0, 20, 10, 30], "vertical": False, "font_size": 8, "lines": ["12"]},
            {"box": [0, 40, 10, 50], "vertical": True, "font_size": 8, "lines": ["ん？"]}]}
        sentences = []
        page = MG.page_from_ocr(0, "p.jpg", ocr, sentences)
        self.assertEqual([s["text"] for s in sentences], ["ん？"])
        self.assertEqual(len(page["blocks"]), 1)

    def test_read_replaces_draft_and_glosses_every_sentence_of_the_bubble(self):
        sentences, glosses = [], {}
        read = {"2": {"lines": ["犬が走る。", "速いね。"], "gloss": "The dog runs. Fast, huh."},
                "0": {"lines": [], "gloss": None},  # dropped: a watermark
                "1": {"lines": ["公園へ", "行く。"], "gloss": ""}}
        page = MG.page_from_ocr(0, "001.jpg", OCR_P1, sentences, read=read, glosses=glosses)
        texts = [x["text"] for x in sentences]
        self.assertEqual(texts, ["犬が走る。", "速いね。", "公園へ行く。", "行こう"])
        self.assertEqual(glosses, {0: "The dog runs. Fast, huh.", 1: "The dog runs. Fast, huh."})
        self.assertEqual([b["k"] for b in page["blocks"]], [2, 1, 3])

    def test_split_keeps_every_character(self):
        self.assertEqual(MG.split_sentences("え…ちょっ！？いや"), ["え…", "ちょっ！", "？", "いや"])
        self.assertEqual("".join(MG.split_sentences("犬が走る。公園")), "犬が走る。公園")


def make_library(tmp):
    """<tmp>/library/manga/Dandadan/VOL 1 (JA)/001..003.jpg — the mounted
    share's stand-in. Returns (cfg fragment, series dir)."""
    root = Path(tmp) / "library" / "manga"
    vol = root / "Dandadan" / "VOL 1 (JA)"
    vol.mkdir(parents=True, exist_ok=True)
    for n in range(1, 4):
        (vol / f"{n:03d}.jpg").write_bytes(b"\xff\xd8jpeg")
    (vol / "._001.jpg").write_bytes(b"junk")  # AppleDouble twin: never a page
    return {"mounts": {}, "manga_root": str(root)}, str(root / "Dandadan")


class FakeRemote:
    """Stands in for the desktop (ssh): OCR, push and pull land fixture
    files locally."""

    def __init__(self, tmp):
        self.calls = []
        self.tmp = Path(tmp)
        self.timeout = 5
        self.host = "fake"

    def exists(self, remote_path):
        return False

    def rmtree(self, remote_dir):
        self.calls.append(("rmtree", remote_dir))


def fake_remote_ocr(remote, mcfg, src_dir, out_dir, log=print, timeout=None):
    remote.calls.append(("ocr", src_dir, out_dir))
    d = remote.tmp / "remote_ocr"
    d.mkdir(exist_ok=True)
    write_json(d / "001.json", OCR_P1)
    write_json(d / "002.json", OCR_P2)
    write_json(d / "003.json", {"blocks": [], "img_width": 764, "img_height": 1200})
    write_json(d / "_done.json", {"pages": ["001.jpg", "002.jpg", "003.jpg"],
                                  "page_count": 3, "elapsed": 1.5})


def fake_pull_tree(remote, remote_dir, local_dir, log=print):
    remote.calls.append(("pull", remote_dir, str(local_dir)))
    local_dir = Path(local_dir)
    local_dir.mkdir(parents=True, exist_ok=True)
    for p in (remote.tmp / "remote_ocr").glob("*.json"):  # the OCR cache
        (local_dir / p.name).write_bytes(p.read_bytes())


def fake_push_tree(remote, local_dir, remote_dir, log=print):
    remote.calls.append(("push", sorted(p.name for p in Path(local_dir).iterdir()), remote_dir))


def patched(remote):
    return (unittest.mock.patch.object(MG, "Remote", lambda mcfg: remote),
            unittest.mock.patch.object(MG, "remote_ocr", fake_remote_ocr),
            unittest.mock.patch.object(MG, "pull_tree", fake_pull_tree),
            unittest.mock.patch.object(MG, "push_tree", fake_push_tree))


class TestMangaStage1(ServerTestBase):
    def ingest_and_run(self):
        conn = q.open_queue(Path(self.cfg["work_dir"]) / "queue.db")
        self.cfg["library"], series_dir = make_library(self.tmp.name)
        remote = FakeRemote(self.tmp.name)
        # the series name alone resolves under the manga root
        summary = MG.ingest(self.cfg, "Dandadan", log=lambda m: None)
        self.assertEqual(summary["enqueued"], [VOL_EP])
        self.assertEqual(MG.load_manifest(self.cfg, SLUG)["remote_dir"], series_dir)
        job = q.get_job(conn, VOL_EP)
        self.assertEqual((job["state"], job["series"], job["ep_no"], job["title"]),
                         ("queued", SLUG, 1, "Dandadan Vol. 1"))
        p1, p2, p3, p4 = patched(remote)
        with p1, p2, p3, p4:
            process_job(self.cfg, conn, job, log=lambda m: None)
        return conn, remote, q.get_job(conn, VOL_EP)

    def test_worker_manga_path_lands_prepared(self):
        conn, remote, job = self.ingest_and_run()
        self.assertEqual(job["state"], "prepared", job.get("error"))
        self.assertEqual(job["kind"], "manga")
        # pages come off the mount; the PC only sees them parked for the boxing
        self.assertEqual([c[0] for c in remote.calls], ["push", "ocr", "pull", "rmtree"])
        self.assertEqual(remote.calls[0][1], ["001.jpg", "002.jpg", "003.jpg"])  # no ._ twin
        self.assertEqual(remote.calls[0][2], "I:/transcribe/fullpipe_manga_src/dandadan/v01")

        ep_dir = episode_dir(self.cfg, VOL_EP)
        transcript = read_json(ep_dir / "transcript.json")
        coverage = read_json(ep_dir / "coverage.json")
        doc = read_json(ep_dir / "manga.json")
        self.assertEqual(transcript["episode"]["kind"], "manga")
        self.assertEqual(transcript["episode"]["uploader"], "Dandadan")
        texts = [s["text"] for s in transcript["sentences"]]
        self.assertEqual(texts[0], "犬が走る。")
        self.assertEqual(len(coverage["sentences"]), len(texts))
        self.assertEqual(doc["page_count"], 3)
        # the coverage pass stamps per-page word / char counts on the ledger
        # row — the reading-speed numerator (ledgerctl.query_reading)
        lconn = lc.open_db(self.cfg["ledger_db"])
        pw = json.loads(lconn.execute(
            "SELECT page_words FROM episodes WHERE id = ?", (VOL_EP,)).fetchone()[0])
        self.assertEqual(pw["secs"], 30.0)
        self.assertEqual(len(pw["words"]), len(pw["chars"]))
        self.assertGreater(pw["words"][0], 0)  # 犬が走る。 is on page 0
        lconn.close()
        self.assertEqual([p["file"] for p in doc["pages"]], ["001.jpg", "002.jpg", "003.jpg"])
        self.assertEqual(doc["pages"][2]["blocks"], [])  # an empty page stays a page
        self.assertEqual(doc["pages"][0]["blocks"][0]["sents"], [0, 1])
        self.assertTrue((ep_dir / "pages" / "002.jpg").exists())

        lconn = lc.open_db(self.cfg["ledger_db"])
        row = lconn.execute("SELECT kind, watched FROM episodes WHERE id=?",
                            (VOL_EP,)).fetchone()
        self.assertEqual((row["kind"], row["watched"]), ("manga", 0))
        # manifest remembers the pull
        man = MG.load_manifest(self.cfg, SLUG)
        self.assertEqual(man["volumes"][0]["page_count"], 3)

    def test_rerun_skips_ocr_when_cached(self):
        conn, remote, _ = self.ingest_and_run()
        remote.calls.clear()
        q.set_state(conn, VOL_EP, "queued")
        p1, p2, p3, p4 = patched(remote)
        with p1, p2, p3, p4:
            process_job(self.cfg, conn, q.get_job(conn, VOL_EP), log=lambda m: None)
        self.assertEqual(remote.calls, [])  # OCR json + pages already local
        self.assertEqual(q.get_job(conn, VOL_EP)["state"], "prepared")

    def test_routes_taps_read_and_stage2(self):
        conn, _, _ = self.ingest_and_run()
        r = self.client.get(f"/manga/{VOL_EP}", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["page_count"], 3)
        self.assertEqual(self.client.get("/manga/yt_nope", headers=self.auth).status_code, 404)
        # page scans: header auth or ?t=, no path tricks
        r = self.client.get(f"/manga/{VOL_EP}/page/001.jpg?t=sekrit")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"\xff\xd8jpeg")
        self.assertEqual(self.client.get(f"/manga/{VOL_EP}/page/001.jpg").status_code, 401)
        self.assertEqual(self.client.get(f"/manga/{VOL_EP}/page/..%2Fmanga.json",
                                         headers=self.auth).status_code, 404)
        # transcript serves the pseudo-timed sentences with tokens
        t = self.client.get(f"/transcript/{VOL_EP}", headers=self.auth).json()
        self.assertEqual(t["sentences"][-1]["start"], MG.PAGE_SECS)
        self.assertTrue(t["sentences"][0]["tokens"])
        jobs = self.client.get("/jobs", headers=self.auth).json()
        self.assertEqual(jobs[0]["kind"], "manga")

        # taps: evidence only, no card selection, no state change
        r = self.client.post("/taps", headers=self.auth, json={
            "episode_id": VOL_EP, "batch_id": "b1", "taps": [["公園", "k", "", "none", "manga"]]})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["cards_selected"])
        self.assertEqual(self.client.get(f"/jobs/{VOL_EP}", headers=self.auth)
                         .json()["state"], "prepared")

        # a sitting over page 1 only: exposure credit follows the pages viewed
        r = self.client.post("/viewtime", headers=self.auth, json={
            "id": "s1", "episode_id": VOL_EP, "kind": "read", "day": "2026-09-14",
            "start": "2026-09-14T10:00:00", "secs": 40, "reached": 30.0,
            "duration": 3 * MG.PAGE_SECS, "played": [[0.0, 30.0]]})
        self.assertEqual(r.status_code, 200)
        lconn = lc.open_db(self.cfg["ledger_db"])
        cov = lc.load_coverage(lconn)[VOL_EP]
        self.assertEqual(cov["ranges"], [(0.0, 30.0)])  # a read sitting credits like a watch
        self.assertEqual(self.client.get("/viewtime", headers=self.auth).json()
                         ["sessions"][0]["kind"], "read")
        credit = lc._exposure_credit({"episode_id": VOL_EP, "watched": 0},
                                     {"occ": 1, "at": [0.0], "t": 0.0}, {VOL_EP: cov})
        self.assertEqual(credit, (1.0, True))
        credit = lc._exposure_credit({"episode_id": VOL_EP, "watched": 0},
                                     {"occ": 1, "at": [30.0], "t": 30.0}, {VOL_EP: cov})
        self.assertEqual(credit, (1.0, True))  # page 2's start sits on the range edge
        credit = lc._exposure_credit({"episode_id": VOL_EP, "watched": 0},
                                     {"occ": 1, "at": [60.0], "t": 60.0}, {VOL_EP: cov})
        self.assertEqual(credit, (0.0, False))

        # the manga pass writes curate.json alone → staged (no prep.html needed);
        # its whole-line glosses ride on the transcript sentences
        write_json(episode_dir(self.cfg, VOL_EP) / "curate.json", {
            "defs": [], "lines": [{"idx": 0, "gloss": "The dog runs."}, {"idx": "x", "gloss": "no"}]})
        scan_stage2(self.cfg, conn, log=lambda m: None)
        self.assertEqual(q.get_job(conn, VOL_EP)["state"], "staged")
        t = self.client.get(f"/transcript/{VOL_EP}", headers=self.auth).json()
        self.assertTrue(t["curated"])
        self.assertEqual(t["sentences"][0]["gloss"], "The dog runs.")
        self.assertNotIn("gloss", t["sentences"][1])

        # finished: exposures activate, never cards
        r = self.client.post(f"/watched/{VOL_EP}", headers=self.auth, json={"cards": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["cards"]["note"], "manga — no cards")
        self.join_closeout(VOL_EP)
        self.assertEqual(self.client.get(f"/jobs/{VOL_EP}", headers=self.auth)
                         .json()["state"], "watched")

        # series-style row: DELETE is refused without force (phone-local delete)
        self.assertEqual(self.client.delete(f"/jobs/{VOL_EP}", headers=self.auth).status_code, 409)

    def test_ai_read_prep_apply_and_transcript_glosses(self):
        conn, _, _ = self.ingest_and_run()
        # real jpgs so the annotated renders can be made
        from PIL import Image
        ep_dir = episode_dir(self.cfg, VOL_EP)
        for f in ("001.jpg", "002.jpg", "003.jpg"):
            Image.new("RGB", (764, 1200), "white").save(ep_dir / "pages" / f)
        man = MG.read_prep(self.cfg, VOL_EP, log=lambda m: None)
        todo = [p["stem"] for p in man["pages"] if p["blocks"] and not p["done"]]
        self.assertEqual(todo, ["001", "002"])  # page 3 has no boxes
        self.assertTrue((ep_dir / "ocr" / "read" / "pages" / "001.png").exists())
        # the default read: every box cut out and tiled on one sheet, in reading order
        sheet = ep_dir / "ocr" / "read" / "sheets" / "001.png"
        self.assertTrue(sheet.exists())
        self.assertEqual(man["pages"][0]["sheet"], str(sheet))
        self.assertEqual(sorted(man["pages"][0]["order"]), [0, 1, 2, 3])
        self.assertEqual(man["pages"][0]["order"],
                         [b["k"] for b in MG.sort_blocks([{"k": b["k"], "box": b["box"]}
                                                          for b in man["pages"][0]["blocks"]])])
        self.assertIsNone(man["pages"][2]["sheet"])  # no boxes, no sheet
        w, h = Image.open(sheet).size
        self.assertEqual(w, MG.SHEET_WIDTH)
        self.assertGreater(h, 100)
        self.assertEqual(man["pages"][0]["blocks"][2]["draft"], ["犬が走る。", "速いね。"])
        with self.assertRaises(RuntimeError):  # nothing read yet
            MG.read_apply(self.cfg, VOL_EP, log=lambda m: None)
        write_json(ep_dir / "ocr" / "read" / "001.json", {"blocks": {
            "2": {"lines": ["犬が走る。", "速いね。"], "gloss": "The dog runs. Fast, huh."},
            "1": {"lines": ["公園へ", "行く。"], "gloss": None},
            "3": {"lines": ["行こう"], "gloss": "Let's go."},
            "0": {"lines": ["猫のほうが", "速い！"], "gloss": None}}})
        write_json(ep_dir / "ocr" / "read" / "002.json", {"blocks": {
            "0": {"lines": ["終わり"], "gloss": "The end."}}})  # corrected おわり
        st = MG.read_apply(self.cfg, VOL_EP, log=lambda m: None)
        self.assertEqual((st["read"], st["pages_with_text"]), (2, 2))
        doc = read_json(ep_dir / "manga.json")
        self.assertEqual(doc["read_by"], "opus")
        t = self.client.get(f"/transcript/{VOL_EP}", headers=self.auth).json()
        texts = ["".join(x["s"] for x in s_["tokens"]) for s_ in t["sentences"]]
        self.assertIn("終わり", texts)
        self.assertEqual(t["sentences"][0]["gloss"], "The dog runs. Fast, huh.")
        self.assertEqual(t["sentences"][1]["gloss"], "The dog runs. Fast, huh.")
        self.assertNotIn("gloss", t["sentences"][2])
        self.assertFalse(t["curated"])  # the pass (defs, synopsis) hasn't run
        self.assertTrue(MG.read_status(self.cfg, VOL_EP)["applied"])
        # a later re-read renumbers the sentences; curated glosses follow their text
        t_before = t["sentences"]
        owari = next(s_["idx"] for s_ in t_before if "".join(x["s"] for x in s_["tokens"]) == "終わり")
        write_json(ep_dir / "curate.json", {"lines": [{"idx": owari, "gloss": "The end (curated)."},
                                                      {"idx": 999, "gloss": "gone"}], "defs": []})
        write_json(ep_dir / "ocr" / "read" / "001.json", {"blocks": {
            "2": {"lines": ["犬が走る。", "速いね。", "本当に。"], "gloss": None},  # one more sentence on page 1
            "1": {"lines": ["公園へ", "行く。"], "gloss": None},
            "3": {"lines": ["行こう"], "gloss": None},
            "0": {"lines": ["猫のほうが", "速い！"], "gloss": None}}})
        MG.read_apply(self.cfg, VOL_EP, log=lambda m: None)
        t2 = self.client.get(f"/transcript/{VOL_EP}", headers=self.auth).json()
        owari2 = next(s_["idx"] for s_ in t2["sentences"] if "".join(x["s"] for x in s_["tokens"]) == "終わり")
        self.assertEqual(owari2, owari + 1)
        self.assertEqual(read_json(ep_dir / "curate.json")["lines"], [{"idx": owari2, "gloss": "The end (curated)."}])

    def test_remap_sentence_idxs(self):
        old = [{"idx": 0, "start": 0.0, "text": "あ"}, {"idx": 1, "start": 0.1, "text": "い"},
               {"idx": 2, "start": 0.2, "text": "い"}, {"idx": 3, "start": 30.0, "text": "う"}]
        new = [{"idx": 0, "start": 0.0, "text": "あ"}, {"idx": 1, "start": 0.1, "text": "え"},
               {"idx": 2, "start": 0.2, "text": "い"}, {"idx": 3, "start": 0.3, "text": "い"},
               {"idx": 4, "start": 30.0, "text": "う"}]
        self.assertEqual(MG.remap_sentence_idxs(old, new, {0, 1, 2, 3}), {0: 0, 1: 2, 2: 3, 3: 4})
        self.assertEqual(MG.remap_sentence_idxs(old, [], {0}), {})

    def test_library_and_ingest_routes(self):
        self.cfg["library"], series_dir = make_library(self.tmp.name)
        lib = MG.library(self.cfg)  # the real walk over the stand-in
        self.assertEqual(lib, [{"name": "Dandadan", "slug": SLUG, "remote_dir": series_dir,
                                "volumes": [{"vol_no": 1, "label": "VOL 1 (JA)", "pages": 3,
                                             "remote_dir": f"{series_dir}/VOL 1 (JA)"}]}])
        url = "/manga/library"
        first = self.client.get(url, headers=self.auth).json()
        self.assertEqual((first["series"], first["scanning"]), ([], True))  # walking behind it
        self.client.app.state.manga_held.thread.join()
        s = self.client.get(url, headers=self.auth).json()["series"][0]
        self.assertEqual((s["ingested"], s["volumes"][0]["state"]), (False, None))
        # queueing goes by the kept walk: no second listing of the folder
        with unittest.mock.patch.object(MG, "scan", side_effect=AssertionError("listed again")):
            r = self.client.post("/manga/ingest", headers=self.auth,
                                 json={"remote_dir": series_dir, "volumes": [1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["enqueued"], [VOL_EP])
        s = self.client.get(url, headers=self.auth).json()["series"][0]
        self.assertEqual((s["ingested"], s["volumes"][0]["state"]), (True, "queued"))
        self.assertEqual(self.client.post("/manga/ingest", headers=self.auth,
                                          json={}).status_code, 422)

    def test_ingested_slug(self):
        """Matched by folder; volumes put together elsewhere match by name,
        and the folder's own numbers are then not offered as volumes."""
        cfg = {**self.cfg, "library": {"manga_root": "/lib/manga"}}
        man = [{"slug": "nagatoro", "remote_dir": "/lib/manga/Miss Nagatoro"},
               {"slug": "rosen", "remote_dir": "/work/manga_src/ROSEN"},
               {"slug": "gto", "remote_dir": "/lib/manga/GTO"}]
        for name, want in {"Miss Nagatoro": ("nagatoro", False), "ROSEN - RAW": ("rosen", True),
                           "GTO": ("gto", False), "GTO 14 Days": (None, False)}.items():
            e = {"slug": MG.slugify(name), "remote_dir": f"/lib/manga/{name}"}
            self.assertEqual(MG.ingested_slug(cfg, e, man), want, name)

    def test_cover_and_rating(self):
        from PIL import Image
        from tools import posters
        vol = Path(self.tmp.name) / "library" / "manga" / "Dandadan" / "VOL 1 (JA)"
        self.cfg["library"], _ = make_library(self.tmp.name)
        self.assertEqual(self.client.get(f"/manga/cover/{SLUG}").status_code, 401)
        entries = MG.library(self.cfg)
        self.assertIsNone(posters.manga_cover(self.cfg, SLUG, lambda: entries))  # not pictures
        Image.new("RGB", (1000, 1500), "red").save(vol / "001.jpg")
        out = posters.manga_cover(self.cfg, SLUG, lambda: entries)
        with Image.open(out) as im:
            self.assertEqual(im.size, (480, 720))

        conn = lc.open_db(self.cfg["ledger_db"])
        self.addCleanup(conn.close)
        with self.assertRaises(KeyError):
            lc.record_series_rating(conn, f"manga:{SLUG}", 1)
        lc.update_episode_meta(conn, VOL_EP, columns={"title": "v1"})
        lc.record_series_rating(conn, f"manga:{SLUG}", -1)
        # the verdict rides on the volumes, apart from a show of that slug
        from server import jobqueue as q
        from server.app import queue_db_path
        qc = q.open_queue(queue_db_path(self.cfg))
        self.addCleanup(qc.close)
        q.enqueue(qc, MG.manga_source(SLUG, 1), title="v1", series=SLUG, ep_no=1)
        self.assertEqual(self.client.get("/jobs", headers=self.auth).json()[0]["series_rating"], -1)
        self.assertEqual(lc.query_series_ratings(conn, SLUG), None)


if __name__ == "__main__":
    unittest.main()
