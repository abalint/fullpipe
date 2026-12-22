import json
import tempfile
import unittest
from pathlib import Path

from tools import holdings, series


class TestHoldings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "lib"
        self.cfg = {"work_dir": str(self.root / "work"), "library": {"series_root": str(self.lib)}}
        for f in ("anime/Frieren/e1.mkv", "anime/Frieren/e2.mkv", "anime/Colorful (2010).mkv",
                  "anime/retro/Outlaw Star/s/1.mkv", "anime/retro/Outlaw Star/s/2.mkv",
                  "drama/Akagi (2015)/1.mkv", "drama/Akagi (2015)/2.mkv",
                  "drama/terrace house/a/1.mkv", "drama/terrace house/b/1.mkv", "drama/terrace house/b/2.mkv",
                  "drama/Tampopo/film.mkv", "drama/subs only/1.srt", "drama/._x.mkv"):
            p = self.lib / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()

    def items(self):
        return {i["title"]: (i["kind"], i["episodes"], i["year"])
                for i in holdings.not_ingested(self.cfg, holdings.walk(self.cfg))}

    def test_lists_what_is_not_ingested(self):
        everything = {
            "Frieren": ("anime", 2, None), "Colorful": ("movie", 1, 2010),
            "Outlaw Star": ("anime", 2, None), "Akagi": ("drama", 2, 2015),
            "terrace house": ("drama", 3, None), "Tampopo": ("movie", 1, None)}
        self.assertEqual(self.items(), everything)
        for slug, d in (("akagi", "drama/AKAGI (2015)"), ("th", "drama/terrace house/a")):
            series.save_manifest(self.cfg, {"slug": slug, "title": slug, "episodes": [],
                                            "remote_dir": str(self.lib / d)})
        del everything["Akagi"]
        everything["terrace house"] = ("drama", 2, None)
        self.assertEqual(self.items(), everything)

    def test_an_unmounted_library_keeps_the_last_list(self):
        Path(self.cfg["work_dir"]).mkdir()
        h = holdings.Holdings(self.cfg)
        self.assertEqual(h.get()["items"], [])
        h.thread.join()
        self.assertEqual(len(h.get()["items"]), 6)
        kept = json.loads(h.path.read_text())
        h.path.write_text(json.dumps({**kept, "at": 0}))
        self.lib.rename(self.root / "gone")
        h.get()
        h.thread.join()
        self.assertEqual(len(h.get()["items"]), 6)

    def test_titles(self):
        for name, want in {
            "Akagi (2015)": ("Akagi", 2015),
            "100-manen no Onna-tachi (2017) Million Yen Women": ("100-manen no Onna-tachi Million Yen Women", 2017),
            "Doctor X (2012-2014)": ("Doctor X", 2012),
            "Good Luck!! (2003) (No_Sub)": ("Good Luck!!", 2003),
            "A Samurai in Time 2023 1080p BluRay x264-OFT": ("A Samurai in Time", 2023),
            "Ultimate.Versus.2000.Director's.Cut.1080p": ("Ultimate Versus", 2000),
            "Crows Zero (1080p) (x264)": ("Crows Zero", None),
            "相棒": ("相棒", None),
        }.items():
            self.assertEqual(holdings.title_of(name), want, name)


if __name__ == "__main__":
    unittest.main()
