"""Fetch-once probing in tools.harvest: one yt-dlp round-trip per video,
cached, shared by the speech gate, the coverage estimate and the audition."""

import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import harvest as H

VTT = """WEBVTT
Kind: captions
Language: ja

00:00:00.000 --> 00:00:02.000
犬が<00:00:01.000><c>走る</c>

00:00:02.000 --> 00:00:04.000
犬が走る

00:00:04.000 --> 00:00:06.000
公園へ行く
"""


class ProbeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        H.cache_dir({"work_dir": self.tmp.name})
        self.calls = []

    def tearDown(self):
        H._cache_root = None
        self.tmp.cleanup()

    def fake_run(self, info, vtt=VTT):
        def run(cmd, **kw):
            if "--write-auto-subs" not in cmd:   # a helper's own probe, not a video fetch
                return unittest.mock.Mock(stdout="", returncode=1)
            self.calls.append(cmd)
            vid = cmd[-1].split("v=")[1]
            if info is None:
                return unittest.mock.Mock(stdout="ERROR: private video\n")
            if vtt:
                (Path(self.tmp.name) / "discover_cache" / f"{vid}.ja-orig.vtt").write_text(vtt, encoding="utf-8")
            return unittest.mock.Mock(stdout=json.dumps({"id": vid, **info}) + "\n")
        return unittest.mock.patch.object(H.subprocess, "run", side_effect=run)


class TestFetchOnce(ProbeBase):
    def test_every_check_shares_one_round_trip(self):
        info = {"title": "犬の話", "language": "ja", "duration": 600, "description": "散歩の動画です",
                "automatic_captions": {"ja-orig": [], "en": []}}
        with self.fake_run(info):
            self.assertEqual(H.probe_speech("aaaaaaaaaaa")["verdict"], "ja")
            self.assertEqual(H.caption_text("aaaaaaaaaaa"), ["犬が走る", "公園へ行く"])   # de-duplicated
            a = H.audition("aaaaaaaaaaa")
        self.assertEqual(len(self.calls), 1)                 # one fetch served all three
        self.assertIn("--no-simulate", self.calls[0])        # -j alone would write no captions
        self.assertEqual(a["verdict"], "ok")
        self.assertEqual(a["opening"], "犬が走る 公園へ行く")
        self.assertEqual(a["tts_markers"], [])

    def test_speech_verdicts(self):
        with self.fake_run({"language": None, "automatic_captions": {}}, vtt=None):
            self.assertEqual(H.probe_speech("silentaaaaa")["verdict"], "silent")
        with self.fake_run({"language": "en", "automatic_captions": {"en-orig": []}}, vtt=None):
            self.assertEqual(H.probe_speech("englishaaaa")["verdict"], "non_ja")
        with self.fake_run({"language": None, "automatic_captions": {"ja-orig": []}}):
            self.assertEqual(H.probe_speech("jaorigaaaaa")["verdict"], "ja")

    def test_a_failed_fetch_is_not_cached(self):
        with self.fake_run(None):
            self.assertEqual(H.probe_speech("goneaaaaaaa")["verdict"], "unknown")
            self.assertIsNone(H.caption_text("goneaaaaaaa"))
        self.assertEqual(len(self.calls), 2)                 # tried again, not remembered as dead

    def test_synthetic_voice_credit_words(self):
        with self.fake_run({"title": "3DS修理", "language": "ja", "automatic_captions": {"ja-orig": []},
                            "description": "音声: VOICEVOX:ずんだもん\nBGM: 魔王魂"}):
            self.assertEqual(H.audition("ttsaaaaaaaa")["tts_markers"], ["VOICEVOX", "ずんだもん"])
        self.assertEqual(H.tts_markers("AIの進化について話します"), [])     # "AI" alone is not a credit
        self.assertEqual(H.tts_markers(None, "ゆっくり解説"), ["ゆっくり"])

    def test_probe_many_fetches_each_video_once(self):
        with self.fake_run({"language": "ja", "automatic_captions": {"ja-orig": []}}):
            out = H.probe_many(["a" * 11, "b" * 11, "a" * 11], jobs=2)
            again = H.probe_many(["a" * 11, "b" * 11])
        self.assertEqual(out, {"a" * 11: True, "b" * 11: True})
        self.assertEqual(again, out)
        self.assertEqual(len(self.calls), 2)                 # the second pass was all cache


if __name__ == "__main__":
    unittest.main()
