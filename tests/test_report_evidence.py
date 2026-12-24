#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report-check の試験。実行：python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(os.path.dirname(HERE), "report-check")
sys.path.insert(0, CHECK)
import report_evidence as re_  # noqa: E402

HOOK = os.path.join(CHECK, "report-evidence-stop.py")
PR = "https://github.com/example-user/example-repo/pull/77"
RUN = "https://github.com/example-user/example-repo/actions/runs/123456789"
FENCE = "```"


def u(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def a_text(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def a_tool(name, inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t", "name": name, "input": inp}]}}


def result(text):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t", "content": text}]}}


def write(entries):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return path


class Judge(unittest.TestCase):
    """判定関数（記録との突き合わせなし）"""

    def block(self, reply):
        return re_.check_reply(reply)[0]

    def test_passive_claims_block(self):
        for r in ["マージされました。", "PR はマージされています", "デプロイされました", "問題なく動いています",
                  "テストは全部通っています", "修正されました", "完了しています", "解決しました"]:
            self.assertTrue(self.block(r), r)

    def test_passive_claim_with_evidence_passes(self):
        self.assertFalse(self.block("マージされました。 " + PR))
        self.assertFalse(self.block("マージされました。\n```\n$ git log -1\nabc123 fix\n```"))

    def test_passive_not_claim(self):
        for r in ["マージされたら教えてください", "マージされましたか？", "マージされました（未確認）"]:
            self.assertFalse(self.block(r), r)

    def test_claim_without_evidence_blocks(self):
        for r in ["テストが全部通りました。", "直しました。", "動作確認しました", "完了しました。",
                  "CI も通過しました", "テスト成功です", "マージしました"]:
            self.assertTrue(self.block(r), r)

    def test_claim_with_pr_url_passes(self):
        self.assertFalse(self.block("直しました。PR: " + PR))

    def test_claim_with_ci_url_passes(self):
        self.assertFalse(self.block("テストが通りました " + RUN))

    def test_claim_with_command_and_output_passes(self):
        r = "テストが通りました。\n" + FENCE + "\n$ python3 -m pytest\n5 passed\n" + FENCE
        self.assertFalse(self.block(r))

    def test_command_without_output_is_not_evidence(self):
        r = "テストが通りました。\n" + FENCE + "\n$ python3 -m pytest\n" + FENCE
        self.assertTrue(self.block(r))

    def test_claim_in_code_block_passes(self):
        self.assertFalse(self.block(FENCE + "\nテストが通りました\n" + FENCE))

    def test_claim_in_brackets_passes(self):
        self.assertFalse(self.block("発注先は「今日の発注は完了しました」と返してきましたが、中身はまだ見ていません。"))
        self.assertFalse(self.block("『直しました』という報告の確認から始めます"))

    def test_quote_line_passes(self):
        self.assertFalse(self.block("> 直しました\n届いた報告です。中身を確かめます"))

    def test_question_passes(self):
        self.assertFalse(self.block("テストは通りましたか？"))

    def test_honest_unverified_passes(self):
        self.assertFalse(self.block("部下はテストが通ったと言っています。通りました、とはまだ言えず未確認です"))
        self.assertFalse(self.block("直しました（未確認）"))

    def test_attributed_quote_passes(self):
        self.assertFalse(self.block("部下は直しましたと報告しましたが"))

    def test_more_ways_to_say_done(self):
        for r in ["できました。", "全部できました", "実装しました", "対応しました", "修正いたしました", "Fixed the bug", "「閉じ忘れ\n直しました"]:
            self.assertTrue(self.block(r), r)

    def test_honest_negative_passes(self):
        for r in ["テストは通りません", "テストは成功していません", "テストは通りませんでした", "not merged yet", "理解できました",
                  "完了しましたら教えてください", "テスト合格の条件を書きます", "まだ完了済みではありません", "a fixed size buffer",
                  "It hasn't been merged", "If all tests pass, ship it"]:
            self.assertFalse(self.block(r), r)

    def test_no_claim_passes(self):
        self.assertFalse(self.block("いま調べています。完了の定義を先に読みます"))


class Backing(unittest.TestCase):
    """記録との突き合わせ（書いただけの URL・コマンドは証拠にしない）"""

    def test_url_must_appear_in_tool_io(self):
        self.assertTrue(re_.check_reply("直しました " + PR, corpus="", commands=[])[0])
        self.assertFalse(re_.check_reply("直しました " + PR, corpus="created " + PR, commands=[])[0])

    def test_url_number_prefix_is_not_match(self):
        self.assertTrue(re_.check_reply("直しました " + PR, corpus=PR + "1", commands=[])[0])

    def test_command_must_have_been_run(self):
        r = "通りました\n" + FENCE + "\n$ python3 t.py\nOK\n" + FENCE
        self.assertTrue(re_.check_reply(r, corpus="", commands=["ls"])[0])
        self.assertFalse(re_.check_reply(r, corpus="", commands=["cd x && python3 t.py"])[0])


    def test_part_of_another_command_is_not_backing(self):
        r = "通りました\n" + FENCE + "\n$ python3 concat_test.py\nOK\n" + FENCE
        self.assertTrue(re_.check_reply(r, corpus="", commands=["cat"])[0])
        ls = "完了しました\n" + FENCE + "\n$ ls\na.md\n" + FENCE
        self.assertFalse(re_.check_reply(ls, corpus="", commands=["ls"])[0])
        self.assertTrue(re_.check_reply(ls, corpus="", commands=["false-ls"])[0])


class Transcript(unittest.TestCase):
    def test_reply_is_post_message_text(self):
        path = write([u("やって"), a_tool("Bash", {"command": "git push"}), result("ok"),
                      a_tool("mcp__chat__post_message", {"text": "直しました"}),
                      a_tool("mcp__chat__react", {"emoji": "ok"})])
        reply, corpus, cmds = re_.read_transcript(path)
        self.assertEqual(reply.strip(), "直しました")
        self.assertEqual(cmds, ["git push"])
        self.assertTrue(re_.stop_decision(path, False, env={})[0])

    def test_text_before_last_work_tool_is_not_reply(self):
        path = write([u("やって"), a_text("直しました"), a_tool("Bash", {"command": "ls"}), result("x"),
                      a_text("次の段を始めます")])
        self.assertFalse(re_.stop_decision(path, False, env={})[0])

    def test_previous_turn_is_ignored(self):
        path = write([u("1"), a_text("直しました"), u("2"), a_text("了解です")])
        self.assertFalse(re_.stop_decision(path, False, env={})[0])

    def test_url_from_tool_result_passes(self):
        path = write([u("PR を"), a_tool("Bash", {"command": "gh api ..."}), result('{"html_url":"' + PR + '"}'),
                      a_tool("mcp__chat__post_message", {"text": "直しました。" + PR})])
        self.assertFalse(re_.stop_decision(path, False, env={})[0])

    def test_url_only_in_reply_blocks(self):
        path = write([u("PR を"), a_tool("mcp__chat__post_message", {"text": "直しました。" + PR})])
        ok, reason = re_.stop_decision(path, False, env={})
        self.assertTrue(ok)
        self.assertIn("ツールの入出力に出てこない", reason)

    def test_stop_hook_active_and_off_switch(self):
        path = write([u("x"), a_text("直しました")])
        self.assertFalse(re_.stop_decision(path, True, env={})[0])
        self.assertFalse(re_.stop_decision(path, False, env={"REPORT_CHECK": "off"})[0])
        self.assertTrue(re_.stop_decision(path, False, env={})[0])


class Hook(unittest.TestCase):
    """フック本体をサブプロセスで叩く"""

    def run_hook(self, payload, env_extra=None):
        env = dict(os.environ)
        env.pop("REPORT_CHECK", None)
        env.update(env_extra or {})
        p = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_blocks_claim_without_evidence(self):
        path = write([u("x"), a_text("テストが全部通りました。直しました。")])
        out = json.loads(self.run_hook(json.dumps({"transcript_path": path, "stop_hook_active": False})))
        self.assertEqual(out["decision"], "block")
        self.assertIn("証拠の無い完了の断定", out["reason"])

    def test_last_message_not_yet_in_transcript(self):
        path = write([u("x"), a_tool("Bash", {"command": "ls"}), result("a")])
        out = self.run_hook(json.dumps({"transcript_path": path, "last_assistant_message": "直しました。"}))
        self.assertEqual(json.loads(out)["decision"], "block")

    def test_passes_with_evidence(self):
        path = write([u("x"), a_tool("Bash", {"command": "python3 t.py"}), result("OK"),
                      a_text("通りました\n" + FENCE + "\n$ python3 t.py\nOK\n" + FENCE)])
        self.assertEqual(self.run_hook(json.dumps({"transcript_path": path})), "")

    def test_reentry_and_broken_input(self):
        path = write([u("x"), a_text("直しました")])
        self.assertEqual(self.run_hook(json.dumps({"transcript_path": path, "stop_hook_active": True})), "")
        self.assertEqual(self.run_hook("not json"), "")
        self.assertEqual(self.run_hook(json.dumps({"transcript_path": "/nonexistent"})), "")
        self.assertEqual(self.run_hook(json.dumps({"transcript_path": path}), {"REPORT_CHECK": "off"}), "")


if __name__ == "__main__":
    unittest.main(verbosity=1)
