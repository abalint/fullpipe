"""Readings and word units: digit numerals with their counters (shared by
every text kind through engine.lemma.tokenize), and the proof layer
(tools.units) — marks, answers, patches over the draft, coverage output."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import lemma as L
from engine import numbers as N
from tools import units as U


def read(text):
    return [(t.surface, L.kata_to_hira(t.reading)) for t in L.tokenize(text)]


class NoDictionary:
    def readings(self, key):
        return None

    def entries(self, key):
        return None


class FakeDictionary:
    def __init__(self, table):
        self.table = table

    def entries(self, key):
        return self.table.get(key, [])

    def readings(self, key):
        return [rs[0] for rs in self.entries(key)]


class TestNumbers(unittest.TestCase):
    def test_a_number_is_read_as_a_number(self):
        for text, want in [("29", "にじゅうきゅう"), ("800", "はっぴゃく"), ("2026", "にせんにじゅうろく"),
                           ("1100万", "せんひゃくまん"), ("1000万", "いっせんまん"),
                           ("50兆", "ごじゅっちょう"), ("1億2000万", "いちおくにせんまん"),
                           ("3.5", "さんてんご"), ("1,000", "せん"), ("１０", "じゅう")]:
            self.assertEqual("".join(N.number_chunks(text)[0]), want, text)

    def test_codes_are_left_alone(self):
        self.assertIsNone(N.number_chunks("007"))
        self.assertIsNone(N.number_chunks("7th"))

    def test_counters_bend_with_the_number(self):
        for num, ctr, want in [
                ("29", "日", ("にじゅうく", "にち")), ("20", "日", ("はつ", "か")),
                ("2", "日", ("ふつ", "か")), ("14", "日", ("じゅうよっ", "か")),
                ("2", "日間", ("ふつ", "かかん")), ("2", "つ", ("ふた", "つ")),
                ("1", "人", ("ひと", "り")), ("4", "人", ("よ", "にん")),
                ("3", "本", ("さん", "ぼん")), ("1", "匹", ("いっ", "ぴき")),
                ("6", "回", ("ろっ", "かい")), ("10", "分", ("じゅっ", "ぷん")),
                ("3", "分", ("さん", "ぷん")), ("45", "分", ("よんじゅうご", "ふん")),
                ("4", "時", ("よ", "じ")), ("24", "時間", ("にじゅうよ", "じかん")),
                ("9", "月", ("く", "がつ")), ("4", "年間", ("よ", "ねんかん")),
                ("20", "歳", ("はた", "ち")), ("3", "階", ("さん", "がい")),
                ("75万", "円", ("ななじゅうごまん", "えん")), ("22", "位", ("にじゅうに", "い"))]:
            self.assertEqual(N.read_pair(num, ctr), want, f"{num}{ctr}")

    def test_an_unknown_counter_keeps_its_own_reading(self):
        self.assertEqual(N.read_pair("14", "連覇達成"), ("じゅうよん", None))

    def test_the_tokenizer_applies_them(self):
        self.assertEqual(read("今日29日の朝10時")[1:3], [("29", "にじゅうく"), ("日", "にち")])
        self.assertEqual(read("2つ"), [("2", "ふた"), ("つ", "つ")])
        # 3分の1 is ぶん — not a minute
        self.assertEqual(read("3分の1")[1], ("分", "ぶん"))


class TestReadingFits(unittest.TestCase):
    def test_uninflected_and_inflected(self):
        self.assertTrue(U.reading_fits("し", "市", "市", "し"))
        self.assertFalse(U.reading_fits("いち", "市", "市", "し"))
        self.assertTrue(U.reading_fits("あく", "開く", "開い", "アイ"))
        self.assertFalse(U.reading_fits("ひらく", "開く", "開い", "あい"))
        self.assertFalse(U.reading_fits("きたる", "来る", "来", "き"))


class TestPatches(unittest.TestCase):
    TEXT = "今日は市の建物が開いている。"

    def answers(self, **over):
        a = {"from": 0, "to": 0, "checks": {}, "fixes": []}
        a.update(over)
        return a

    def sents(self, text=None):
        return [{"idx": 0, "text": text or self.TEXT}]

    def test_a_reading_fix_keeps_the_token_and_its_lemma(self):
        toks = L.tokenize(self.TEXT)
        i = next(i for i, t in enumerate(toks) if t.surface == "開い")
        patches, problems = U.build_patches(
            self.sents(), self.answers(checks={f"0.{i}": "あい"}), NoDictionary(),
            known_marks=False)
        self.assertEqual(problems, [])
        out, stale = U.patch_tokens(toks, patches[self.TEXT])
        self.assertEqual(stale, 0)
        self.assertEqual([t.surface for t in out], [t.surface for t in toks])
        self.assertEqual((out[i].lemma, out[i].reading, out[i].pos), ("開く", "あい", "動詞"))

    def test_a_check_equal_to_the_draft_changes_nothing(self):
        toks = L.tokenize(self.TEXT)
        i = next(i for i, t in enumerate(toks) if t.surface == "市")
        patches, problems = U.build_patches(
            self.sents(), self.answers(checks={f"0.{i}": L.kata_to_hira(toks[i].reading)}),
            NoDictionary(), known_marks=False)
        self.assertEqual((patches[self.TEXT], problems), ([], []))

    def test_a_recut_replaces_whole_draft_units(self):
        text = "コロラド州立大が勝った。"
        fix = {"idx": 0, "text": "コロラド州立大", "units": [
            {"s": "コロラド", "r": "ころらど", "l": "コロラド", "kind": "name"},
            {"s": "州立", "r": "しゅうりつ", "l": "州立"},
            {"s": "大", "r": "だい", "l": "大"}]}
        patches, problems = U.build_patches(
            self.sents(text), self.answers(fixes=[fix]), NoDictionary(), known_marks=False)
        self.assertEqual(problems, [])
        out, _ = U.patch_tokens(L.tokenize(text), patches[text])
        self.assertEqual([t.surface for t in out][:3], ["コロラド", "州立", "大"])
        self.assertEqual(out[0].pos2, "固有名詞")        # a name is not vocabulary
        self.assertEqual("".join(t.surface for t in out), text)
        self.assertNotIn(0, L.vocab_indices(out))

    def test_problems_are_reported_not_applied(self):
        bad = [
            {"idx": 0, "text": "ない言葉", "units": [{"s": "ない言葉", "r": "ないことば"}]},
            {"idx": 0, "text": "建物", "units": [{"s": "建", "r": "たて"}, {"s": "者", "r": "もの"}]},
            {"idx": 0, "text": "建物", "units": [{"s": "建物", "r": "tatemono"}]},
            {"idx": 0, "text": "建", "units": [{"s": "建", "r": "たて"}]},
            {"idx": 9, "text": "建物", "units": [{"s": "建物", "r": "たてもの"}]},
        ]
        _, problems = U.build_patches(self.sents(), self.answers(fixes=bad), NoDictionary(),
                                      known_marks=False)
        joined = "\n".join(problems)
        for part in ("is not in the sentence", "spell the text exactly", "kana only",
                     "cuts through a draft unit", "no such sentence"):
            self.assertIn(part, joined)

    def test_every_marked_token_needs_an_answer(self):
        dic = FakeDictionary({"市": [["いち"], ["し"]], "今日": [["きょう", "こんにち"]]})
        toks = L.tokenize(self.TEXT)
        marked = U.flags(toks, dic)
        i = next(i for i, t in enumerate(toks) if t.surface == "市")
        self.assertIn(i, marked)
        _, problems = U.build_patches(self.sents(), self.answers(), dic)
        self.assertTrue(any("has no answer" in p for p in problems))
        checks = {f"0.{k}": L.kata_to_hira(toks[k].reading) for k in U.flags(toks, dic)}
        _, problems = U.build_patches(self.sents(), self.answers(checks=checks), dic)
        self.assertEqual(problems, [])

    def test_a_patch_that_no_longer_fits_is_skipped(self):
        toks = L.tokenize(self.TEXT)
        out, stale = U.patch_tokens(toks, [{"start": 1, "end": 3, "units": [
            {"s": self.TEXT[1:3], "r": "あ", "l": "x"}]}])
        self.assertEqual(stale, 1)
        self.assertEqual(out, toks)


if __name__ == "__main__":
    unittest.main()
