"""Chat tests: the agent's turn → fix + reply, the conversation file, staging
(real coverage, temp ledger), the runner's turn-taking, and the routes. The
agent is a stand-in function everywhere — no Claude Code run, no network."""

import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ledger import ledgerctl as lc
from server import chat as R
from server import jobqueue as q
from tools import chat as C
from tools._staging import episode_dir, read_json, write_json
from tests.test_server import ServerTestBase

CID = "conv0001"
EP = "chat_conv0001"


class TestParse(unittest.TestCase):
    def test_fix_and_reply(self):
        fix, reply = C.parse_reply("<fix>昨日、店に行った。</fix>\n<reply>いいね!何を買ったの?</reply>")
        self.assertEqual(fix, "昨日、店に行った。")
        self.assertEqual(reply, "いいね！何を買ったの？")  # ASCII marks after Japanese → full width

    def test_no_fix_when_the_agent_left_it_out(self):
        self.assertEqual(C.parse_reply("<reply>そうだね。</reply>"), (None, "そうだね。"))

    def test_untagged_turn_is_the_reply(self):
        self.assertEqual(C.parse_reply("そうだね。\n\n\n**犬**が好き。"), (None, "そうだね。\n\n犬が好き。"))

    def test_unclosed_reply_still_reads(self):
        self.assertEqual(C.parse_reply("<fix>犬だ。</fix><reply>猫だ。"), ("犬だ。", "猫だ。"))

    def test_kinds(self):
        self.assertEqual(q.job_kind(EP), "chat")
        self.assertTrue(q.is_text_kind(EP))
        self.assertEqual(lc.episode_medium("chat"), "read")


class TestConversation(ServerTestBase):
    def test_messages_are_idempotent_and_validated(self):
        conv, changed = C.add_user_message(self.cfg, CID, "m0000001", " I like dogs ")
        self.assertTrue(changed)
        self.assertEqual(conv["title"], "I like dogs")
        self.assertEqual([m["state"] for m in conv["messages"]], ["pending"])
        conv, changed = C.add_user_message(self.cfg, CID, "m0000001", "I like dogs")
        self.assertFalse(changed)
        self.assertEqual(len(conv["messages"]), 1)
        for bad in ("", "   "):
            with self.assertRaises(C.ChatError):
                C.add_user_message(self.cfg, CID, "m0000002", bad)
        with self.assertRaises(C.ChatError):
            C.add_user_message(self.cfg, "../etc", "m0000002", "x")
        self.assertIsNone(C.load(self.cfg, "nothere1"))

    def test_reply_is_staged_as_read_text_and_grows(self):
        C.add_user_message(self.cfg, CID, "m0000001", "I like dogs")
        conv = C.add_reply(self.cfg, CID, ["m0000001"], "犬が好き。", "犬が走る。公園へ行く。\n\n猫も行く？")
        a = conv["messages"][-1]
        self.assertEqual((a["role"], a["fix"], a["reply_to"]), ("assistant", "犬が好き。", ["m0000001"]))
        self.assertEqual([b["role"] for b in a["blocks"]], ["fix", "reply"])
        self.assertEqual(a["blocks"][0]["lines"], [[0]])
        self.assertEqual(a["blocks"][1]["lines"], [[1, 2], [], [3]])
        self.assertEqual(conv["block_count"], 2)
        self.assertEqual(conv["messages"][0]["state"], "answered")
        self.assertFalse(C.public(conv)["busy"])
        self.assertNotIn("session_id", C.public(conv))

        ep_dir = episode_dir(self.cfg, EP)
        t = read_json(ep_dir / "transcript.json")
        self.assertEqual(t["episode"]["kind"], "chat")
        self.assertEqual([s["start"] for s in t["sentences"]], [0.0, 30.0, 30.0, 30.0])
        self.assertEqual(len(read_json(ep_dir / "coverage.json")["sentences"]), 4)
        conn = lc.open_db(self.cfg["ledger_db"])
        r = conn.execute("SELECT kind, watched FROM episodes WHERE id=?", (EP,)).fetchone()
        self.assertEqual((r["kind"], r["watched"]), ("chat", 0))

        def at(lemma):
            import json
            row = conn.execute("SELECT context FROM evidence WHERE source='exposure' "
                               "AND episode_id=? AND lemma=?", (EP, lemma)).fetchone()
            return json.loads(row["context"]).get("at")
        self.assertEqual(at("犬"), [0.0, 30.0])

        # the next turn: earlier blocks stay put, and a word that comes back
        # is counted where it comes back
        C.add_user_message(self.cfg, CID, "m0000002", "猫は？")
        conv = C.add_reply(self.cfg, CID, ["m0000002"], "猫は？", "犬のほうが速い。")
        b = conv["messages"][-1]
        self.assertIsNone(b["fix"])  # the "fix" changed nothing — not shown
        self.assertEqual([(x["role"], x["index"]) for x in b["blocks"]], [("reply", 2)])
        self.assertEqual(conv["messages"][1]["blocks"], a["blocks"])
        conn = lc.open_db(self.cfg["ledger_db"])
        self.assertEqual(at("犬"), [0.0, 30.0, 60.0])
        self.assertIsNone(q.get_job(q.open_queue(Path(self.cfg["work_dir"]) / "queue.db"), EP))


class TestAbout(ServerTestBase):
    """A conversation opened from something in the app: what it keeps, and
    the note its agent is handed."""

    def stage_episode(self, episode_id, sentences, **episode):
        d = episode_dir(self.cfg, episode_id, create=True)
        write_json(d / "transcript.json", {
            "episode": {"id": episode_id, "title": "The Title", **episode},
            "sentences": [{"idx": i, "start": a, "end": b, "text": t}
                          for i, (a, b, t) in enumerate(sentences)]})
        return d

    def test_about_is_kept_from_the_first_message_only(self):
        self.stage_episode("yt_abc", [(0, 2, "犬だ。")])
        conv, _ = C.add_user_message(self.cfg, CID, "m0000001", "hi",
                                     about={"episode_id": "yt_abc", "at": "12.34", "title": "phone's"})
        self.assertEqual(conv["about"], {"episode_id": "yt_abc", "kind": "video",
                                         "title": "The Title", "at": 12.3})
        conv, _ = C.add_user_message(self.cfg, CID, "m0000002", "again",
                                     about={"episode_id": "manga_x_v01"})
        self.assertEqual(conv["about"]["episode_id"], "yt_abc")
        self.assertEqual(C.public(conv)["about"]["title"], "The Title")
        self.assertEqual(C.summaries(self.cfg)[0]["about"], "The Title")

    def test_unusable_about_is_dropped(self):
        for bad in (None, "yt_abc", {}, {"episode_id": "../../etc"}, {"episode_id": "a/b"},
                    {"episode_id": "chat_conv0002"}):
            self.assertIsNone(C.resolve_about(self.cfg, bad))
        # not on the server: the phone's title stands, a bad position is dropped
        self.assertEqual(C.resolve_about(self.cfg, {"episode_id": "yt_gone", "title": "T", "at": -4}),
                         {"episode_id": "yt_gone", "kind": "video", "title": "T"})
        self.assertEqual(C.about_context(self.cfg, None), "")
        note = C.about_context(self.cfg, {"episode_id": "yt_gone", "kind": "video", "title": "T"})
        self.assertIn("Title: T", note)
        self.assertIn("no text for it", note)

    def test_video_note_marks_where_the_user_is(self):
        d = self.stage_episode("yt_abc", [(0, 2, "一つ。"), (60, 62, "二つ。"), (120, 122, "三つ。")],
                               uploader="Chan", source="https://example.test/v")
        write_json(d / "curate.json", {"synopsis": "Counting."})
        note = C.about_context(self.cfg, C.resolve_about(self.cfg, {"episode_id": "yt_abc", "at": 61}))
        rows = note.split("\n")
        self.assertIn("Synopsis (the app's own notes, in English): Counting.", rows)
        self.assertIn("Source: https://example.test/v", rows)
        self.assertIn("Where they are: about 1:01 in (marked ▶ below)", rows)
        i = rows.index("▶ the user is here")
        self.assertEqual(rows[i - 1:i + 2], ["[0:00] 一つ。", "▶ the user is here", "[1:00] 二つ。"])
        self.assertIn("do not give away", note)
        # no position → no mark, no spoiler line
        note = C.about_context(self.cfg, C.resolve_about(self.cfg, {"episode_id": "yt_abc"}))
        self.assertNotIn("▶", note)
        self.assertNotIn("do not give away", note)

    def test_manga_note_is_by_page_and_news_is_plain(self):
        d = self.stage_episode("manga_x_v01", [(0, 0.1, "表紙"), (30, 30.1, "やあ"), (60, 60.1, "またね")])
        write_json(d / "manga.json", {"page_secs": 30.0})
        note = C.about_context(self.cfg, C.resolve_about(self.cfg, {"episode_id": "manga_x_v01", "at": 30}))
        rows = note.split("\n")
        self.assertIn("Where they are: page 2 (marked ▶ below)", rows)
        i = rows.index("▶ the user is here")
        self.assertEqual(rows[i - 2:i + 3], ["[page 1]", "表紙", "▶ the user is here", "[page 2]", "やあ"])
        d = self.stage_episode("news_20261130_x", [(0, 30, "見出し"), (30, 60, "本文。")])
        write_json(d / "news.json", {"sources": [{"url": "https://example.test/a"}]})
        note = C.about_context(self.cfg, C.resolve_about(self.cfg, {"episode_id": "news_20261130_x", "at": 30}))
        self.assertIn("Written from: https://example.test/a", note)
        self.assertIn("\n見出し\n本文。\n", note)
        self.assertNotIn("▶", note)

    def test_long_text_is_cut_around_the_position(self):
        self.stage_episode("yt_long", [(i * 10, i * 10 + 5, f"文{i:03d}" + "あ" * 20) for i in range(200)])
        about = C.resolve_about(self.cfg, {"episode_id": "yt_long", "at": 1000})
        note = C.about_context(self.cfg, about, max_chars=1000)
        self.assertIn("[… the earlier part is left out …]", note)
        self.assertIn("[… the rest is left out …]", note)
        self.assertIn("文100", note)
        self.assertIn("文090", note)
        self.assertNotIn("文000", note)
        self.assertNotIn("文199", note)
        self.assertLess(len(note), 3500)
        head = C.about_context(self.cfg, {**about, "at": None}, max_chars=1000)
        self.assertIn("文000", head)
        self.assertNotIn("[… the earlier", head)

    def test_the_note_opens_the_first_turn_only(self):
        self.stage_episode("yt_abc", [(0, 2, "犬だ。")])
        C.add_user_message(self.cfg, CID, "m0000001", "what is this?", about={"episode_id": "yt_abc"})
        sent = []

        def fake_run(cfg, sid, resume, text):
            sent.append((resume, text))
            return "<reply>犬だよ。</reply>"

        with unittest.mock.patch.object(R, "_run", fake_run):
            runner = R.ChatRunner(self.cfg)
            self.assertEqual(runner.answer(CID), 1)
            C.add_user_message(self.cfg, CID, "m0000002", "and then?")
            self.assertEqual(runner.answer(CID), 1)
        self.assertFalse(sent[0][0])
        self.assertTrue(sent[0][1].startswith("(A note from the app"))
        self.assertIn("[0:00] 犬だ。", sent[0][1])
        self.assertTrue(sent[0][1].endswith("\n\nwhat is this?"))
        self.assertEqual(sent[1], (True, "and then?"))

    def test_a_replaced_session_is_told_again(self):
        self.stage_episode("yt_abc", [(0, 2, "犬だ。")])
        C.add_user_message(self.cfg, CID, "m0000001", "one", about={"episode_id": "yt_abc"})
        C.add_reply(self.cfg, CID, ["m0000001"], None, "うん。")
        C.set_session(self.cfg, CID, C.load(self.cfg, CID)["session_id"], True)
        C.add_user_message(self.cfg, CID, "m0000002", "two")
        sent = []

        def fake_run(cfg, sid, resume, text):
            sent.append((resume, text))
            if resume:
                raise R.AgentError("No conversation found with session ID")
            return "<reply>はい。</reply>"

        with unittest.mock.patch.object(R, "_run", fake_run):
            R.run_agent(self.cfg, C.load(self.cfg, CID), "two")
        self.assertEqual(sent[0], (True, "two"))
        self.assertTrue(sent[1][1].startswith("(A note from the app"))
        self.assertIn("USER: one", sent[1][1])
        self.assertTrue(sent[1][1].endswith("two"))


class TestRunner(ServerTestBase):
    def test_turns_follow_the_conversation(self):
        seen = []

        def agent(cfg, conv, text):
            seen.append(text)
            if len(seen) == 1:  # a message lands while the agent is writing
                C.add_user_message(cfg, CID, "m0000003", "and cats")
            return f"<fix>犬が好き。</fix><reply>猫も行く。{len(seen)}</reply>"

        runner = R.ChatRunner(self.cfg, agent=agent)
        C.add_user_message(self.cfg, CID, "m0000001", "I like dogs")
        C.add_user_message(self.cfg, CID, "m0000002", "big dogs")
        self.assertEqual(runner.answer(CID), 2)
        # both waiting messages went in as one turn, the late one as the next
        self.assertEqual(seen, ["I like dogs\n\nbig dogs", "and cats"])
        conv = C.load(self.cfg, CID)
        self.assertEqual([m["role"] for m in conv["messages"]],
                         ["user", "user", "user", "assistant", "assistant"])
        self.assertEqual(conv["messages"][3]["reply_to"], ["m0000001", "m0000002"])
        self.assertFalse(C.pending(conv))
        self.assertEqual(runner.answer(CID), 0)

    def test_failed_turn_is_marked_and_can_be_resent(self):
        def broken(cfg, conv, text):
            raise R.AgentError("no agent today")

        C.add_user_message(self.cfg, CID, "m0000001", "hello")
        R.ChatRunner(self.cfg, agent=broken).answer(CID)
        m = C.load(self.cfg, CID)["messages"][0]
        self.assertEqual((m["state"], m["error"]), ("failed", "no agent today"))
        conv, changed = C.add_user_message(self.cfg, CID, "m0000001", "hello")
        self.assertTrue(changed)
        self.assertEqual(conv["messages"][0]["state"], "pending")
        R.ChatRunner(self.cfg, agent=lambda *a: "<reply>やあ。</reply>").answer(CID)
        self.assertEqual(C.load(self.cfg, CID)["messages"][0]["state"], "answered")

    def test_session_is_started_once_then_resumed(self):
        calls = []

        def fake_run(cfg, sid, resume, text):
            calls.append((sid, resume, text))
            if resume and len(calls) == 3:
                raise R.AgentError("No conversation found with session ID")
            return "<reply>はい。</reply>"

        with unittest.mock.patch.object(R, "_run", fake_run):
            runner = R.ChatRunner(self.cfg)
            for i, text in enumerate(("one", "two", "three")):
                C.add_user_message(self.cfg, CID, f"m000000{i}", text)
                runner.answer(CID)
        first = calls[0][0]
        self.assertEqual([c[:2] for c in calls[:3]], [(first, False), (first, True), (first, True)])
        # the lost session: a fresh one, told the conversation so far
        self.assertEqual(len(calls), 4)
        self.assertNotEqual(calls[3][0], first)
        self.assertFalse(calls[3][1])
        self.assertIn("USER: one", calls[3][2])
        self.assertTrue(calls[3][2].endswith("three"))
        conv = C.load(self.cfg, CID)
        self.assertEqual((conv["session_id"], conv["session_started"]), (calls[3][0], True))

    def test_command_keeps_the_agent_boxed_in(self):
        cmd = R.command(self.cfg, "sid", False)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "WebSearch,WebFetch")
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertIn("--session-id", cmd)
        cfg = {**self.cfg, "chat": {"tools": [], "model": "sonnet"}}
        cmd = R.command(cfg, "sid", True)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", cmd)
        self.assertIn("--resume", cmd)


class TestRoutes(ServerTestBase):
    def test_send_answer_read(self):
        self.assertEqual(self.client.get("/chat", headers=self.auth).json(), {"conversations": []})
        self.assertEqual(self.client.get("/chat").status_code, 401)
        self.assertEqual(self.client.get(f"/chat/{CID}", headers=self.auth).status_code, 404)

        r = self.client.post(f"/chat/{CID}/messages", headers=self.auth,
                             json={"id": "m0000001", "text": "I like dogs"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["busy"])
        self.assertEqual(self.client.post(f"/chat/{CID}/messages", headers=self.auth,
                                          json={"id": "m0000002", "text": " "}).status_code, 422)

        self.app.state.chat.agent = lambda cfg, conv, text: "<fix>犬が好き。</fix><reply>犬が走る。</reply>"
        self.app.state.chat.answer(CID)
        conv = self.client.get(f"/chat/{CID}", headers=self.auth).json()
        self.assertFalse(conv["busy"])
        self.assertEqual(conv["episode_id"], EP)
        self.assertEqual(conv["messages"][1]["fix"], "犬が好き。")
        self.assertEqual(self.client.get("/chat", headers=self.auth).json()["conversations"][0]["id"], CID)

        # the shared sidecars serve the conversation like any text kind
        t = self.client.get(f"/transcript/{EP}", headers=self.auth)
        self.assertEqual(t.status_code, 200)
        self.assertTrue(t.json()["sentences"][0]["tokens"])
        self.assertEqual(self.client.get(f"/episodes/{EP}/paint", headers=self.auth).status_code, 200)
        r = self.client.post("/taps", headers=self.auth, json={
            "episode_id": EP, "batch_id": "c1", "taps": [["犬", "k"]]})
        self.assertTrue(r.json()["page"])

        # reading time: a `read` sitting over the blocks that were on screen
        r = self.client.post("/viewtime", headers=self.auth, json={
            "id": "v1", "episode_id": EP, "kind": "read", "day": "2026-11-30",
            "start": "2026-11-30T12:00:00Z", "secs": 20, "reached": 60, "duration": 60,
            "played": [[0, 60]]})
        self.assertEqual(r.status_code, 200)
        conn = lc.open_db(self.cfg["ledger_db"])
        self.assertIn(EP, lc.load_coverage(conn))

    def test_a_conversation_about_an_episode(self):
        r = self.client.post("/chat/conv0002/messages", headers=self.auth, json={
            "id": "m0000001", "text": "これ何？", "about": {"episode_id": "yt_abc", "at": 5, "title": "T"}})
        self.assertEqual(r.json()["about"], {"episode_id": "yt_abc", "kind": "video", "title": "T", "at": 5.0})
        self.assertEqual(self.client.get("/chat", headers=self.auth).json()["conversations"][0]["about"], "T")


if __name__ == "__main__":
    unittest.main()
