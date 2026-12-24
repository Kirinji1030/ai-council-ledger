"""council/council.py の試験。本物の AI は呼ばず、同じ形で答える小さなスクリプトで代わりをする。"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("council", REPO / "council" / "council.py")
council = importlib.util.module_from_spec(spec)
spec.loader.exec_module(council)


def fake(code, answer="stdout", extra=()):
    """python を AI の代わりに呼ぶ設定。標準入力（か引数）で依頼文を受け取る"""
    return {"cmd": [sys.executable, "-c", code] + list(extra), "answer": answer}


ECHO = ("import sys; p=sys.stdin.read(); "
        "print('まとめです' if 'まとめ役：' in p else '2巡目の意見' if '2巡目：' in p else '1巡目の意見')")


class CouncilTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.tmp = pathlib.Path(self.dir.name)

    def call(self, members, topic="朝の定期実行を減らすか", *args):
        t, m, out = self.tmp / "t.md", self.tmp / "m.json", self.tmp / "out.md"
        t.write_text(topic, encoding="utf-8")
        m.write_text(json.dumps(members), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as std, contextlib.redirect_stderr(err):
            rc = council.main([str(t), "--members", str(m), "--out", str(out)] + list(args))
        return rc, out.read_text(encoding="utf-8") if out.exists() else "", std.getvalue(), err.getvalue()

    def test_two_rounds_and_summary(self):
        rc, text, _, _ = self.call({"A": fake(ECHO), "B": fake(ECHO), "C": fake(ECHO)})
        self.assertEqual(rc, 0)
        self.assertIn("まとめ役：A", text)
        self.assertIn("まとめです", text)
        self.assertEqual(text.count("2巡目の意見"), 3)
        self.assertEqual(text.count("1巡目の意見"), 3)
        self.assertNotIn("## 欠席", text)

    def test_first_round_does_not_see_others_and_second_does(self):
        self.assertNotIn("全員の1巡目", council.round1_prompt("x"))
        p = council.round2_prompt("x", {"A": "赤がよい", "B": "青がよい"})
        self.assertIn("赤がよい", p)
        self.assertIn("青がよい", p)

    def test_absent_members_are_recorded_and_rest_continue(self):
        rc, text, _, _ = self.call({
            "A": fake("import sys; sys.exit(3)"), "B": fake(ECHO), "C": fake(ECHO),
            "D": {"cmd": ["no-such-command-xyz"]}, "E": fake("pass")})
        self.assertEqual(rc, 0)
        for line in ("- A：終了コード 3", "- D：コマンド no-such-command-xyz が見つからない", "- E：答えが空"):
            self.assertIn(line, text)
        self.assertIn("まとめ役：B", text)

    def test_one_member_is_not_a_council(self):
        rc, text, _, _ = self.call({"A": fake(ECHO), "B": fake("import sys; sys.exit(1)")})
        self.assertEqual(rc, 1)
        self.assertIn("協議は成立していない", text)

    def test_timeout(self):
        rc, text, _, _ = self.call({"A": fake("import time; time.sleep(5)")}, "x", "--timeout", "1")
        self.assertEqual(rc, 1)
        self.assertIn("時間切れ（1秒）", text)

    def test_answer_with_secret_is_dropped(self):
        leak = "print('鍵は ' + 'ghp' + '_' + 'a' * 30)"
        rc, text, _, _ = self.call({"A": fake(leak), "B": fake(ECHO), "C": fake(ECHO)})
        self.assertEqual(rc, 0)
        self.assertNotIn("a" * 30, text)
        self.assertIn("- A：答えに鍵・パスワードらしい値が含まれていたので載せない", text)

    def test_topic_with_secret_or_mail_is_refused(self):
        for topic in ("連絡先は someone" + "@" + "mail.test.jp", "ghp" + "_" + "b" * 30):
            rc, text, _, err = self.call({"A": fake(ECHO)}, topic)
            self.assertEqual((rc, text), (2, ""))
            self.assertIn("相談しません", err)
            self.assertNotIn(topic, err)

    def test_topic_with_listed_word_is_refused(self):
        with mock.patch.dict(os.environ, {"BLOCK_WORDS": "架空商事"}):
            rc, _, _, err = self.call({"A": fake(ECHO)}, "架空商事の件")
        self.assertEqual(rc, 2)
        self.assertNotIn("架空商事", err)

    def test_summarizer_failure_is_recorded_and_next_takes_over(self):
        no_sum = "import sys; p=sys.stdin.read(); sys.exit(4) if 'まとめ役：' in p else print('意見')"
        rc, text, _, _ = self.call({"A": fake(no_sum), "B": fake(ECHO)})
        self.assertEqual(rc, 0)
        self.assertIn("- A（まとめ役）：終了コード 4", text)
        self.assertIn("まとめ役：B", text)

    def test_answer_forms(self):
        self.assertEqual(council.ask(fake("print('{\"result\": \"はい\"}')", "result"), "x"), "はい")
        by_file = fake("import sys; open(sys.argv[1], 'w', encoding='utf-8').write(sys.argv[2])", "file", ["{out}", "{prompt}"])
        self.assertEqual(council.ask(by_file, "依頼文"), "依頼文")
        for code, why in (("print('{\"is_error\": true}')", "エラー"), ("print('x')", "出力を読めない")):
            with self.assertRaises(council.Absent) as c:
                council.ask(fake(code, "result"), "x")
            self.assertIn(why, str(c.exception))

    def test_reason_of_failure_is_kept_without_secrets(self):
        with self.assertRaises(council.Absent) as c:
            council.ask(fake("import sys; print('{\"result\": \"ログインが要る\"}'); sys.exit(1)", "result"), "x")
        self.assertEqual(str(c.exception), "終了コード 1：ログインが要る")
        leak = "import sys; sys.exit('ghp' + '_' + 'c' * 30)"
        _, text, _, _ = self.call({"A": fake(leak), "B": fake(ECHO), "C": fake(ECHO)})
        self.assertNotIn("c" * 30, text)

    def test_dry_run_calls_nobody(self):
        rc, text, std, _ = self.call({"A": {"cmd": ["no-such-command-xyz"]}}, "議題です", "--dry-run")
        self.assertEqual((rc, text), (0, ""))
        self.assertIn("議題です", std)

    def test_missing_or_empty_topic(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(council.main([str(self.tmp / "none.md")]), 2)
        self.assertEqual(self.call({"A": fake(ECHO)}, "  ")[0], 2)

    def test_broken_members_are_refused_before_asking(self):
        for bad in ({}, [], {"A": {}}, {"A": {"cmd": "claude"}}):
            rc, _, _, err = self.call(bad)
            self.assertEqual(rc, 2, bad)
            self.assertIn("members", err)

    def test_out_folder_is_made(self):
        t, m, out = self.tmp / "t.md", self.tmp / "m.json", self.tmp / "new" / "dir" / "out.md"
        t.write_text("x", encoding="utf-8")
        m.write_text(json.dumps({"A": fake(ECHO), "B": fake(ECHO)}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(council.main([str(t), "--members", str(m), "--out", str(out)]), 0)
        self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
