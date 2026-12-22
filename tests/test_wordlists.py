"""One list per word, on the word's own row (ledger/wordlists.py)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ledger import ledgerctl as lc
from ledger import wordlists as W


class WordListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.db"
        self.conn = lc.open_db(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def tap(self, *taps, ep="e1", conn=None):
        self.n = getattr(self, "n", 0) + 1
        return lc.apply_taps(conn or self.conn, {
            "episode_id": ep, "batch_id": f"b{self.n}", "taps": [list(t) for t in taps]}, watched=False)

    def words(self):
        return W.snapshot(self.conn)["words"]

    def meet(self, *lemmas, ep="e1"):
        lc.record_exposure(self.conn, {"id": ep}, {
            w: {"sentence_idx": 0, "known_ratio": 1.0, "other_unknown_count": 0} for w in lemmas})

    def test_the_rule(self):
        self.assertEqual(W.list_of("known", 1, 1, 1, True, True), "known")
        self.assertEqual(W.list_of("learning", 1, 1, 0, True, True), "confirm")
        self.assertEqual(W.list_of("learning", 0, 1, 0, True, True), "interest")
        self.assertEqual(W.list_of("unknown", 0, 0, 0, True, True), "should_know")
        self.assertEqual(W.list_of("unknown", 0, 0, 0, False, True), "known")
        self.assertEqual(W.list_of("learning", 0, 0, 1, False, True), "unknown")
        self.assertEqual(W.list_of("unknown", 0, 0, 0), "unknown")

    def test_a_tap_moves_the_word_at_once(self):
        self.tap(["設計", "h"])
        self.assertEqual(self.words()["設計"], "interest")
        self.tap(["設計", "k"], ep="e2")
        self.assertEqual(self.words()["設計"], "known")

    def test_a_blue_word_marked_known_in_one_episode_is_known_everywhere(self):
        self.meet("クエスト", ep="e1")
        self.meet("クエスト", ep="e2")
        self.conn.execute("UPDATE lemmas SET confirm_candidate = 1 WHERE lemma = 'クエスト'")
        W.refresh(self.conn, ["クエスト"])
        self.assertEqual(self.words()["クエスト"], "confirm")
        self.tap(["クエスト", "k"], ep="e1")
        self.assertEqual(self.words()["クエスト"], "known")

    def test_variants_follow_and_a_cross_blocks_them(self):
        self.meet("先輩", "センパイ")
        self.assertNotIn("センパイ", self.words())
        self.tap(["先輩", "k"])
        self.assertEqual(self.words().get("センパイ"), "known")
        self.meet("せんぱい", ep="e2")                     # first met after 先輩 was known
        self.assertEqual(self.words().get("せんぱい"), "known")
        self.tap(["センパイ", "u"], ep="e2")
        self.assertNotIn("センパイ", self.words())
        self.tap(["先輩", "u"], ep="e3")
        self.assertNotIn("せんぱい", self.words())

    def test_should_know_tops_itself_up(self):
        self.conn.executemany("INSERT INTO freq (lemma, rank, source) VALUES (?, ?, 'show_graph')",
                              [("山", 1), ("川", 2), ("海", 3)])
        with mock.patch.object(W, "SHOULD_KNOW_WINDOW", 2):
            lc.promote(self.conn)
            self.assertEqual(self.words(), {"山": "should_know", "川": "should_know"})
            self.tap(["山", "k"])
            self.assertEqual(self.words(), {"山": "known", "川": "should_know", "海": "should_know"})

    def test_rev_moves_only_when_a_list_does(self):
        self.tap(["設計", "h"])
        r = W.rev(self.conn)
        lc.promote(self.conn)
        self.meet("犬")
        self.assertEqual(W.rev(self.conn), r)
        self.tap(["犬", "k"])
        self.assertGreater(W.rev(self.conn), r)
        r = W.rev(self.conn)
        self.conn.execute("DELETE FROM lemmas WHERE lemma = '犬'")  # any writer at all
        self.assertGreater(W.rev(self.conn), r)

    def test_one_word_and_everything_agree(self):
        self.meet("先輩", "センパイ", "犬", "猫")
        self.tap(["先輩", "k"], ["犬", "h"], ["猫", "u"])
        one = [tuple(r) for r in self.conn.execute("SELECT * FROM lemmas ORDER BY lemma")]
        lc.promote(self.conn)
        self.assertEqual(one, [tuple(r) for r in self.conn.execute("SELECT * FROM lemmas ORDER BY lemma")])

    def test_a_tap_during_a_full_pass_is_not_overwritten(self):
        self.meet("犬", "猫")
        other, real, done = lc.open_db(self.path), lc._judge, []

        def judge(evs, *a, **kw):
            v = real(evs, *a, **kw)
            if not done:  # the full pass has read its rows; now the user taps
                done.append(1)
                self.tap(["犬", "k"], ["猫", "k"], conn=other)
            return v
        with mock.patch.object(lc, "_judge", judge):
            lc.promote(self.conn)
        other.close()
        self.assertEqual({w: self.words().get(w) for w in ("犬", "猫")}, {"犬": "known", "猫": "known"})

    def at(self, second):
        return mock.patch.object(lc, "now_iso", lambda: f"2026-12-22T10:00:{second:02d}+00:00")

    def test_the_latest_mark_wins(self):
        for i, (mark, want) in enumerate([("k", "known"), ("h", "interest"), ("u", None),
                                          ("h", "interest"), ("k", "known"), ("u", None)]):
            with self.at(i):
                self.tap(["苦手", mark], ep=f"e{i}")
            self.assertEqual(self.words().get("苦手"), want, (i, mark))

    def test_changing_your_mind_in_one_episode_and_resending(self):
        send = lambda n, m, changed: lc.apply_taps(self.conn, {  # noqa: E731
            "episode_id": "e1", "batch_id": f"c{n}", "taps": [["犬", m]],
            "changed": [["犬", ""]] if changed else []}, watched=False)
        for i, m in enumerate("kuk"):
            with self.at(i):
                send(i, m, True)
        self.assertEqual(self.words().get("犬"), "known")
        with self.at(10):
            self.tap(["犬", "u"], ep="e2")
        with self.at(11):
            send(11, "k", False)  # e1's old ✓ riding along in a later batch
        self.assertNotIn("犬", self.words())

    def test_purge_takes_the_mark_back(self):
        self.meet("犬")
        self.tap(["犬", "k"])
        lc.purge_episode(self.conn, "e1")
        self.assertEqual(self.words(), {})


if __name__ == "__main__":
    unittest.main()
