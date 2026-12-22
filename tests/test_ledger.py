"""Ledger state-machine tests: schema, idempotency, watched-gate, promote rules."""

import json
import sqlite3
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc
from ledger import wordlists  # noqa: E402


def _exposure_payload(episode_id, lemmas, other_unknown=0):
    return (
        {"id": episode_id, "title": f"ep {episode_id}", "source": "test", "kind": "local"},
        {lem: {"sentence_idx": 0, "known_ratio": 0.9,
               "other_unknown_count": other_unknown} for lem in lemmas},
    )


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.conn = lc.open_db(":memory:")

    def _expose_watched(self, lemma, n_episodes, other_unknown=0, start_idx=0):
        for i in range(start_idx, start_idx + n_episodes):
            ep, exp = _exposure_payload(f"ep{i}", [lemma], other_unknown)
            lc.record_exposure(self.conn, ep, exp)
            lc.mark_watched(self.conn, f"ep{i}")

    def test_schema_tables(self):
        tables = {r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"lemmas", "evidence", "episodes", "cards", "freq",
                         "tap_batches"} <= tables)

    def test_exposure_idempotent(self):
        ep, exp = _exposure_payload("e1", ["犬"])
        r1 = lc.record_exposure(self.conn, ep, exp)
        r2 = lc.record_exposure(self.conn, ep, exp)
        self.assertEqual(r1["new_rows"], 1)
        self.assertEqual(r2["new_rows"], 0)  # P4: re-run is a no-op
        count = self.conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
        self.assertEqual(count, 1)

    def test_watched_gate(self):
        # 6 unwatched episodes: exposures stay inert, lemma stays unknown.
        for i in range(6):
            ep, exp = _exposure_payload(f"e{i}", ["猫"])
            lc.record_exposure(self.conn, ep, exp)
        lc.promote(self.conn)
        status = self.conn.execute(
            "SELECT status, exposure_count FROM lemmas WHERE lemma='猫'").fetchone()
        self.assertEqual(status["status"], "unknown")
        self.assertEqual(status["exposure_count"], 0)

        # Watch them: rare-tier θ=6/spread 4 is met → surfaced for confirmation
        # (NOT auto-known — a fuzzy count can't assert knowledge).
        for i in range(6):
            lc.mark_watched(self.conn, f"e{i}")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, exposure_count, episode_spread, confirm_candidate "
            "FROM lemmas WHERE lemma='猫'").fetchone()
        self.assertEqual(row["status"], "learning")
        self.assertEqual(row["confirm_candidate"], 1)
        self.assertEqual(row["exposure_count"], 6)
        self.assertEqual(row["episode_spread"], 6)

        # Confirming it ("yes, I know it") promotes to known and clears the flag.
        lc.confirm_known_lemma(self.conn, "猫")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate FROM lemmas WHERE lemma='猫'").fetchone()
        self.assertEqual(row["status"], "known")
        self.assertEqual(row["confirm_candidate"], 0)

    def test_rating_set_clear_and_query(self):
        ep, exp = _exposure_payload("er", ["犬"])
        lc.record_exposure(self.conn, ep, exp)
        self.assertEqual(lc.set_rating(self.conn, "er", 4)["rating"], 4)
        rated = lc.query_ratings(self.conn)
        self.assertEqual([(r["id"], r["rating"]) for r in rated], [("er", 4)])
        self.assertIsNotNone(rated[0]["rated_at"])
        lc.set_rating(self.conn, "er", 2)  # re-rate overwrites
        self.assertEqual(lc.query_ratings(self.conn)[0]["rating"], 2)
        lc.set_rating(self.conn, "er", None)  # clear
        self.assertEqual(lc.query_ratings(self.conn), [])

    def test_rating_validation(self):
        ep, exp = _exposure_payload("er", ["犬"])
        lc.record_exposure(self.conn, ep, exp)
        for bad in (0, 6, 3.5, "4", True):
            with self.assertRaises(ValueError):
                lc.set_rating(self.conn, "er", bad)
        with self.assertRaises(KeyError):
            lc.set_rating(self.conn, "nope", 3)

    def test_rating_migration_adds_columns(self):
        # A pre-rating DB (episodes without the columns) must be healed by open_db.
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "old.db")
            raw = sqlite3.connect(db)
            raw.execute("""CREATE TABLE episodes (
                id TEXT PRIMARY KEY, title TEXT, source TEXT, kind TEXT,
                watched INTEGER DEFAULT 0, processed_at TEXT)""")
            raw.execute("INSERT INTO episodes (id) VALUES ('old_ep')")
            raw.commit()
            raw.close()
            conn = lc.open_db(db)
            lc.set_rating(conn, "old_ep", 5)
            self.assertEqual(lc.query_ratings(conn)[0]["rating"], 5)
            conn.close()

    def test_theta_scaled_by_freq_rank(self):
        # Top-2k lemma needs only 2 exposures / 2 episodes.
        self.conn.execute(
            "INSERT INTO freq (lemma, rank, penetration, source) VALUES ('食べる', 100, 5000, 'show_graph')")
        self._expose_watched("食べる", 2)
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, freq_rank, confirm_candidate FROM lemmas WHERE lemma='食べる'").fetchone()
        # crosses the top-2k bar → confirmation candidate, not auto-known
        self.assertEqual(row["status"], "learning")
        self.assertEqual(row["confirm_candidate"], 1)
        self.assertEqual(row["freq_rank"], 100)

        # A rare lemma with the same 2 watched exposures stays unknown.
        self._expose_watched("薔薇", 2)
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='薔薇'").fetchone()["status"], "unknown")

    def test_confirm_queue_and_defer_snooze(self):
        # rare-tier θ=6/spread 4: six watched exposures surface a candidate
        self._expose_watched("蝶", 6)
        lc.promote(self.conn)
        self.conn.execute("UPDATE lemmas SET reading='チョウ' WHERE lemma='蝶'")
        queue = lc.query_confirm_queue(self.conn)
        self.assertEqual([c["lemma"] for c in queue], ["蝶"])
        self.assertEqual(queue[0]["reading"], "ちょう")  # furigana normalized to hiragana
        self.assertIn("episodes", queue[0])  # carries watched-episode context

        # "not yet" snoozes it: no longer a candidate, still learning
        lc.defer_known_lemma(self.conn, "蝶")
        lc.promote(self.conn)
        self.assertEqual(lc.query_confirm_queue(self.conn), [])
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='蝶'").fetchone()["status"], "learning")

        # after a "not yet" the word re-earns the bar: one fresh sighting is
        # not enough, θ/k fresh qualifying exposures (rare: 6 / 4) are
        time.sleep(1.1)  # ts resolution is seconds — land the exposures past the defer
        self._expose_watched("蝶", 5, start_idx=6)
        lc.promote(self.conn)
        self.assertEqual(lc.query_confirm_queue(self.conn), [])
        self._expose_watched("蝶", 1, start_idx=11)
        lc.promote(self.conn)
        self.assertEqual([c["lemma"] for c in lc.query_confirm_queue(self.conn)], ["蝶"])

        # confirming clears it from the queue and marks known
        lc.confirm_known_lemma(self.conn, "蝶")
        lc.promote(self.conn)
        self.assertEqual(lc.query_confirm_queue(self.conn), [])
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='蝶'").fetchone()["status"], "known")

    def test_confirm_needs_understood_context(self):
        # Precision gate: θ cleared in sentences that were mostly gaps is not
        # a candidate; the same word met in understood sentences is. Verbs
        # face the higher bar.
        def expose(lemma, n, kr, start):
            for i in range(start, start + n):
                ep, exp = _exposure_payload(f"c{i}", [lemma])
                exp[lemma]["known_ratio"] = kr
                lc.record_exposure(self.conn, ep, exp)
                lc.mark_watched(self.conn, f"c{i}")
        expose("薔薇", 6, 0.55, 0)
        expose("泳ぐ", 6, 0.75, 10)
        self.conn.execute("UPDATE lemmas SET pos='動詞' WHERE lemma='泳ぐ'")
        lc.promote(self.conn)
        rows = {r[0]: (r[1], r[2]) for r in self.conn.execute(
            "SELECT lemma, status, confirm_candidate FROM lemmas")}
        self.assertEqual(rows["薔薇"], ("learning", 0))  # θ met, context not understood
        self.assertEqual(rows["泳ぐ"], ("learning", 0))  # 0.75 clears the word bar, not the verb bar
        expose("薔薇", 6, 0.95, 20)   # mean now 0.75
        expose("泳ぐ", 6, 0.9, 30)    # mean 0.825
        lc.promote(self.conn)
        rows = {r[0]: r[1] for r in self.conn.execute(
            "SELECT lemma, confirm_candidate FROM lemmas")}
        self.assertEqual((rows["薔薇"], rows["泳ぐ"]), (1, 1))
        rep = lc.query_calibration(self.conn)
        self.assertEqual(rep["qualifying_bar"]["min_known_ratio"], 0.7)
        self.assertIn("yes_rate_by_known_ratio", rep)

    def test_exposure_comprehension_bar(self):
        # Q1: exposures with other unknowns in the sentence don't qualify.
        self._expose_watched("走る", 6, other_unknown=2)
        lc.promote(self.conn)
        row = self.conn.execute("SELECT status, exposure_count FROM lemmas WHERE lemma='走る'").fetchone()
        self.assertEqual(row["status"], "unknown")
        self.assertEqual(row["exposure_count"], 6)  # activated, just not qualifying

    def test_one_other_gap_qualifies(self):
        # 2026-09-07 calibration: a sentence with one other gap parses well
        # enough — the count is as predictive as the only-gap count was.
        self._expose_watched("蝶", 6, other_unknown=1)
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate FROM lemmas WHERE lemma='蝶'").fetchone()
        self.assertEqual(row["status"], "learning")
        self.assertEqual(row["confirm_candidate"], 1)

    def _session(self, sid, episode_id, kind, secs, duration=100.0):
        lc.record_view_session(self.conn, {
            "id": sid, "episode_id": episode_id, "kind": kind, "day": "2026-09-07",
            "start": "2026-09-07T10:00:00Z", "secs": secs, "duration": duration})

    def test_times_seen_tallies(self):
        # occ rides in the exposure context; a watched episode is one play.
        ep, exp = _exposure_payload("e1", ["猫"])
        exp["猫"].update({"occ": 5, "occ_clean": 4, "occ_near": 1})
        lc.record_exposure(self.conn, ep, exp)
        lc.mark_watched(self.conn, "e1")
        lc.promote(self.conn)
        ctx = json.loads(self.conn.execute(
            "SELECT context FROM evidence WHERE lemma='猫'").fetchone()[0])
        self.assertEqual((ctx["occ"], ctx["occ_clean"], ctx["occ_near"]), (5, 4, 1))
        row = self.conn.execute(
            "SELECT seen_active, seen_passive FROM lemmas WHERE lemma='猫'").fetchone()
        self.assertEqual((row["seen_active"], row["seen_passive"]), (5, 0))
        # Two Listen-tab loops (200 s over a 100 s file) = 2 passive plays;
        # passive never touches the active tally or θ.
        self._session("l1", "e1", "listen", 200.0)
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT seen_active, seen_passive, exposure_count FROM lemmas WHERE lemma='猫'").fetchone()
        self.assertEqual((row["seen_active"], row["seen_passive"]), (5, 10))
        self.assertEqual(row["exposure_count"], 1)
        # Two full player sittings recorded → active 5 × 2.
        self._session("w1", "e1", "watch", 200.0)
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT seen_active FROM lemmas WHERE lemma='猫'").fetchone()[0], 10)
        # Rows without a count (pre-tracking) read as one occurrence.
        ep2, exp2 = _exposure_payload("e2", ["猫"])
        lc.record_exposure(self.conn, ep2, exp2)
        lc.mark_watched(self.conn, "e2")
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT seen_active FROM lemmas WHERE lemma='猫'").fetchone()[0], 11)

    def test_times_seen_split_by_subtitle_state(self):
        # A sitting reports seconds per subtitle state; the lemma's times
        # seen split the same way, with plays no sitting described as
        # "unknown" and Listen-tab plays as "listen".
        ep, exp = _exposure_payload("e1", ["猫"])
        exp["猫"]["occ"] = 4
        lc.record_exposure(self.conn, ep, exp)
        lc.mark_watched(self.conn, "e1")
        lc.record_view_session(self.conn, {
            "id": "s1", "episode_id": "e1", "kind": "watch", "day": "2026-09-08",
            "start": "2026-09-08T10:00:00Z", "secs": 100.0, "duration": 100.0,
            "modes": {"on": 25.0, "off": 75.0}})
        lc.record_view_session(self.conn, {
            "id": "s2", "episode_id": "e1", "kind": "watch", "day": "2026-09-08",
            "start": "2026-09-08T11:00:00Z", "secs": 50.0, "duration": 100.0})  # old app: no modes
        lc.record_view_session(self.conn, {
            "id": "s3", "episode_id": "e1", "kind": "listen", "day": "2026-09-08",
            "start": "2026-09-08T12:00:00Z", "secs": 100.0, "duration": 100.0})
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT seen_active, seen_passive, seen_by_mode FROM lemmas WHERE lemma='猫'").fetchone()
        self.assertEqual((row["seen_active"], row["seen_passive"]), (6, 4))
        self.assertEqual(json.loads(row["seen_by_mode"]),
                         {"on": 1, "off": 3, "unknown": 2, "listen": 4})
        self.assertEqual(lc.query_view_sessions(self.conn)[0]["modes"], {"on": 25.0, "off": 75.0})
        with self.assertRaises(ValueError):
            lc.record_view_session(self.conn, {
                "id": "s4", "episode_id": "e1", "kind": "watch", "day": "2026-09-08",
                "start": "2026-09-08T13:00:00Z", "secs": 1.0, "modes": {"subs": 1.0}})
        self.assertEqual(lc.query_confirm_queue(self.conn), [])  # shape check only

    def test_reading_tallies_apart_from_watching(self):
        # A manga volume read in the reader: its sittings are kind=read, so
        # the word's sightings there land in seen_read / seen_by_mode["read"]
        # (never the player's "unknown" state), first_medium says where the
        # word was first met, and lookups keep their per-mode split.
        ep, exp = _exposure_payload("manga_x_v01", ["猫", "犬"])
        ep["kind"] = "manga"
        exp["猫"].update({"occ": 3, "at": [10.0, 20.0, 30.0], "t": 10.0})
        exp["犬"].update({"occ": 1, "at": [40.0], "t": 40.0})
        lc.record_exposure(self.conn, ep, exp)
        lc.record_view_session(self.conn, {
            "id": "r1", "episode_id": "manga_x_v01", "kind": "read", "day": "2026-09-22",
            "start": "2026-09-22T10:00:00Z", "secs": 300.0, "duration": 100.0,
            "played": [[0.0, 35.0]]})
        # the same word later watched in the player, subtitles on
        ep2, exp2 = _exposure_payload("e2", ["猫"])
        exp2["猫"].update({"occ": 2, "at": [5.0, 50.0], "t": 5.0})
        lc.record_exposure(self.conn, ep2, exp2)
        lc.record_view_session(self.conn, {
            "id": "w1", "episode_id": "e2", "kind": "watch", "day": "2026-09-23",
            "start": "2026-09-23T10:00:00Z", "secs": 100.0, "duration": 100.0,
            "modes": {"on": 100.0}, "played": [[0.0, 100.0]]})
        r = lc.apply_taps(self.conn, {"episode_id": "manga_x_v01", "batch_id": "b1",
                                  "taps": [["犬", "k", "", "none", "manga"]],
                                  "lookups": [["猫", 3, {"none": 3}, "word", {"manga": 2, "on": 1}]]})
        self.assertEqual(r["promote"]["status_transitions"], 1)  # 犬 → known
        lc.promote(self.conn)
        rows = {r["lemma"]: dict(r) for r in self.conn.execute("SELECT * FROM lemmas")}
        cat = rows["猫"]
        self.assertEqual((cat["seen_active"], cat["seen_read"]), (5, 3))
        self.assertEqual(json.loads(cat["seen_by_mode"]), {"read": 3, "on": 2})
        self.assertEqual(json.loads(cat["lookups_by_mode"]), {"manga": 2, "on": 1})
        self.assertEqual(cat["first_medium"], "read")
        self.assertEqual(rows["犬"]["first_medium"], None)  # its page never played
        self.assertEqual(rows["犬"]["status"], "known")

        media = lc.query_media(self.conn)["media"]
        self.assertEqual((media["read"]["sittings"], media["watch"]["sittings"]), (1, 1))
        self.assertEqual(media["read"]["words_seen"], 3)
        self.assertEqual(media["watch"]["words_seen"], 2)
        self.assertEqual(media["read"]["unique_words"], 1)
        self.assertEqual(media["read"]["only_here"], 0)  # 猫 was watched too
        self.assertEqual(media["read"]["first_met"], 1)
        self.assertEqual((media["read"]["lookups"], media["watch"]["lookups"]), (2, 1))
        self.assertEqual(media["read"]["unique_looked_up"], 1)
        self.assertEqual(media["read"]["marked_known"], 1)
        self.assertEqual(media["read"]["became_known"], 1)
        self.assertEqual(media["read"]["became_known_30d"], 1)
        self.assertEqual(media["listen"]["words_seen"], 0)

        # the status log: 犬 unknown → known, tipped by a mark made in the reader
        log = lc.query_status_log(self.conn)
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0]["lemma"], log[0]["from_status"], log[0]["to_status"],
                          log[0]["cause_source"], log[0]["cause_medium"]),
                         ("犬", "unknown", "known", "tap_known", "read"))
        self.assertEqual(lc.query_why(self.conn, "犬")["status_log"][0]["to_status"], "known")
        # a re-promote with nothing new writes nothing
        self.assertEqual(lc.promote(self.conn)["status_transitions"], 0)
        # ✗ from a list review (no episode): learning, logged under "list"
        lc.apply_taps(self.conn, {"batch_id": "b2", "taps": [["犬", "u"]]}, watched=False)
        lc.promote(self.conn)
        log = lc.query_status_log(self.conn, lemma="犬")
        self.assertEqual((log[0]["to_status"], log[0]["cause_medium"]), ("learning", "list"))
        self.assertEqual(lc.query_media(self.conn)["elsewhere"]["list"]["became_learning"], 1)

    def test_reading_speed_from_page_words(self):
        # coverage's sentences → per-page word / char counts; a reader
        # sitting's page spans × those counts ÷ its minutes = a speed, rolled
        # up per day, per volume and all-time
        sentences = [
            {"start": 0.0, "text": "犬が走る。", "tokens": [{"s": "犬"}, {"s": "が"}, {"s": "走る"}, {"s": "。"}]},
            {"start": 0.1, "text": "はい！", "tokens": [{"s": "はい"}, {"s": "！"}]},
            {"start": 30.0, "text": "猫だ", "tokens": [{"s": "猫"}, {"s": "だ"}]},
            {"start": 90.0, "text": "…", "tokens": [{"s": "…"}]},
        ]
        pw = lc.page_words_from_sentences(sentences, 30.0)
        self.assertEqual(pw, {"secs": 30.0, "words": [4, 2, 0, 0], "chars": [6, 2, 0, 0]})
        ep, exp = _exposure_payload("manga_z_v01", ["猫"])
        ep["kind"] = "manga"
        ep["title"] = "Z vol 1"
        lc.record_exposure(self.conn, ep, exp)
        lc.set_page_words(self.conn, "manga_z_v01", pw)
        with self.assertRaises(KeyError):
            lc.set_page_words(self.conn, "nope", pw)
        # pages 0-1 in 60 s, then page 1 again + page 2 in 30 s the next day;
        # a hand-typed reading entry has no pages and stays out of the speed
        lc.record_view_session(self.conn, {
            "id": "r1", "episode_id": "manga_z_v01", "kind": "read", "day": "2026-09-22",
            "start": "2026-09-22T10:00:00Z", "secs": 60.0, "duration": 120.0,
            "played": [[0.0, 30.0], [30.0, 60.0], [0.0, 30.0]]})
        lc.record_view_session(self.conn, {
            "id": "r2", "episode_id": "manga_z_v01", "kind": "read", "day": "2026-09-23",
            "start": "2026-09-23T10:00:00Z", "secs": 30.0, "duration": 120.0,
            "played": [[30.0, 90.0]]})
        lc.record_view_session(self.conn, {
            "id": "m1", "episode_id": "manual", "kind": "read", "day": "2026-09-23",
            "start": "2026-09-23T12:00:00Z", "secs": 600.0, "source": "manual"})
        rd = lc.query_reading(self.conn)
        d1, d2 = rd["days"]
        self.assertEqual((d1["day"], d1["pages"], d1["words"], d1["chars"], d1["minutes"]),
                         ("2026-09-22", 2, 6, 8, 1.0))
        self.assertEqual((d1["wpm"], d1["cpm"]), (6.0, 8.0))
        self.assertEqual((d2["pages"], d2["words"], d2["wpm"]), (2, 2, 4.0))
        v = rd["volumes"][0]
        self.assertEqual((v["title"], v["pages_read"], v["page_count"], v["sittings"]),
                         ("Z vol 1", 3, 4, 2))
        t = rd["total"]
        self.assertEqual((t["pages_read"], t["pages_turned"], t["words"], t["minutes"]),
                         (3, 4, 8, 1.5))
        self.assertEqual(t["wpm"], round(8 / 1.5, 1))
        media = lc.query_media(self.conn)
        r = media["media"]["read"]
        self.assertEqual((r["pages_read"], r["words_read"], r["words_per_minute"]),
                         (3, 8, round(8 / 1.5, 1)))
        self.assertEqual(r["app_hours"], round(1.5 / 60, 1))
        self.assertEqual(len(media["reading"]["days"]), 2)
        # an unstamped volume: pages and minutes count, no speed
        ep2, exp2 = _exposure_payload("manga_q_v01", ["犬"])
        ep2["kind"] = "manga"
        lc.record_exposure(self.conn, ep2, exp2)
        lc.record_view_session(self.conn, {
            "id": "r3", "episode_id": "manga_q_v01", "kind": "read", "day": "2026-09-24",
            "start": "2026-09-24T10:00:00Z", "secs": 120.0, "played": [[0.0, 60.0]]})
        rd = lc.query_reading(self.conn)
        d3 = rd["days"][-1]
        self.assertEqual((d3["pages"], d3["words"], d3["wpm"], d3["minutes"], d3["minutes_measured"]),
                         (2, 0, None, 2.0, 0.0))
        self.assertEqual(rd["total"]["wpm"], round(8 / 1.5, 1))  # unchanged

    def test_words_per_hour_density(self):
        ep, exp = _exposure_payload("e1", ["猫"])
        exp["猫"].update({"occ": 30, "at": [float(i) for i in range(30)], "t": 0.0})
        lc.record_exposure(self.conn, ep, exp)
        lc.record_view_session(self.conn, {
            "id": "w1", "episode_id": "e1", "kind": "watch", "day": "2026-09-22",
            "start": "2026-09-22T10:00:00Z", "secs": 1800.0, "duration": 1800.0,
            "played": [[0.0, 1800.0]]})
        lc.record_view_session(self.conn, {
            "id": "m1", "episode_id": "typed", "kind": "watch", "day": "2026-09-22",
            "start": "2026-09-22T12:00:00Z", "secs": 3600.0, "source": "manual"})
        lc.promote(self.conn)
        w = lc.query_media(self.conn)["media"]["watch"]
        self.assertEqual((w["hours"], w["app_hours"]), (1.5, 0.5))
        self.assertEqual(w["words_per_hour"], 60)  # 30 sightings over the app's half hour
        self.assertIsNone(lc.query_media(self.conn)["media"]["listen"]["words_per_hour"])

    def test_manga_without_sittings_still_reads(self):
        # legacy path: a finished manga row with no sitting on record credits
        # one play of everything, and that play is reading, not "unknown"
        ep, exp = _exposure_payload("manga_y_v01", ["猫"])
        ep["kind"] = "manga"
        exp["猫"]["occ"] = 4
        lc.record_exposure(self.conn, ep, exp)
        lc.mark_watched(self.conn, "manga_y_v01")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT seen_active, seen_read, seen_by_mode, first_medium FROM lemmas "
            "WHERE lemma='猫'").fetchone()
        self.assertEqual((row["seen_active"], row["seen_read"], row["first_medium"]),
                         (4, 4, "read"))
        self.assertEqual(json.loads(row["seen_by_mode"]), {"read": 4})

    def test_claims_and_lookups_record_where_the_word_was_met(self):
        lc.apply_taps(self.conn, {"episode_id": "ep0", "batch_id": "m1",
                                  "taps": [["窓", "k", "", "confirm", "off"],
                                           ["扉", "k", "", "", "prep"],
                                           ["壁", "k", "", "", "bogus"]],
                                  "lookups": [["窓", 3, {"confirm": 3}, "", {"on": 1, "audio": 2}]]},
                      watched=False)
        ctx = {r[0]: json.loads(r[1]) for r in self.conn.execute(
            "SELECT lemma, context FROM evidence WHERE source='tap_known'")}
        self.assertEqual((ctx["窓"]["list"], ctx["窓"]["mode"]), ("confirm", "off"))
        self.assertEqual((ctx["扉"]["list"], ctx["扉"]["mode"]), (None, "prep"))
        self.assertIsNone(ctx["壁"]["mode"])
        look = json.loads(self.conn.execute(
            "SELECT context FROM evidence WHERE source='lookup'").fetchone()[0])
        self.assertEqual(look, {"n": 3, "lists": {"confirm": 3}, "modes": {"on": 1, "audio": 2}})

    def test_player_sitting_activates_episode(self):
        # Subtitles off, no taps, never closed out: a player sitting past
        # 80 % of the episode still activates its exposures. A Listen-tab
        # play of an unwatched episode does not.
        for eid in ("w", "l"):
            ep, exp = _exposure_payload(eid, ["鳥"])
            exp["鳥"]["occ"] = 3
            lc.record_exposure(self.conn, ep, exp)
        self._session("s1", "w", "watch", 85.0)
        self._session("s2", "l", "listen", 100.0)
        lc.promote(self.conn)
        watched = dict(self.conn.execute("SELECT id, watched FROM episodes").fetchall())
        self.assertEqual(watched, {"w": 1, "l": 0})
        row = self.conn.execute(
            "SELECT exposure_count, seen_active, seen_passive FROM lemmas WHERE lemma='鳥'").fetchone()
        self.assertEqual((row["exposure_count"], row["seen_active"], row["seen_passive"]),
                         (1, 3, 3))

    def test_fast_read_finishes_on_pages_not_clock(self):
        # A manga sitting's duration is pseudo-time (30 s a page); a reader
        # who turned every page at ~24 s logged < 80 % of it in wall-clock
        # yet saw every page. Finished follows the pages on screen, unioned
        # across sittings (overlaps and revisits counted once).
        for eid in ("m_fast", "m_part"):
            ep, exp = _exposure_payload(eid, ["剣"])
            lc.record_exposure(self.conn, ep, exp)
        for sid, eid, secs, played in (
                ("r1", "m_fast", 1200.0, [[0.0, 1500.0], [1470.0, 1500.0]]),
                ("r2", "m_fast", 1200.0, [[1470.0, 3000.0]]),
                ("r3", "m_part", 2900.0, [[0.0, 900.0], [0.0, 900.0]])):
            lc.record_view_session(self.conn, {
                "id": sid, "episode_id": eid, "kind": "read", "day": "2026-10-10",
                "start": "2026-10-10T09:00:00Z", "secs": secs, "duration": 3000.0,
                "played": played})
        lc.activate_played_episodes(self.conn)
        watched = dict(self.conn.execute("SELECT id, watched FROM episodes").fetchall())
        self.assertEqual(watched, {"m_fast": 1, "m_part": 0})

    def test_exposure_credit_follows_played_ranges(self):
        # "I got exposed to the word when I got exposed to it": credit comes
        # from the sittings' played ranges against each occurrence's time —
        # no watched flag, no 80 % bar. 猫 occurs at 10 s, 50 s and 90 s of a
        # 100 s episode; 犬 only at 90 s.
        ep, exp = _exposure_payload("e1", ["猫", "犬"])
        exp["猫"].update({"occ": 3, "at": [10.0, 50.0, 90.0], "t": 10.0})
        exp["犬"].update({"occ": 1, "at": [90.0], "t": 90.0})
        lc.record_exposure(self.conn, ep, exp)
        # a 2 % sitting: only the first two seconds played → nothing credited
        lc.record_view_session(self.conn, {
            "id": "s0", "episode_id": "e1", "kind": "watch", "day": "2026-09-10",
            "start": "2026-09-10T09:00:00Z", "secs": 2.0, "duration": 100.0,
            "played": [[0.0, 2.0]]})
        lc.promote(self.conn)
        rows = {r[0]: r for r in self.conn.execute(
            "SELECT lemma, status, exposure_count, seen_active FROM lemmas")}
        self.assertEqual((rows["猫"]["exposure_count"], rows["猫"]["seen_active"]), (0, 0))
        self.assertEqual(self.conn.execute(
            "SELECT watched FROM episodes WHERE id='e1'").fetchone()[0], 0)
        # watched the first half, rewound and watched 40–60 again
        lc.record_view_session(self.conn, {
            "id": "s1", "episode_id": "e1", "kind": "watch", "day": "2026-09-10",
            "start": "2026-09-10T10:00:00Z", "secs": 70.0, "duration": 100.0,
            "played": [[0.0, 55.0], [40.0, 60.0]], "modes": {"on": 70.0}})
        lc.promote(self.conn)
        rows = {r[0]: r for r in self.conn.execute(
            "SELECT lemma, status, exposure_count, seen_active, seen_by_mode FROM lemmas")}
        # 猫: 10 s once, 50 s twice (the rewind), 90 s never → 3 times seen
        self.assertEqual((rows["猫"]["exposure_count"], rows["猫"]["seen_active"]), (1, 3))
        self.assertEqual(json.loads(rows["猫"]["seen_by_mode"]), {"on": 3})
        # 犬 sits in the part never played: still inert
        self.assertEqual((rows["犬"]["exposure_count"], rows["犬"]["seen_active"]), (0, 0))
        # a 55 % play is not "watched" by the finished-marker either — and
        # that flag no longer matters for credit
        self.assertEqual(self.conn.execute(
            "SELECT watched FROM episodes WHERE id='e1'").fetchone()[0], 0)
        # deleting now keeps the played words and drops the never-played one
        res = lc.purge_episode(self.conn, "e1")
        self.assertEqual((res["purged"], res["evidence"], res["retained"]), ("played", 1, 1))
        left = {r[0] for r in self.conn.execute(
            "SELECT lemma FROM evidence WHERE source='exposure'")}
        self.assertEqual(left, {"猫"})

    def test_exposure_credit_qualifies_only_when_the_recorded_sentence_played(self):
        # 6 clean exposures across 6 episodes would clear θ — but the sitting
        # that played each episode stopped short of the recorded sentence in
        # 4 of them, so only 2 qualify and the word stays unknown.
        for i in range(6):
            ep, exp = _exposure_payload(f"e{i}", ["蝶"])
            exp["蝶"].update({"occ": 1, "at": [80.0], "t": 80.0})
            lc.record_exposure(self.conn, ep, exp)
            reached = 90.0 if i < 2 else 30.0
            lc.record_view_session(self.conn, {
                "id": f"s{i}", "episode_id": f"e{i}", "kind": "watch", "day": "2026-09-10",
                "start": "2026-09-10T10:00:00Z", "secs": reached, "duration": 100.0,
                "played": [[0.0, reached]]})
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, exposure_count, confirm_candidate FROM lemmas WHERE lemma='蝶'").fetchone()
        self.assertEqual((row["status"], row["exposure_count"], row["confirm_candidate"]),
                         ("unknown", 2, 0))
        # …and the claim snapshot agrees with promote (train = serve)
        snap = lc.claim_snapshot(self.conn, "蝶")
        self.assertEqual((snap["eps"], snap["q"], snap["occ"]), (2, 2, 2))

    def test_legacy_sittings_and_flag_still_credit(self):
        # A sitting from before ranges were recorded implies the span its
        # reached/secs describe; an episode with no sittings at all keeps
        # the old rule (watched = one play of everything).
        ep, exp = _exposure_payload("old", ["鳥"])
        exp["鳥"].update({"occ": 2, "at": [20.0, 80.0], "t": 20.0})
        lc.record_exposure(self.conn, ep, exp)
        lc.record_view_session(self.conn, {
            "id": "r1", "episode_id": "old", "kind": "watch", "day": "2026-09-01",
            "start": "2026-09-01T10:00:00Z", "secs": 30.0, "reached": 40.0, "duration": 100.0})
        ep2, exp2 = _exposure_payload("flag", ["鳥"])
        exp2["鳥"].update({"occ": 2, "at": [20.0, 80.0], "t": 20.0})
        lc.record_exposure(self.conn, ep2, exp2)
        lc.mark_watched(self.conn, "flag")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT exposure_count, seen_active FROM lemmas WHERE lemma='鳥'").fetchone()
        # old: the 10–40 s span covers the 20 s occurrence only → 1; flag: 2
        self.assertEqual((row["exposure_count"], row["seen_active"]), (2, 3))

    def test_backfill_occurrences_from_coverage(self):
        import tempfile
        ep, exp = _exposure_payload("e9", ["犬", "走る"])
        lc.record_exposure(self.conn, ep, exp)
        lc.record_exposure(self.conn, *_exposure_payload("gone", ["犬"]))
        cov = {"episode_id": "e9", "sentences": [
            {"idx": 0, "start": 1.25, "unknown": [],
             "tokens": [{"l": "犬", "c": True}, {"l": "が", "c": False}, {"l": "走る", "c": True}]},
            {"idx": 1, "start": 7.0, "unknown": ["守る"],
             "tokens": [{"l": "犬", "c": True}, {"l": "守る", "c": True}]},
            {"idx": 2, "start": 12.5, "unknown": ["A", "B"],
             "tokens": [{"l": "犬", "c": True}, {"l": "A", "c": True}, {"l": "B", "c": True}]},
        ]}
        with tempfile.TemporaryDirectory() as root:
            d = Path(root) / "e9"
            d.mkdir()
            (d / "coverage.json").write_text(json.dumps(cov), encoding="utf-8")
            r = lc.backfill_occurrences(self.conn, root)
            self.assertEqual(r, {"episodes": 1, "rows_updated": 2})
            # re-run is a no-op
            self.assertEqual(lc.backfill_occurrences(self.conn, root)["rows_updated"], 0)
        ctx = {r["episode_id"]: json.loads(r["context"]) for r in self.conn.execute(
            "SELECT episode_id, context FROM evidence WHERE lemma='犬'")}
        self.assertEqual((ctx["e9"]["occ"], ctx["e9"]["occ_clean"], ctx["e9"]["occ_near"]),
                         (3, 1, 1))
        # …and WHEN: every occurrence's sentence start, plus the recorded
        # sentence's own (sentence_idx 0) — what exposure credit reads
        self.assertEqual((ctx["e9"]["at"], ctx["e9"]["t"]), ([1.2, 7.0, 12.5], 1.2))
        self.assertEqual(ctx["e9"]["other_unknown_count"], 0)  # untouched
        self.assertNotIn("occ", ctx["gone"])  # no coverage.json on disk

    def test_calibration_report(self):
        self._expose_watched("蝶", 6)
        lc.promote(self.conn)
        lc.confirm_known_lemma(self.conn, "蝶")
        self._expose_watched("鯨", 6)
        lc.promote(self.conn)
        lc.defer_known_lemma(self.conn, "鯨")
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b",
                                  "taps": [["諦める", "k"]]})
        rep = lc.query_calibration(self.conn)
        self.assertEqual(rep["confirm_answers"], 2)
        self.assertEqual(rep["confirm_yes_rate"], 0.5)
        self.assertEqual(rep["yes_rate_by_qualifying"]["rare"]["6"], {"yes": 1, "n": 2, "rate": 0.5})
        self.assertEqual(rep["suggested_theta"], {"rare": None})
        self.assertEqual(rep["tap_known_by_episodes_seen"], {"rare": {"0": 1}})
        self.assertEqual(rep["occurrence_coverage"], {"rows": 12, "with_count": 0})

    def test_tap_known_promotes(self):
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["諦める", "k"]]})
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='諦める'").fetchone()["status"], "known")

    def test_phrase_tap_is_its_own_item(self):
        # the player's phrase layer (GRAMMAR.md): marking 血が騒ぐ known
        # touches the phrase key only — 血 / 騒ぐ keep their own verdicts
        lc.apply_taps(self.conn, {"episode_id": "ep1", "batch_id": "b1",
                                  "taps": [["血が騒ぐ", "k", "phrase"], ["血", "k"]]})
        lc.promote(self.conn)
        rows = {r["lemma"]: r for r in self.conn.execute(
            "SELECT lemma, kind, status, pos FROM lemmas")}
        self.assertEqual((rows["血が騒ぐ"]["kind"], rows["血が騒ぐ"]["status"],
                          rows["血が騒ぐ"]["pos"]), ("phrase", "known", "expression"))
        self.assertEqual((rows["血"]["kind"], rows["血"]["status"]), ("word", "known"))
        self.assertNotIn("騒ぐ", rows)
        self.assertEqual(self.conn.execute(
            "SELECT kind FROM evidence WHERE lemma = '血が騒ぐ'").fetchone()["kind"], "phrase")
        # an unknown kind is ignored, never a crash
        res = lc.apply_taps(self.conn, {"episode_id": "ep1", "batch_id": "b2",
                                        "taps": [["〜てしまう", "k", "grammar"]]})
        self.assertEqual(res["applied"], 0)

    def test_tap_unknown_demotes_and_flags_conflict(self):
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["諦める", "k"]]})
        time.sleep(1.1)  # ts resolution is seconds; make the demotion strictly fresher
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b2",
                                  "taps": [["諦める", "u"]]})
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, needs_review FROM lemmas WHERE lemma='諦める'").fetchone()
        self.assertEqual(row["status"], "learning")  # rule 1 cancels known
        self.assertEqual(row["needs_review"], 1)     # strong positive also exists

    def test_tap_unknown_lands_on_think_you_know_when_exposures_qualify(self):
        # ✗ only retracts the known claim (LIVE_REVIEW.md §5a): a word whose
        # qualifying exposures already clear θ is a confirm candidate at once,
        # not parked in an unlisted "learning" limbo.
        self.conn.execute("INSERT INTO freq (lemma, rank, source) VALUES ('くれる', 7, 'show_graph')")
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["くれる", "k"]]})
        self._expose_watched("くれる", 3)  # θ=2, spread 2 for rank < 2000
        time.sleep(1.1)
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b2",
                                  "taps": [["くれる", "u"]]})
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate FROM lemmas WHERE lemma='くれる'").fetchone()
        self.assertEqual(row["status"], "learning")
        self.assertEqual(row["confirm_candidate"], 1)
        self.assertIn("くれる", lc.confirm_words(self.conn))
        self.assertIn("くれる", lc.marked_unknown(self.conn))
        # blue outranks green: not in the should-know window while a candidate
        self.assertNotIn("くれる", lc.should_know(self.conn))
        # a "not yet" from the confirm card still snoozes it as before
        lc.defer_known_lemma(self.conn, "くれる")
        lc.promote(self.conn)
        self.assertNotIn("くれる", lc.confirm_words(self.conn))

    def test_tap_unknown_drops_frequent_word_into_should_know(self):
        # A frequent word ✗'d with too few exposures for blue falls into the
        # should-know window by set subtraction — no special casing.
        self.conn.execute("INSERT INTO freq (lemma, rank, source) VALUES ('行く', 12, 'show_graph')")
        lc.import_known(self.conn, ["行く"])
        lc.promote(self.conn)
        self.assertNotIn("行く", lc.should_know(self.conn))
        self.assertEqual(lc.marked_unknown(self.conn), set())
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["行く", "u"]]})
        lc.promote(self.conn)
        self.assertIn("行く", lc.should_know(self.conn))
        self.assertEqual(lc.marked_unknown(self.conn), {"行く"})
        # ✓ again later: known once more, and the ✗ paint is withdrawn
        time.sleep(1.1)
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b2",
                                  "taps": [["行く", "k"]]})
        lc.promote(self.conn)
        self.assertNotIn("行く", lc.should_know(self.conn))
        self.assertEqual(lc.marked_unknown(self.conn), set())

    def test_tap_unknown_on_anki_known_flags_replace(self):
        # Q2: demotion of a live-Anki-known word is a union no-op — the tap
        # means the card isn't working → needs_review.
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["時計", "u"]]})
        lc.promote(self.conn, anki_known={"時計"})
        row = self.conn.execute(
            "SELECT status, needs_review FROM lemmas WHERE lemma='時計'").fetchone()
        self.assertEqual(row["needs_review"], 1)

    def test_import_known_promotes(self):
        r = lc.import_known(self.conn, ["諦める", "頑丈", "  "], origin="ankimorphs")
        self.assertEqual(r["imported"], 2)  # blank line dropped
        lc.promote(self.conn)
        for lemma in ("諦める", "頑丈"):
            self.assertEqual(self.conn.execute(
                "SELECT status FROM lemmas WHERE lemma=?", (lemma,)
            ).fetchone()["status"], "known")

    def test_import_idempotent(self):
        lc.import_known(self.conn, ["諦める"])
        r = lc.import_known(self.conn, ["諦める", "頑丈"])
        self.assertEqual(r["imported"], 1)
        self.assertEqual(r["already_imported"], 1)
        count = self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE source='import'").fetchone()[0]
        self.assertEqual(count, 2)

    def test_tap_unknown_demotes_import_quietly(self):
        # Bulk lists are noisy: the user's correction wins with no conflict flag.
        lc.import_known(self.conn, ["諦める"])
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["諦める", "u"]]})
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, needs_review FROM lemmas WHERE lemma='諦める'").fetchone()
        self.assertEqual(row["status"], "learning")   # tie goes to the negative
        self.assertEqual(row["needs_review"], 0)      # import ≠ deliberate tap

    def test_exposure_after_tap_unknown_never_reinstates_known(self):
        # No exposure auto-movement: a ✗ holds until the next deliberate
        # positive. A curated exposure landing after the tap is a sighting,
        # not a verdict, so an older import/tap must not come back as known.
        lc.import_known(self.conn, ["諦める"])
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b1",
                                  "taps": [["諦める", "u"]]})
        time.sleep(1.1)
        self._expose_watched("諦める", 3)
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='諦める'").fetchone()["status"], "learning")
        # the next ✓ does reinstate it
        time.sleep(1.1)
        lc.apply_taps(self.conn, {"episode_id": None, "batch_id": "b2",
                                  "taps": [["諦める", "k"]]})
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='諦める'").fetchone()["status"], "known")

    def test_word_and_phrase_evidence_share_one_verdict(self):
        # An imported word whose sightings were recorded as a phrase headword
        # is one lemmas row: judged once, known, and logged once — not
        # flipped by whichever evidence group promote wrote last.
        lc.import_known(self.conn, ["役に立つ"])
        self.conn.execute(
            "INSERT INTO episodes (id, title, source, kind, watched) VALUES ('ep1', 't', 's', 'youtube', 1)")
        self.conn.execute(
            "INSERT INTO evidence (lemma, kind, source, polarity, weight, episode_id, context, ts) "
            "VALUES ('役に立つ', 'phrase', 'exposure', 1, 1.0, 'ep1', "
            "'{\"sentence_idx\": 0, \"classification\": \"comprehensible\"}', '2099-01-01T00:00:00+00:00')")
        self.conn.commit()
        lc.promote(self.conn)
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT kind, status, exposure_count FROM lemmas WHERE lemma='役に立つ'").fetchone()
        self.assertEqual((row["kind"], row["status"], row["exposure_count"]), ("word", "known", 1))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM status_log WHERE lemma='役に立つ'").fetchone()[0], 1)

    def test_materialize_is_ledger_only_no_anki(self):
        # Retired Anki: the known set must come from the ledger alone — no
        # AnkiConnect call, no cache, works with no known_words config at all.
        from unittest import mock
        lc.import_known(self.conn, ["諦める"], origin="anki_final")
        lc.promote(self.conn)
        with mock.patch("ledger.anki_known.anki_request",
                        side_effect=AssertionError("AnkiConnect must not be called")):
            bundle = lc.materialize_known(self.conn)
            bundle2 = lc.materialize_known(self.conn, {"ledger_db": ":memory:"})
        self.assertIn("諦める", bundle["known"])
        self.assertEqual(bundle["known"], bundle2["known"])
        self.assertEqual(bundle["sources"]["ledger"], 1)

    def test_materialize_bridges_external_lemma_forms(self):
        # MeCab-style kana lemmas from an import must join Sudachi tokens
        # via normalized_form (くる→来る, ところ→所).
        import tempfile
        lc.import_known(self.conn, ["くる", "ところ"])
        lc.promote(self.conn)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"work_dir": tmp,
                   "known_words": {"sources": [], "cache_hours": 0}}
            bundle = lc.materialize_known(self.conn, cfg)
        self.assertEqual(set(bundle["sources"]), {"ledger", "union"})
        self.assertIn("来る", bundle["norm_known"])
        self.assertIn("所", bundle["norm_known"])
        from engine.lemma import KnownSet, tokenize
        ks = KnownSet(bundle["known"], bundle["norm_known"], bundle["known_stems"])
        kita = next(t for t in tokenize("公園に来た。") if t.surface == "来")
        self.assertIn(kita, ks)

    def test_mined_card_is_learning(self):
        lc.record_mined_cards(self.conn, "e1", [
            {"lemma": "設計", "sentence": "この設計は美しい。", "anki_guid": "g1",
             "anki_note_id": 111}])
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='設計'").fetchone()["status"], "learning")

    def test_resent_snapshot_does_not_stack_evidence(self):
        # the phone syncs live: every batch carries the episode's whole mark
        # set, so 犬=k arrives again with each later change
        lc.apply_taps(self.conn, {"episode_id": "e1", "batch_id": "s1",
                                  "taps": [["犬", "k"]]}, watched=False)
        r2 = lc.apply_taps(self.conn, {"episode_id": "e1", "batch_id": "s2",
                                       "taps": [["犬", "k"], ["猫", "h"]]},
                           watched=False)
        self.assertFalse(r2["duplicate"])
        self.assertEqual(r2["applied"], 0)      # 犬 already on record
        self.assertEqual(r2["interest"], 1)     # 猫 is new
        rows = self.conn.execute(
            "SELECT lemma, source, COUNT(*) AS n FROM evidence "
            "GROUP BY lemma, source").fetchall()
        self.assertEqual({(r["lemma"], r["source"], r["n"]) for r in rows},
                         {("犬", "tap_known", 1), ("猫", "tap_interest", 1)})
        # a different episode is a fresh claim
        lc.apply_taps(self.conn, {"episode_id": "e2", "batch_id": "s3",
                                  "taps": [["犬", "k"]]}, watched=False)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE lemma='犬'").fetchone()[0], 2)

    def test_tap_batch_idempotent(self):
        payload = {"episode_id": None, "batch_id": "batch-x", "taps": [["犬", "k"]]}
        r1 = lc.apply_taps(self.conn, payload)
        r2 = lc.apply_taps(self.conn, payload)
        self.assertEqual(r1["applied"], 1)
        self.assertTrue(r2["duplicate"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence").fetchone()[0], 1)

    def test_lookup_on_a_blue_word_is_not_yet(self):
        # A popup open is one zero-weight lookup row per word per episode,
        # replaced (not stacked) by every re-sent batch. On a plain / green /
        # ★ word it changes nothing. On a BLUE word with no mark in the batch
        # it is the "not yet" answer (2026-10-03): one confirm_defer per word
        # per episode, snapshot aboard, and the word must re-earn the bar.
        self._expose_watched("窓", 6)
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT confirm_candidate FROM lemmas WHERE lemma='窓'").fetchone()[0], 1)
        r = lc.apply_taps(self.conn, {"episode_id": "ep0", "batch_id": "l1", "taps": [],
                                      "lookups": [["窓", 2, {"confirm": 2}, "", {"on": 2}],
                                                  ["鍵", 1, {"none": 1}],
                                                  ["気を付ける", 1, {"interest": 1}, "phrase"],
                                                  ["bad", 0, {}], ["", 3, {}]]},
                          watched=False)
        self.assertEqual((r["lookups"], r["lookup_defers"]), (3, 1))
        r = lc.apply_taps(self.conn, {"episode_id": "ep0", "batch_id": "l2", "taps": [],
                                      "lookups": [["窓", 3, {"confirm": 2, "known": 1}]]},
                          watched=False)
        self.assertEqual((r["lookups"], r["lookup_defers"]), (1, 0))  # replaced, one defer
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE source='lookup' AND lemma='窓'").fetchone()[0], 1)
        defer = self.conn.execute(
            "SELECT episode_id, context FROM evidence WHERE source='confirm_defer' AND lemma='窓'"
        ).fetchall()
        self.assertEqual(len(defer), 1)
        ctx = json.loads(defer[0]["context"])
        self.assertEqual((defer[0]["episode_id"], ctx["list"], ctx["mode"], ctx["from"]),
                         ("ep0", "confirm", "on", "lookup"))
        self.assertEqual(ctx["snap"]["lookups_listed"], 2)
        lc.apply_taps(self.conn, {"episode_id": "ep9", "batch_id": "l3", "taps": [],
                                  "lookups": [["窓", 1, {"should_know": 1}]]}, watched=False)
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate, lookups, lookups_listed, kind "
            "FROM lemmas WHERE lemma='窓'").fetchone()
        # off the list until fresh exposures re-clear θ, exactly like a "not yet"
        self.assertEqual((row["status"], row["confirm_candidate"]), ("learning", 0))
        self.assertEqual((row["lookups"], row["lookups_listed"]), (4, 3))
        self.assertEqual(self.conn.execute(
            "SELECT kind, lookups FROM lemmas WHERE lemma='気を付ける'").fetchone()[:], ("phrase", 1))
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='鍵'").fetchone()[0], "unknown")
        # the label is a training row (a "no")
        self.assertEqual([lab for _, lab in lc.training_rows(self.conn)], [False])
        # then a ✓ in another episode: known; the ep0 "not yet" stands as history
        lc.apply_taps(self.conn, {"episode_id": "ep9", "batch_id": "l4",
                                  "taps": [["窓", "k", "", "confirm"]]}, watched=False)
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='窓'").fetchone()[0], "known")
        self.assertEqual(sorted(lab for _, lab in lc.training_rows(self.conn)), [False, True])
        rep = lc.query_calibration(self.conn)
        self.assertEqual(rep["lookups_before_known"], {"rare": {"4": 1}})
        self.assertEqual(rep["lookups_by_list"],
                         {"confirm": 2, "known": 1, "none": 1, "should_know": 1})  # words only
        self.assertEqual(rep["model"]["labels_by_month"], {lc.now_iso()[:7]: {"yes": 1, "no": 1}})

    def test_lookup_then_mark_in_the_same_episode(self):
        # Looked up while blue, then ✓'d in the same episode (same or a later
        # batch): the ✓ is the answer, the lookup-"not yet" is retracted.
        # ✗ / ★ in the batch: no lookup-defer; ★ on blue is a "not yet" itself.
        for w in ("窓", "扉", "壁"):
            self._expose_watched(w, 6)
        lc.promote(self.conn)
        r = lc.apply_taps(self.conn, {"episode_id": "ep0", "batch_id": "m1",
                                      "taps": [["窓", "k", "", "confirm"], ["扉", "u", "", "confirm"]],
                                      "lookups": [["窓", 1, {"confirm": 1}], ["扉", 1, {"confirm": 1}],
                                                  ["壁", 1, {"confirm": 1}]]}, watched=False)
        self.assertEqual(r["lookup_defers"], 1)  # 壁 only
        self.assertEqual({r[0] for r in self.conn.execute(
            "SELECT lemma FROM evidence WHERE source='confirm_defer'")}, {"壁"})
        # the later batch ✓'s 壁: its lookup-defer goes, the ✓ snapshot sees no defer
        lc.apply_taps(self.conn, {"episode_id": "ep0", "batch_id": "m2",
                                  "taps": [["壁", "k", "", "confirm"]],
                                  "lookups": [["壁", 1, {"confirm": 1}]]}, watched=False)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE source='confirm_defer'").fetchone()[0], 0)
        snap = json.loads(self.conn.execute(
            "SELECT context FROM evidence WHERE source='tap_known' AND lemma='壁'").fetchone()[0])
        self.assertEqual((snap["list"], snap["snap"]["defers"], snap["snap"]["lookups_listed"]),
                         ("confirm", 0, 1))
        # ★ on a blue word: tap_interest + a confirm_defer (origin interest)
        self._expose_watched("床", 6, start_idx=20)
        lc.promote(self.conn)
        r = lc.apply_taps(self.conn, {"episode_id": "ep20", "batch_id": "m3",
                                      "taps": [["床", "h", "", "confirm"]],
                                      "lookups": [["床", 1, {"confirm": 1}]]}, watched=False)
        self.assertEqual((r["interest"], r["lookup_defers"]), (1, 1))
        ctx = json.loads(self.conn.execute(
            "SELECT context FROM evidence WHERE source='confirm_defer' AND lemma='床'").fetchone()[0])
        self.assertEqual((ctx["from"], ctx["list"]), ("interest", "confirm"))
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status, confirm_candidate FROM lemmas WHERE lemma='床'").fetchone()[:],
            ("learning", 0))

    def test_backfill_lookup_defers(self):
        # Historical lookup rows on blue words get their "not yet" stamped
        # at the lookup's ts — except where the episode already holds a
        # mark on the word. Re-runnable; snapshots stamped alongside.
        for w in ("窓", "扉"):
            self._expose_watched(w, 6)
        lc.promote(self.conn)
        lc.apply_taps(self.conn, {"episode_id": "ep0", "batch_id": "b1", "taps": [],
                                  "lookups": [["窓", 2, {"confirm": 2}, "", {"kw": 2}],
                                              ["扉", 1, {"confirm": 1}]]}, watched=False)
        lc.apply_taps(self.conn, {"episode_id": "ep1", "batch_id": "b2", "taps": [],
                                  "lookups": [["窓", 1, {"none": 1}]]}, watched=False)
        # pretend the rows predate the rule: drop the live defers
        self.conn.execute("DELETE FROM evidence WHERE source='confirm_defer'")
        self.conn.execute("UPDATE evidence SET ts='2026-09-20T10:00:00+00:00' WHERE source='lookup'")
        self.conn.execute("UPDATE evidence SET ts='2026-09-01T10:00:00+00:00' WHERE source='exposure'")
        # 扉 was ✓'d in ep0 → no backfilled defer there
        self.conn.execute(
            "INSERT INTO evidence (lemma, kind, source, polarity, weight, episode_id, ts) "
            "VALUES ('扉', 'word', 'tap_known', 1, 3.0, 'ep0', '2026-09-20T10:05:00+00:00')")
        self.conn.commit()
        r = lc.backfill_lookup_defers(self.conn)
        self.assertEqual((r["lookups_on_blue"], r["defers_written"], r["skipped_marked"]),
                         (2, 1, 1))
        row = self.conn.execute(
            "SELECT episode_id, ts, context FROM evidence WHERE source='confirm_defer'").fetchone()
        ctx = json.loads(row["context"])
        self.assertEqual((row["episode_id"], row["ts"][:10], ctx["list"], ctx["mode"], ctx["from"]),
                         ("ep0", "2026-09-20", "confirm", "kw", "lookup"))
        self.assertEqual(ctx["snap"]["eps"], 6)  # stamped by backfill_snapshots
        self.assertEqual(lc.backfill_lookup_defers(self.conn)["defers_written"], 0)

    def test_claims_carry_snapshots_and_paint(self):
        # Every ✓ / ✗ / yes / not-yet stores what led up to it: the word's
        # exposure history at that moment plus what it was painted as.
        self._expose_watched("窓", 3)
        lc.apply_taps(self.conn, {"episode_id": "ep2", "batch_id": "s1", "taps": [],
                                  "lookups": [["窓", 2, {"confirm": 2}]]}, watched=False)
        lc.apply_taps(self.conn, {"episode_id": "ep2", "batch_id": "s2",
                                  "taps": [["窓", "k", "", "confirm"], ["扉", "k"]]}, watched=False)
        ctx = {r[0]: json.loads(r[1]) for r in self.conn.execute(
            "SELECT lemma, context FROM evidence WHERE source='tap_known'")}
        snap = ctx["窓"]["snap"]
        self.assertEqual(ctx["窓"]["list"], "confirm")
        self.assertEqual((snap["eps"], snap["q"], snap["q0"], snap["lookups"],
                          snap["lookups_listed"], snap["defers"]), (3, 3, 3, 2, 2, 0))
        self.assertEqual(snap["kr_mean"], 0.9)
        self.assertEqual(snap["known_set_size"], 0)  # taken before the claim landed
        self.assertIsNone(ctx["扉"]["list"])
        self.assertEqual(ctx["扉"]["snap"]["eps"], 0)  # never met: first sight
        # the prompt's answers snapshot too, tagged as coming from the queue
        self._expose_watched("鯨", 6, start_idx=10)
        lc.promote(self.conn)
        lc.defer_known_lemma(self.conn, "鯨")
        ctx = json.loads(self.conn.execute(
            "SELECT context FROM evidence WHERE source='confirm_defer'").fetchone()[0])
        self.assertEqual((ctx["list"], ctx["snap"]["eps"]), ("prompt", 6))
        # training rows: prompt answers + marks on blue words; 扉's plain ✓ is not one
        rows = lc.training_rows(self.conn)
        self.assertEqual(sorted((r[0]["eps"], r[1]) for r in rows), [(3, True), (6, False)])

    def test_backfill_snapshots_is_idempotent(self):
        self._expose_watched("窓", 2)
        self.conn.execute(
            "INSERT INTO evidence (lemma, kind, source, polarity, weight, episode_id, context, ts) "
            "VALUES ('窓', 'word', 'tap_known', 1, 3.0, 'ep1', NULL, ?)", (lc.now_iso(),))
        self.assertEqual(lc.backfill_snapshots(self.conn), {"claims": 1, "stamped": 1})
        self.assertEqual(lc.backfill_snapshots(self.conn), {"claims": 1, "stamped": 0})
        snap = json.loads(self.conn.execute(
            "SELECT context FROM evidence WHERE source='tap_known'").fetchone()[0])["snap"]
        self.assertEqual(snap["eps"], 2)

    def test_adaptive_scorer_replaces_hand_gate_once_fitted(self):
        # Below MODEL_MIN_ROWS the hand gate rules; with enough judged
        # snapshots the fitted cutoff does, and confirm_score is projected.
        import random
        rnd = random.Random(3)
        for i in range(lc.MODEL_MIN_ROWS + 5):
            kr = 0.3 + 0.7 * rnd.random()
            snap = {"rank": rnd.randint(1, 3000), "eps": 4, "q": 3, "q0": 2, "kr_mean": kr,
                    "kr_max": min(1.0, kr + 0.1), "occ": 4, "lookups": 0, "lookups_listed": 0,
                    "days_first": 10, "days_last": 1, "defers": 0, "is_verb": False,
                    "is_kana": False, "length": 2}
            yes = rnd.random() < (0.1 + 0.85 * kr)
            self.conn.execute(
                "INSERT INTO evidence (lemma, kind, source, polarity, weight, episode_id, context, ts) "
                "VALUES (?, 'word', ?, ?, 3.0, NULL, ?, ?)",
                (f"w{i}", "confirm_known" if yes else "confirm_defer", 1 if yes else 0,
                 json.dumps({"snap": snap, "list": "prompt"}), f"2026-09-10T00:00:{i % 60:02d}+00:00"))
        self.conn.commit()
        self.assertEqual(lc.fit_confirm_model(self.conn)["fitted"], True)
        model = lc.load_confirm_model(self.conn)
        self.assertIsNotNone(model["cutoff"])
        # a word met in well-understood sentences scores high, a gappy one low
        def expose(lemma, kr, start):
            for i in range(start, start + 6):
                ep, exp = _exposure_payload(f"m{i}", [lemma])
                exp[lemma]["known_ratio"] = kr
                lc.record_exposure(self.conn, ep, exp)
                lc.mark_watched(self.conn, f"m{i}")
        expose("薔薇", 0.35, 0)
        expose("光", 0.98, 10)
        lc.promote(self.conn)
        rows = {r[0]: (r[1], r[2]) for r in self.conn.execute(
            "SELECT lemma, confirm_candidate, confirm_score FROM lemmas WHERE lemma IN ('薔薇','光')")}
        self.assertLess(rows["薔薇"][1], rows["光"][1])
        # candidacy is exactly "score clears the fitted cutoff"
        for lemma in ("薔薇", "光"):
            self.assertEqual(rows[lemma][0], int(rows[lemma][1] >= model["cutoff"]), lemma)
        self.assertEqual(rows["光"][0], 1)
        self.assertTrue(lc.query_calibration(self.conn)["model"]["active"])

    def test_apply_taps_implies_mark_watched(self):
        ep, exp = _exposure_payload("epw", ["犬"])
        lc.record_exposure(self.conn, ep, exp)
        r = lc.apply_taps(self.conn, {"episode_id": "epw", "batch_id": "b9",
                                      "taps": [["犬", "k"]]})
        self.assertTrue(r["marked_watched"])  # P5 implicit path
        self.assertEqual(self.conn.execute(
            "SELECT watched FROM episodes WHERE id='epw'").fetchone()[0], 1)

    def test_lapse_poll(self):
        lc.record_mined_cards(self.conn, "e1", [
            {"lemma": "設計", "sentence": "s", "anki_guid": "g1", "anki_note_id": 42}])

        def fake_anki(action, **params):
            if action == "findCards":
                return [4242]
            if action == "cardsInfo":
                return [{"cardId": 4242, "lapses": 3}]
            raise AssertionError(action)

        r1 = lc.poll_lapses(self.conn, fake_anki)
        self.assertEqual(r1["new_lapses"], 1)
        # Second poll with the same count: no new evidence (P6 delta semantics).
        r2 = lc.poll_lapses(self.conn, fake_anki)
        self.assertEqual(r2["new_lapses"], 0)
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE source='card_lapse'").fetchone()[0]
        self.assertEqual(rows, 1)

    def test_interest_persists_until_known(self):
        # "h" writes durable tap_interest (not knowledge); it stays active
        # across episodes and is retired only when the lemma becomes known.
        lc.apply_taps(self.conn, {"episode_id": "e1", "batch_id": "bi",
                                  "taps": [["設計", "h"]]})
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE source='tap_interest'").fetchone()[0], 1)
        # not a knowledge claim: promote leaves it unknown
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='設計'").fetchone()
        self.assertNotEqual(row["status"], "known")
        self.assertIn("設計", lc.active_interest(self.conn, known=()))
        # once known, it drops out of the active set
        self.assertNotIn("設計", lc.active_interest(self.conn, known={"設計"}))

    def test_interest_graduates_to_think_you_know(self):
        # LIVE_REVIEW.md §3: a starred word whose exposures clear the bar is a
        # confirm candidate (blue) and leaves the ★ list; "not yet" clears the
        # flag and it is back.
        lc.apply_taps(self.conn, {"episode_id": "e1", "batch_id": "bg",
                                  "taps": [["設計", "h"]]})
        lc.promote(self.conn)
        self.assertIn("設計", lc.active_interest(self.conn))
        self.conn.execute("UPDATE lemmas SET confirm_candidate = 1 WHERE lemma = '設計'")
        wordlists.refresh(self.conn, ["設計"])
        self.assertNotIn("設計", lc.active_interest(self.conn))
        self.conn.execute("UPDATE lemmas SET confirm_candidate = 0 WHERE lemma = '設計'")
        wordlists.refresh(self.conn, ["設計"])
        self.assertIn("設計", lc.active_interest(self.conn))

    def test_should_know_window(self):
        # the green list: most frequent corpus lemmas by show-penetration rank,
        # skipping known / blue / ★ words, laughter + filler tokens, and the
        # Leeds fallback rows; a rolling window of n.
        self.conn.executemany(
            "INSERT OR REPLACE INTO freq (lemma, rank, source) VALUES (?, ?, ?)",
            [("食べる", 1, "show_graph"), ("ハハハ", 2, "show_graph"),
             ("う~ん", 3, "show_graph"), ("ちょっ", 4, "show_graph"),
             ("設計", 5, "show_graph"), ("犬", 6, "show_graph"),
             ("猫", 7, "show_graph"), ("鳥", 8, "leeds"), ("魚", 9, "show_graph")])
        lc.import_known(self.conn, ["食べる"])            # known → out
        lc.apply_taps(self.conn, {"episode_id": "e1", "batch_id": "bs",
                                  "taps": [["設計", "h"]]})  # ★ → out
        lc.promote(self.conn)
        self.conn.execute("INSERT OR REPLACE INTO lemmas (lemma, pos, updated_at) "
                          "VALUES ('ハハハ', '感動詞', 'now')")  # interjection → out
        self.conn.execute("INSERT OR REPLACE INTO lemmas (lemma, kind, status, confirm_candidate, "
                          "updated_at) VALUES ('犬', 'word', 'learning', 1, 'now')")  # blue → out
        self.assertEqual(lc.should_know(self.conn, 5), ["猫", "魚"])
        self.assertEqual(lc.should_know(self.conn, 1), ["猫"])

    def test_query_word_list_rows(self):
        # review rows for an arbitrary ordered lemma list: ledger fields when
        # the word has been met, corpus rank + tokenizer reading when it hasn't
        self.conn.execute(
            "INSERT OR REPLACE INTO freq (lemma, rank, source) VALUES ('通す', 3, 'show_graph')")
        ep = {"id": "e1", "title": "Ep 1", "source": "t", "kind": "local"}
        lc.record_exposure(self.conn, ep, {"設計": {"sentence_idx": 0, "known_ratio": 1.0,
                                                   "other_unknown_count": 0}})
        lc.mark_watched(self.conn, "e1")
        lc.promote(self.conn)
        rows = lc.query_word_list(self.conn, ["通す", "設計"])
        self.assertEqual([r["lemma"] for r in rows], ["通す", "設計"])  # caller's order
        untouched, met = rows
        self.assertEqual(untouched["freq_rank"], 3)
        self.assertEqual(untouched["exposure_count"], 0)
        self.assertEqual(untouched["episodes"], [])
        self.assertEqual(untouched["reading_segs"], [["通", "とお"], ["す", None]])
        self.assertEqual(untouched["reading"], "とおす")
        self.assertEqual(met["exposure_count"], 1)
        self.assertEqual(met["episodes"], ["Ep 1"])
        self.assertEqual(lc.query_word_list(self.conn, []), [])

    def test_deleted_card_reopens_for_remine(self):
        # A minted card the user later deletes in Anki: poll_lapses can't find
        # the note → stamps deleted_at, and the lemma leaves the live-card set.
        lc.record_mined_cards(self.conn, "e1", [
            {"lemma": "設計", "sentence": "s", "anki_guid": "g1", "anki_note_id": 99}])
        r = lc.poll_lapses(self.conn, lambda action, **p: [])  # findCards → gone
        self.assertEqual(r["deleted"], 1)
        self.assertIsNotNone(self.conn.execute(
            "SELECT deleted_at FROM cards WHERE anki_note_id=99").fetchone()[0])
        # live-card guard (what coverage uses) no longer contains the lemma
        live = {row[0] for row in self.conn.execute(
            "SELECT lemma FROM cards WHERE deleted_at IS NULL")}
        self.assertNotIn("設計", live)

    def test_card_lapse_demotes(self):
        # Diagram: known → learning via card_lapse (fresh negative).
        self._expose_watched("勝負", 6)
        lc.confirm_known_lemma(self.conn, "勝負")  # exposures now only surface; confirm makes it known
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='勝負'").fetchone()["status"], "known")
        time.sleep(1.1)
        lc.record_mined_cards(self.conn, "ep0", [
            {"lemma": "勝負", "sentence": "s", "anki_guid": "g", "anki_note_id": 7}])
        time.sleep(1.1)

        def fake_anki(action, **params):
            return [700] if action == "findCards" else [{"lapses": 1}]

        lc.poll_lapses(self.conn, fake_anki)
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='勝負'").fetchone()["status"], "learning")

    def test_query_unwatched(self):
        ep, exp = _exposure_payload("eq", ["犬", "猫"])
        lc.record_exposure(self.conn, ep, exp)
        unwatched = lc.query_unwatched(self.conn)
        self.assertEqual(len(unwatched), 1)
        self.assertEqual(unwatched[0]["inert_exposures"], 2)
        lc.mark_watched(self.conn, "eq")
        self.assertEqual(lc.query_unwatched(self.conn), [])

    def test_query_why(self):
        ep, exp = _exposure_payload("e1", ["犬"])
        lc.record_exposure(self.conn, ep, exp)
        lc.promote(self.conn)
        why = lc.query_why(self.conn, "犬")
        self.assertEqual(why["lemma"]["status"], "unknown")
        self.assertEqual(len(why["evidence"]), 1)
        self.assertEqual(why["evidence"][0]["source"], "exposure")

    # --- taste metadata (DESIGN.md — Taste metadata) --------------------------

    def _episode(self, episode_id="er", lemma="犬"):
        ep, exp = _exposure_payload(episode_id, [lemma])
        lc.record_exposure(self.conn, ep, exp)

    def test_taste_events_table(self):
        tables = {r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("taste_events", tables)

    def test_record_rating_with_tags(self):
        self._episode()
        r = lc.record_rating(self.conn, "er", 4, ["fascinating", "loved_format"])
        self.assertEqual(r["rating"], 4)
        self.assertEqual(r["tags"], ["fascinating", "loved_format"])
        v = lc.query_enjoyment(self.conn, "er")
        self.assertEqual(v["rating"], 4)
        self.assertEqual(set(v["tags"]), {"fascinating", "loved_format"})
        self.assertTrue(v["taste_valid"])
        self.assertEqual(v["adjusted_enjoyment"], 4)

    def test_over_my_head_censors_taste_label(self):
        # A difficulty-driven low star is not a taste-low: excluded from the
        # taste manifold (taste_valid=False, adjusted_enjoyment=None).
        self._episode()
        lc.record_rating(self.conn, "er", 2, ["over_my_head"])
        v = lc.query_enjoyment(self.conn, "er")
        self.assertEqual(v["rating"], 2)
        self.assertFalse(v["taste_valid"])
        self.assertIsNone(v["adjusted_enjoyment"])
        # Still a rated episode in the dataset, just flagged.
        rated = lc.query_ratings(self.conn)
        self.assertEqual(rated[0]["id"], "er")
        self.assertFalse(rated[0]["taste_valid"])

    def test_series_rating_thumbs_append_only(self):
        # A box set is rated as a whole (series_taste): thumbs in {-2,-1,1,2},
        # append-only, latest wins, clear reads as None, replays dedupe.
        self._episode()
        lc.update_episode_meta(self.conn, "er", columns={"series": "hotspot", "ep_no": 1})
        with self.assertRaises(KeyError):
            lc.record_series_rating(self.conn, "nope", 1)
        for bad in (0, 3, -3, True, "1"):
            with self.assertRaises(ValueError):
                lc.record_series_rating(self.conn, "hotspot", bad)
        r = lc.record_series_rating(self.conn, "hotspot", 1, review_id="rv1")
        self.assertEqual(r["rating"], 1)
        self.assertEqual(lc.query_series_ratings(self.conn, "hotspot")["rating"], 1)
        lc.record_series_rating(self.conn, "hotspot", 2)
        self.assertEqual(lc.query_series_ratings(self.conn)["hotspot"]["rating"], 2)
        # replayed review_id is a no-op — the 👍👍 stands
        dup = lc.record_series_rating(self.conn, "hotspot", 1, review_id="rv1")
        self.assertTrue(dup["duplicate"])
        self.assertEqual(lc.query_series_ratings(self.conn, "hotspot")["rating"], 2)
        lc.record_series_rating(self.conn, "hotspot", -2)
        lc.record_series_rating(self.conn, "hotspot", None)
        self.assertIsNone(lc.query_series_ratings(self.conn, "hotspot")["rating"])
        self.assertIsNone(lc.query_series_ratings(self.conn, "other"))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM series_taste").fetchone()[0], 4)

    def test_rerate_appends_batch_and_latest_wins(self):
        # Append-only: re-rating keeps history (drift), verdict takes the latest.
        self._episode()
        lc.record_rating(self.conn, "er", 4, ["fascinating"])
        lc.record_rating(self.conn, "er", 2, ["didnt_grab"])
        v = lc.query_enjoyment(self.conn, "er")
        self.assertEqual(v["rating"], 2)
        self.assertEqual(v["tags"], ["didnt_grab"])
        rating_rows = self.conn.execute(
            "SELECT COUNT(*) FROM taste_events WHERE episode_id='er' AND kind='rating'"
        ).fetchone()[0]
        self.assertEqual(rating_rows, 2)  # both batches preserved

    def test_clear_rating_appends_clear_event(self):
        self._episode()
        lc.record_rating(self.conn, "er", 3, ["fascinating"])
        lc.record_rating(self.conn, "er", None)  # clear
        v = lc.query_enjoyment(self.conn, "er")
        self.assertIsNone(v["rating"])
        self.assertEqual(lc.query_ratings(self.conn), [])
        # the 'clear' is itself a logged event, not an erasure
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM taste_events WHERE kind='rating' AND episode_id='er'"
        ).fetchone()[0], 2)

    def test_rating_client_review_id_dedupes_replay(self):
        # Offline outbox replay: the same client review_id must not append a
        # second review batch (flaky-connection re-flush safety).
        self._episode()
        r1 = lc.record_rating(self.conn, "er", 4, ["fascinating"],
                              review_id="client123")
        self.assertEqual(r1["review_id"], "client123")
        self.assertNotIn("duplicate", r1)
        r2 = lc.record_rating(self.conn, "er", 4, ["fascinating"],
                              review_id="client123")
        self.assertTrue(r2["duplicate"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM taste_events WHERE episode_id='er'"
        ).fetchone()[0], 2)  # one rating + one tag row, not four
        # a different review_id is a genuine re-rate and appends as before
        lc.record_rating(self.conn, "er", 2, review_id="client456")
        self.assertEqual(lc.query_enjoyment(self.conn, "er")["rating"], 2)

    def test_rating_rejects_unknown_tag(self):
        self._episode()
        with self.assertRaises(ValueError):
            lc.record_rating(self.conn, "er", 3, ["bogus_tag"])
        with self.assertRaises(KeyError):
            lc.record_rating(self.conn, "nope", 3, ["fascinating"])

    def test_update_episode_meta_columns_and_json_merge(self):
        lc.update_episode_meta(self.conn, "ep1",
                               columns={"channel": "Ch", "duration": 610.0,
                                        "not_a_column": "x"},
                               metadata={"view_count": 999, "tags": ["a"]})
        # a later writer merges into metadata without clobbering earlier keys
        lc.update_episode_meta(self.conn, "ep1",
                               columns={"coverage_pct": 0.82},
                               metadata={"topics": ["history"]})
        row = self.conn.execute(
            "SELECT channel, duration, coverage_pct, metadata FROM episodes "
            "WHERE id='ep1'").fetchone()
        self.assertEqual(row["channel"], "Ch")
        self.assertEqual(row["duration"], 610.0)
        self.assertEqual(row["coverage_pct"], 0.82)
        meta = json.loads(row["metadata"])
        self.assertEqual(meta, {"view_count": 999, "tags": ["a"],
                                "topics": ["history"]})
        # unknown column silently ignored (callers may pass a superset)
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(episodes)")}
        self.assertNotIn("not_a_column", cols)

    def test_record_exposure_persists_provenance(self):
        episode = {"id": "yt_x", "title": "t", "source": "u", "kind": "youtube",
                   "channel": "散歩", "channel_id": "UC1", "duration": 610.0,
                   "upload_date": "20250101", "view_count": 42,
                   "description": "d", "tags": ["walk", "asmr"]}
        lc.record_exposure(self.conn, episode,
                           {"犬": {"sentence_idx": 0, "known_ratio": 0.9,
                                   "other_unknown_count": 0}})
        row = self.conn.execute(
            "SELECT channel, channel_id, duration, upload_date, metadata "
            "FROM episodes WHERE id='yt_x'").fetchone()
        self.assertEqual(row["channel"], "散歩")
        self.assertEqual(row["duration"], 610.0)
        self.assertEqual(row["upload_date"], "20250101")
        meta = json.loads(row["metadata"])
        self.assertEqual(meta["view_count"], 42)
        self.assertEqual(meta["tags"], ["walk", "asmr"])
        self.assertEqual(meta["description"], "d")

    def test_record_curation(self):
        self._episode("epc")
        lc.record_curation(self.conn, "epc", {
            "synopsis": "ignored here", "genre": "explainer",
            "format": "ゆっくり解説", "topics": ["history", "folklore"],
            "difficulty_felt": 3})
        row = self.conn.execute(
            "SELECT genre, format, difficulty_felt, metadata FROM episodes "
            "WHERE id='epc'").fetchone()
        self.assertEqual(row["genre"], "explainer")
        self.assertEqual(row["format"], "ゆっくり解説")
        self.assertEqual(row["difficulty_felt"], 3)
        self.assertEqual(json.loads(row["metadata"])["topics"],
                         ["history", "folklore"])

    def test_purge_retains_rated_keeps_taste_events(self):
        self._episode("er")
        lc.record_rating(self.conn, "er", 4, ["fascinating"])
        res = lc.purge_episode(self.conn, "er")
        self.assertTrue(res["rating_retained"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM episodes WHERE id='er'").fetchone()[0], 1)
        self.assertGreater(self.conn.execute(
            "SELECT COUNT(*) FROM taste_events WHERE episode_id='er'").fetchone()[0], 0)

    def test_purge_unrated_drops_taste_events(self):
        self._episode("eu", "猫")
        lc.record_rating(self.conn, "eu", 3)
        lc.record_rating(self.conn, "eu", None)  # cleared → no taste to keep
        res = lc.purge_episode(self.conn, "eu")
        self.assertFalse(res["rating_retained"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM episodes WHERE id='eu'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM taste_events WHERE episode_id='eu'").fetchone()[0], 0)

    # --- post-watch survey (SURVEY.md) ---------------------------------------

    def test_survey_axes_round_trip(self):
        self._episode()
        r = lc.record_rating(self.conn, "er", 4, ["fascinating"],
                             axes={"topic_pull": 5, "presenter": 5,
                                   "audio_fidelity": 4, "speech_clarity": 3,
                                   "difficulty": 3},
                             note="calm explainer")
        self.assertEqual(r["axes"]["topic_pull"], 5)
        v = lc.query_enjoyment(self.conn, "er")
        self.assertEqual(v["axes"]["speech_clarity"], 3)
        self.assertEqual(v["note"], "calm explainer")
        self.assertTrue(v["taste_valid"])
        # comfortable difficulty → every axis valid
        self.assertTrue(all(v["axis_valid"].values()))

    def test_difficulty_5_censors_per_axis_not_whole_review(self):
        # The manzai case: understood nothing (difficulty 5) but loved the act.
        self._episode()
        lc.record_rating(self.conn, "er", 4,
                         axes={"topic_pull": 2, "presenter": 5,
                               "audio_fidelity": 5, "difficulty": 5})
        v = lc.query_enjoyment(self.conn, "er")
        self.assertFalse(v["taste_valid"])            # overall censored
        self.assertIsNone(v["adjusted_enjoyment"])
        self.assertFalse(v["axis_valid"]["topic_pull"])   # comprehension-dependent
        self.assertTrue(v["axis_valid"]["presenter"])     # SURVIVES
        self.assertTrue(v["axis_valid"]["audio_fidelity"])

    def test_difficulty_4_does_not_censor(self):
        self._episode()
        lc.record_rating(self.conn, "er", 4,
                         axes={"topic_pull": 4, "difficulty": 4})
        v = lc.query_enjoyment(self.conn, "er")
        self.assertTrue(v["taste_valid"])
        self.assertTrue(v["axis_valid"]["topic_pull"])

    def test_survey_axis_validation(self):
        self._episode()
        with self.assertRaises(ValueError):
            lc.record_rating(self.conn, "er", 4, axes={"topic_pull": 9})
        with self.assertRaises(ValueError):
            lc.record_rating(self.conn, "er", 4, axes={"bogus": 3})
        with self.assertRaises(ValueError):
            lc.record_rating(self.conn, "er", 4, follow="subscribe")

    def test_follow_persists_through_rating_clear(self):
        # Follow is a channel intent, not a video verdict — a clear keeps it.
        lc.update_episode_meta(self.conn, "er",
                               columns={"channel": "Guy", "channel_id": "UCg"})
        lc.record_rating(self.conn, "er", 3, follow="more")
        self.assertEqual(self.conn.execute(
            "SELECT follow_state FROM channels WHERE channel_id='UCg'").fetchone()[0],
            "more")
        lc.record_rating(self.conn, "er", None)  # clear the star
        v = lc.query_enjoyment(self.conn, "er")
        self.assertIsNone(v["rating"])
        self.assertEqual(v["follow"], "more")

    def test_set_follow_block_and_direct(self):
        lc.update_episode_meta(self.conn, "er",
                               columns={"channel": "TTS", "channel_id": "UCt"})
        lc.set_follow(self.conn, "UCt", "TTS", "block")
        self.assertEqual(self.conn.execute(
            "SELECT follow_state FROM channels WHERE channel_id='UCt'").fetchone()[0],
            "block")
        # no channel_id → no-op, no crash
        self.assertFalse(lc.set_follow(self.conn, None, "x", "more")["stored"])

    def test_presenter_profile_round_trip(self):
        prof = {"characterization": "Calm solo explainer.", "cast": "single",
                "energy": 2, "provenance": {"observations": 3}}
        lc.set_presenter_profile(self.conn, "UCg", "Guy", prof)
        got = lc.get_presenter_profile(self.conn, "UCg")
        self.assertEqual(got["characterization"], "Calm solo explainer.")
        self.assertEqual(got["provenance"]["observations"], 3)
        self.assertTrue(got["provenance"]["updated_at"])  # stamped on write
        self.assertIsNone(lc.get_presenter_profile(self.conn, "UCnone"))

    def test_presenter_profile_concurrent_writers_are_merged_not_clobbered(self):
        """Regression (Angel Cop, 2026-09-05): six parallel curate agents each
        read the profile, merged their episode, and wrote back — last writer
        won and the stored profile ended at 5 of 6 episodes. presenter-set now
        reconciles against what is stored NOW."""
        a = {"characterization": "Ensemble cop drama, ep4 view.",
             "measured": {"notes": "Ep04: 223 sentences."},
             "provenance": {"observations": 1, "episodes": ["e04"]}}
        lc.set_presenter_profile(self.conn, "series:x", "X", a)
        # sibling B read the profile BEFORE A wrote (sees nothing), writes its own
        b = {"characterization": "Ensemble cop drama, ep1 view.",
             "measured": {"notes": "Ep01: 335 sentences."},
             "provenance": {"observations": 1}}
        r = lc.set_presenter_profile(self.conn, "series:x", "X", b, episode_id="e01")
        self.assertTrue(r["stale_merge"])
        self.assertEqual(r["folded_episodes"], ["e04"])
        self.assertEqual(r["observations"], 2)
        got = lc.get_presenter_profile(self.conn, "series:x")
        self.assertEqual(sorted(got["provenance"]["episodes"]), ["e01", "e04"])
        self.assertEqual(got["characterization"], "Ensemble cop drama, ep1 view.")
        folded = got["provenance"]["folded"]
        self.assertEqual(len(folded), 1)
        self.assertEqual(folded[0]["episodes"], ["e04"])
        self.assertEqual(folded[0]["measured"]["notes"], "Ep04: 223 sentences.")
        # a proper merge (read after both writes) that names all episodes and
        # drops the folded backlog is stored as-is
        c = {"characterization": "Ensemble cop drama, eps 1+4+6.",
             "provenance": {"observations": 3, "episodes": ["e01", "e04", "e06"]}}
        r = lc.set_presenter_profile(self.conn, "series:x", "X", c, episode_id="e06")
        self.assertNotIn("stale_merge", r)
        got = lc.get_presenter_profile(self.conn, "series:x")
        self.assertNotIn("folded", got["provenance"])
        self.assertEqual(got["provenance"]["observations"], 3)
        # legacy profile with no episode list: a stale count is bumped past the stored one
        lc.set_presenter_profile(self.conn, "UClegacy", "L", {"provenance": {"observations": 3}})
        r = lc.set_presenter_profile(self.conn, "UClegacy", "L", {"provenance": {"observations": 2}})
        self.assertTrue(r["stale_merge"])
        self.assertEqual(r["observations"], 4)


# --- phrases & grammar (GRAMMAR.md — one ledger, three item kinds) -------------

MINI_JMDICT = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE JMdict [
<!ENTITY exp "expressions (phrases, clauses, etc.)">
<!ENTITY n "noun (common) (futsuumeishi)">
]>
<JMdict>
<entry>
<ent_seq>1</ent_seq>
<k_ele><keb>気を付ける</keb><ke_pri>ichi1</ke_pri></k_ele>
<r_ele><reb>きをつける</reb></r_ele>
<sense><pos>&exp;</pos><gloss>to be careful</gloss><gloss>to pay attention</gloss></sense>
</entry>
<entry>
<ent_seq>2</ent_seq>
<k_ele><keb>犬</keb></k_ele>
<r_ele><reb>いぬ</reb></r_ele>
<sense><pos>&n;</pos><gloss>dog</gloss></sense>
</entry>
</JMdict>
"""


class JournalReviewTest(unittest.TestCase):
    """/journal: an entry is unreviewed until a review is stamped at its
    current text; editing the entry afterwards makes it unreviewed again."""

    def setUp(self):
        self.conn = lc.open_db(":memory:")
        self.e = {"id": "j1", "text": "今日は雨。", "created_at": "2026-10-11T09:00:00Z",
                  "updated_at": "2026-10-11T09:00:00Z"}
        lc.record_journal_entry(self.conn, self.e)

    def test_review_marks_entry_for_good(self):
        self.assertEqual([e["id"] for e in lc.query_journal(self.conn, unreviewed=True)], ["j1"])
        row = lc.record_journal_review(self.conn, "j1", {"text": "今日雨だね。", "notes": "- は→ nothing"})
        self.assertEqual(row["review_text"], "今日雨だね。")
        self.assertEqual(row["reviewed_text"], "今日は雨。")
        self.assertTrue(row["reviewed_at"])
        self.assertEqual(lc.query_journal(self.conn, unreviewed=True), [])
        # the review rides along in the plain listing (the phone shows it)
        self.assertEqual(lc.query_journal(self.conn)[0]["review_notes"], "- は→ nothing")
        # the user's rewrite after reading it does NOT bring the entry back:
        # one review per entry, ever (user rule 2026-10-11)
        lc.record_journal_entry(self.conn, {**self.e, "text": "今日雨だね。寒い。",
                                            "updated_at": "2026-10-11T09:06:00Z"})
        self.assertEqual(lc.query_journal(self.conn, unreviewed=True), [])
        row = lc.query_journal(self.conn)[0]
        self.assertEqual((row["text"], row["reviewed_text"], row["review_text"]),
                         ("今日雨だね。寒い。", "今日は雨。", "今日雨だね。"))
        # an explicit redo replaces the review and re-stamps the draft
        row = lc.record_journal_review(self.conn, "j1", {"text": "今日雨で寒い。", "notes": ""})
        self.assertEqual(row["reviewed_text"], "今日雨だね。寒い。")
        # a new entry is the only thing on the list
        lc.record_journal_entry(self.conn, {**self.e, "id": "j2", "created_at": "2026-10-12T09:00:00Z"})
        self.assertEqual([e["id"] for e in lc.query_journal(self.conn, unreviewed=True)], ["j2"])

    def test_writing_time_and_output_counts(self):
        """A Journal-tab sitting (kind write) lands like any other, shows in
        the per-day totals and as the media table's writing column with the
        journal's entry / character / reviewed counts; it credits no words."""
        r = lc.record_view_session(self.conn, {
            "id": "w1", "episode_id": "journal", "title": "Journal", "kind": "write",
            "day": "2026-10-11", "start": "2026-10-11T09:00:00Z", "secs": 900})
        self.assertEqual(r, {"id": "w1", "duplicate": False})
        self.assertEqual(lc.query_view_totals(self.conn),
                         [{"day": "2026-10-11", "watch": 0.0, "listen": 0.0, "read": 0.0,
                           "write": 900.0, "game": 0.0}])
        lc.record_journal_entry(self.conn, {
            "id": "j2", "text": "二つ目　の 日記\nです", "created_at": "2026-10-11T10:00:00Z",
            "updated_at": "2026-10-11T10:00:00Z"})
        lc.record_journal_review(self.conn, "j1", {"text": "今日雨だね。", "notes": ""})
        m = lc.query_media(self.conn)["media"]
        self.assertEqual(set(m), {"watch", "read", "listen", "write", "game"})
        w = m["write"]
        self.assertEqual((w["sittings"], w["hours"], w["app_hours"]), (1, 0.2, 0.2))
        self.assertEqual((w["entries"], w["chars_written"], w["reviewed"]), (2, 5 + 8, 1))
        self.assertEqual((w["words_seen"], w["words_per_hour"]), (0, None))
        with self.assertRaises(ValueError):
            lc.record_view_session(self.conn, {
                "id": "w2", "episode_id": "journal", "kind": "speak", "day": "2026-10-11",
                "start": "2026-10-11T09:00:00Z", "secs": 1})

    def test_review_validation(self):
        with self.assertRaises(ValueError):
            lc.record_journal_review(self.conn, "nope", {"text": "x", "notes": ""})
        with self.assertRaises(ValueError):
            lc.record_journal_review(self.conn, "j1", {"text": "", "notes": ""})
        with self.assertRaises(ValueError):
            lc.record_journal_review(self.conn, "j1", {"text": "x", "notes": 3})

    def test_migration_adds_review_columns(self):
        # a db whose journal table predates the review columns (the live
        # ledger of 2026-10-10): open_db must bolt them on
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE journal (id TEXT PRIMARY KEY, text TEXT NOT NULL, "
                     "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, received_at TEXT NOT NULL)")
        conn.row_factory = sqlite3.Row
        conn.executescript(lc.SCHEMA_PATH.read_text(encoding="utf-8"))
        lc._migrate(conn)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(journal)")}
        self.assertTrue({"review_text", "review_notes", "reviewed_at", "reviewed_text"} <= cols)


class PhraseGrammarTest(unittest.TestCase):
    def setUp(self):
        import io
        import sqlite3
        from tools import jmdict
        self.conn = lc.open_db(":memory:")
        self.jconn = sqlite3.connect(":memory:")
        jmdict.build_db(self.jconn,
                        jmdict.parse_entries(io.BytesIO(MINI_JMDICT.encode())))

    def _stage1(self, episode_id):
        # In the real pipeline Stage 1 (record_exposure) creates the episode
        # row with a title before curate ever runs — mirror that.
        ep, exp = _exposure_payload(episode_id, ["公園"])
        lc.record_exposure(self.conn, ep, exp)

    def _curate_phrase(self, episode_id, classification="comprehensible",
                       canonical="気を付ける", jconn="default"):
        self._stage1(episode_id)
        curation = {"phrases": [{"sentence_idx": 0, "surface": "気を付けて",
                                 "canonical": canonical,
                                 "classification": classification}]}
        return lc.record_curate_items(
            self.conn, episode_id, curation,
            jmdict_conn=self.jconn if jconn == "default" else jconn)

    def _curate_grammar(self, episode_id, pattern="〜てしまう",
                        classification="comprehensible", **extra):
        self._stage1(episode_id)
        curation = {"grammar": [{"sentence_idx": 0, "pattern": pattern,
                                 "classification": classification, **extra}]}
        return lc.record_curate_items(self.conn, episode_id, curation)

    # --- phrases (Phase 1 acceptance) --------------------------------------

    def test_is_headword(self):
        from tools import jmdict
        self.assertTrue(jmdict.is_headword(self.jconn, "気を付ける"))
        self.assertTrue(jmdict.is_headword(self.jconn, "きをつける"))
        self.assertFalse(jmdict.is_headword(self.jconn, "存在しない語"))

    def test_phrase_validation_rules(self):
        # not a JMdict headword → rejected, never key-minted
        r = self._curate_phrase("p0", canonical="変な組み合わせ")
        self.assertEqual(r["phrases"]["recorded"], 0)
        self.assertEqual(r["phrases"]["rejected"][0]["reason"],
                         "not_a_jmdict_headword")
        # a single-token headword is a word, not a phrase (the canonical-form
        # rule: 犬 is a headword but tokenizes to one unit)
        r = self._curate_phrase("p0", canonical="犬")
        self.assertEqual(r["phrases"]["rejected"][0]["reason"], "single_token")
        # no jmdict.db → validation can't run → reject, don't guess
        r = self._curate_phrase("p0", jconn=None)
        self.assertEqual(r["phrases"]["rejected"][0]["reason"],
                         "jmdict_unavailable")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM lemmas WHERE kind='phrase'").fetchone()[0], 0)

    def test_glossed_non_jmdict_phrase_is_tracked(self):
        # an idiom JMdict lacks is tracked once the curate pass glosses it —
        # the gloss is the deliberate act that mints the key (the same gap-
        # filling `defs` does for words); the row keeps the curate reading
        self._stage1("p0")
        r = lc.record_curate_items(self.conn, "p0", {"phrases": [
            {"sentence_idx": 0, "surface": "背中を追いかけて",
             "canonical": "背中を追いかける", "classification": "comprehensible",
             "gloss": "follow in someone's footsteps", "reading": "せなかをおいかける"},
            {"sentence_idx": 0, "surface": "犬", "canonical": "犬",
             "gloss": "still a single token"},
        ]}, jmdict_conn=self.jconn)
        self.assertEqual(r["phrases"]["recorded"], 1)
        self.assertEqual([x["reason"] for x in r["phrases"]["rejected"]],
                         ["single_token"])
        row = self.conn.execute(
            "SELECT kind, reading, pos FROM lemmas WHERE lemma='背中を追いかける'").fetchone()
        self.assertEqual((row["kind"], row["reading"], row["pos"]),
                         ("phrase", "せなかをおいかける", "expression"))
        # the glossless reject says how to fix it
        r = self._curate_phrase("p0", canonical="変な組み合わせ")
        self.assertIn("gloss", r["phrases"]["rejected"][0]["hint"])

    def test_phrase_recorded_with_jmdict_reading(self):
        r = self._curate_phrase("p1")
        self.assertEqual(r["phrases"]["recorded"], 1)
        row = self.conn.execute(
            "SELECT kind, reading, pos FROM lemmas WHERE lemma='気を付ける'").fetchone()
        self.assertEqual(row["kind"], "phrase")
        self.assertEqual(row["reading"], "きをつける")
        self.assertEqual(row["pos"], "expression")
        # idempotent re-run (P4, kind-aware index)
        r2 = self._curate_phrase("p1")
        self.assertEqual(r2["phrases"]["recorded"], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE kind='phrase'").fetchone()[0], 1)

    def test_phrase_exposure_confirm_known_flow(self):
        # phrases carry no corpus rank → rare-word bar (θ=6, spread 4)
        for i in range(6):
            self._curate_phrase(f"pe{i}")
            lc.mark_watched(self.conn, f"pe{i}")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate, exposure_count FROM lemmas "
            "WHERE lemma='気を付ける'").fetchone()
        self.assertEqual(row["status"], "learning")  # never auto-known
        self.assertEqual(row["confirm_candidate"], 1)
        self.assertEqual(row["exposure_count"], 6)

        queue = lc.query_confirm_queue(self.conn)
        ph = next(c for c in queue if c["kind"] == "phrase")
        self.assertEqual(ph["lemma"], "気を付ける")
        self.assertEqual(ph["reading"], "きをつける")
        self.assertTrue(ph["episodes"])  # watched-episode context

        lc.confirm_known_lemma(self.conn, "気を付ける", kind="phrase")
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM lemmas WHERE lemma='気を付ける'").fetchone()["status"],
            "known")
        # words-only headline unaffected; the phrase rides the sibling block
        summary = lc.query_summary(self.conn)
        self.assertEqual(summary["lemmas_by_status"].get("known", 0), 0)
        self.assertEqual(summary["phrases"]["by_status"]["known"], 1)

    def test_phrase_too_hard_exposures_do_not_qualify(self):
        for i in range(6):
            self._curate_phrase(f"ph{i}", classification="too_hard")
            lc.mark_watched(self.conn, f"ph{i}")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT confirm_candidate, exposure_count FROM lemmas "
            "WHERE lemma='気を付ける'").fetchone()
        self.assertEqual(row["confirm_candidate"], 0)  # activated, not qualifying
        self.assertEqual(row["exposure_count"], 6)

    def test_add_phrase_deliberate_and_purge_survival(self):
        lc.add_phrase(self.conn, "取り返しがつかない", reading="とりかえしがつかない")
        with self.assertRaises(ValueError):
            lc.add_phrase(self.conn, "犬")  # single token — never a phrase key
        # an unrelated purge must not sweep the deliberately tracked key
        ep, exp = _exposure_payload("px", ["猫"])
        lc.record_exposure(self.conn, ep, exp)
        lc.purge_episode(self.conn, "px")
        self.assertEqual(self.conn.execute(
            "SELECT kind FROM lemmas WHERE lemma='取り返しがつかない'"
        ).fetchone()["kind"], "phrase")

    # --- grammar (Phase 2 acceptance) ---------------------------------------

    SEED = [{"pattern": "〜てしまう", "level": 5, "gloss": "completion/regret"},
            {"pattern": "〜させられる", "level": 3, "gloss": "causative-passive"}]

    def test_real_taxonomy_seed_loads(self):
        # the once-authored inventory (ledger/grammar_taxonomy.json) is the
        # canonical key space — it must load clean and stay collision-free
        path = Path(__file__).resolve().parent.parent / "ledger" / "grammar_taxonomy.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(rows), 400)
        self.assertEqual(len({r["pattern"] for r in rows}), len(rows))
        # JLPT tiers are a guide only: non-JLPT rows (colloquial, dialect,
        # counters, honorific suffixes) carry level None
        self.assertTrue(all(r["level"] in (1, 2, 3, 4, 5, None) for r in rows))
        self.assertTrue(sum(1 for r in rows if r["level"] is None) >= 50)
        r = lc.seed_grammar_points(self.conn, rows)
        self.assertEqual(r["grammar_points"], len(rows))
        # every seeded row starts at the unknown baseline
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM grammar_points WHERE status != 'unknown'"
        ).fetchone()[0], 0)

    def test_grammar_seed_and_theta(self):
        r = lc.seed_grammar_points(self.conn, self.SEED)
        self.assertEqual(r["grammar_points"], 2)
        # re-seeding updates gloss/level but never promote's verdict columns
        self.conn.execute(
            "UPDATE grammar_points SET status='known' WHERE pattern='〜てしまう'")
        self.conn.commit()
        lc.seed_grammar_points(self.conn, [
            {"pattern": "〜てしまう", "level": 4, "gloss": "revised"}])
        row = self.conn.execute(
            "SELECT level, gloss, status FROM grammar_points "
            "WHERE pattern='〜てしまう'").fetchone()
        self.assertEqual((row["level"], row["gloss"], row["status"]),
                         (4, "revised", "known"))
        # θ ladder: easy tiers need little, N1 the most, unplaced = strictest
        self.assertEqual(lc.grammar_theta_for(5), (2, 2))
        self.assertEqual(lc.grammar_theta_for(1), (5, 4))
        self.assertEqual(lc.grammar_theta_for(None), lc.GRAMMAR_THETA[1])

    def test_grammar_exposure_confirm_flow(self):
        lc.seed_grammar_points(self.conn, self.SEED)
        # N5 tier: θ=2 exposures over 2 episodes — qualifying classification only
        for i in range(2):
            r = self._curate_grammar(f"g{i}",
                                     form_note="食べちゃった = 食べる+てしまう")
            self.assertEqual(r["grammar"]["recorded"], 1)
            lc.mark_watched(self.conn, f"g{i}")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate, exposure_count FROM grammar_points "
            "WHERE pattern='〜てしまう'").fetchone()
        self.assertEqual(row["status"], "learning")  # never auto-known
        self.assertEqual(row["exposure_count"], 2)
        # grammar is never think-you-know (2026-10-03): exposure counts said
        # nothing about it and it has no "no" channel to learn from
        self.assertEqual(row["confirm_candidate"], 0)
        self.assertEqual([c for c in lc.query_confirm_queue(self.conn)
                          if c["kind"] == "grammar"], [])
        for i in range(9, 20):
            self._curate_grammar(f"g{i}")
            lc.mark_watched(self.conn, f"g{i}")
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT confirm_candidate FROM grammar_points WHERE pattern='〜てしまう'"
        ).fetchone()[0], 0)
        # a "not yet" still lands as evidence, status unchanged
        lc.defer_known_lemma(self.conn, "〜てしまう", kind="grammar")
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM grammar_points WHERE pattern='〜てしまう'"
        ).fetchone()["status"], "learning")
        # confirm → known in grammar_points
        lc.confirm_known_lemma(self.conn, "〜てしまう", kind="grammar")
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM grammar_points WHERE pattern='〜てしまう'"
        ).fetchone()["status"], "known")

    def test_grammar_too_hard_exposures_do_not_qualify(self):
        lc.seed_grammar_points(self.conn, self.SEED)
        for i in range(3):
            self._curate_grammar(f"gt{i}", classification="too_hard")
            lc.mark_watched(self.conn, f"gt{i}")
        lc.promote(self.conn)
        row = self.conn.execute(
            "SELECT status, confirm_candidate, exposure_count FROM grammar_points "
            "WHERE pattern='〜てしまう'").fetchone()
        self.assertEqual(row["confirm_candidate"], 0)
        self.assertEqual(row["exposure_count"], 3)

    def test_unrecognized_pattern_goes_to_proposed(self):
        lc.seed_grammar_points(self.conn, self.SEED)
        r = self._curate_grammar("gp0", pattern="〜てまう",
                                 example="やってまうで", gloss="Kansai てしまう")
        self.assertEqual(r["grammar"]["recorded"], 0)
        self.assertEqual(r["grammar"]["proposed"], ["〜てまう"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE kind='grammar'").fetchone()[0], 0)
        # re-sighting bumps `seen`, keeps the first example
        self._curate_grammar("gp1", pattern="〜てまう")
        row = self.conn.execute(
            "SELECT seen, example FROM grammar_proposed WHERE pattern='〜てまう'"
        ).fetchone()
        self.assertEqual(row["seen"], 2)
        self.assertEqual(row["example"], "やってまうで")

        # deliberate approval moves it into the taxonomy; recording then works
        lc.approve_grammar_proposal(self.conn, "〜てまう", level=3)
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM grammar_proposed WHERE pattern='〜てまう'").fetchone())
        r = self._curate_grammar("gp2", pattern="〜てまう")
        self.assertEqual(r["grammar"]["recorded"], 1)
        with self.assertRaises(KeyError):
            lc.approve_grammar_proposal(self.conn, "〜ないやつ")

    def test_word_and_grammar_share_string_without_collision(self):
        # kind is part of the exposure key and the promote group: the same
        # string tracked as a word and a grammar pattern never merges.
        lc.seed_grammar_points(self.conn, [
            {"pattern": "ばかり", "level": 4, "gloss": "just/only"}])
        ep, exp = _exposure_payload("wc0", ["ばかり"])
        lc.record_exposure(self.conn, ep, exp)
        self._curate_grammar("wc0", pattern="ばかり")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE lemma='ばかり'").fetchone()[0], 2)
        lc.mark_watched(self.conn, "wc0")
        lc.promote(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT kind FROM lemmas WHERE lemma='ばかり'").fetchone()["kind"],
            "word")
        self.assertIsNotNone(self.conn.execute(
            "SELECT 1 FROM grammar_points WHERE pattern='ばかり'").fetchone())

    def test_summary_confirm_total_spans_kinds(self):
        lc.seed_grammar_points(self.conn, self.SEED)
        for i in range(2):
            self._curate_grammar(f"s{i}")
            self._curate_phrase(f"s{i}")
            lc.mark_watched(self.conn, f"s{i}")
        for i in range(2, 6):
            self._curate_phrase(f"s{i}")
            lc.mark_watched(self.conn, f"s{i}")
        lc.promote(self.conn)
        summary = lc.query_summary(self.conn)
        self.assertEqual(summary["phrases"]["confirm_candidates"], 1)
        self.assertEqual(summary["grammar"]["confirm_candidates"], 0)  # grammar: never blue
        # the headline total spans all kinds (the Stage-1 word 公園 also
        # crossed its bar here — 6 watched qualifying exposures)
        word_cc = self.conn.execute(
            "SELECT COUNT(*) FROM lemmas WHERE confirm_candidate=1 "
            "AND kind='word'").fetchone()[0]
        self.assertEqual(summary["confirm_candidates"], word_cc + 1)


if __name__ == "__main__":
    unittest.main()
