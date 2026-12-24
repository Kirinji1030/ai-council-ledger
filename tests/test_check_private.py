"""scripts/check_private.py の試験。引っかかる値は、この試験自体が検査に掛からないよう、つなげて作る。"""
import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import check_private as cp  # noqa: E402

MAIL = "taro" + "@" + "mail.test.jp"


class CheckPrivateTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = pathlib.Path(d.name)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("BLOCK_WORDS", None)
        os.environ.pop("BLOCK_WORDS_FILE", None)

    def kinds(self, text, words=()):
        return {k for _, k in cp.scan_text(text, words)}

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = cp.main([str(self.root)] + list(args))
        return rc, out.getvalue()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root)] + list(args), check=True, capture_output=True)

    def test_each_kind_is_found(self):
        for text, kind in (
                ("sk-" + "ant-" + "a" * 20, "鍵・パスワードらしい値"),
                ("password = " + '"' + "Qw8" * 5 + '"', "鍵・パスワードらしい値"),
                (MAIL, "メールアドレス"),
                ("090" + "-1234-" + "5678", "電話番号"),
                ("/" + "Users/taro/x", "端末のパス"),
                ("1" + "aB3" * 14, "文書やシートのID")):
            self.assertIn(kind, self.kinds(text), kind)

    def test_other_shapes_of_secrets_and_contacts(self):
        v = "Qw8" * 4
        for text, kind in (
                ('"pass' + 'word": "%s"' % v, "鍵"), ("DB_PASS" + "WORD=" + v, "鍵"), ('client_sec' + 'ret="%s"' % v, "鍵"),
                ("パスワー" + "ドは " + v, "鍵"), ("sk-" + "proj-" + "a1" * 12, "鍵"), ("glp" + "at-" + "a1" * 10, "鍵"),
                ("redis" + "://:" + "pw12@host", "鍵"),
                ('token="your-' + 'token-here" tok' + 'en="%s"' % v, "鍵"),
                (MAIL.replace("@", "＠"), "メール"), ("03" + "-1234-" + "5678", "電話"), ("+81" + "-90-1234-" + "5678", "電話"),
                ("０９０" + "－1234－" + "5678", "電話"), ("/" + "Users/太郎", "端末のパス"), ("〒" + "100-" + "0001", "郵便番号"),
                ("1" + "aB3" * 11, "文書やシートのID")):
            self.assertTrue(any(k.startswith(kind) for k in self.kinds(text)), kind + " " + text)

    def test_ordinary_text_passes(self):
        for text in ("2026-10-10 の記録", "12+a" + "@users.noreply.github.com", "me" + "@example.com",
                     'password = "your-password-here"', "https://github.com/example-user/example-repo/pull/77",
                     "git" + "@github.com:example-user/example-repo.git", "logo" + "@2x.png", "2021 2022 2023 2024", "03-15-2026",
                     "https://example.com/home/index.html", "API_KEY" + "=process.env.SOME_KEY", "abc123def456" * 3):
            self.assertEqual(self.kinds(text), set(), text)

    def test_block_words_ignore_width_and_case(self):
        for text, word in (("ＡＣＭＥ社の件", "acme"), ("山田 太郎", "山田太郎")):
            self.assertIn("一覧にある言葉", self.kinds(text, [cp.normalize(word)]))

    def test_output_never_shows_the_value(self):
        (self.root / "a.md").write_text("連絡は %s へ\n架空商事の件" % MAIL, encoding="utf-8")
        os.environ["BLOCK_WORDS"] = "架空商事"
        rc, out = self.run_main("--lines")
        self.assertEqual(rc, 1)
        self.assertNotIn(MAIL, out)
        self.assertNotIn("架空商事", out)
        self.assertIn("a.md:1: メールアドレス", out)
        self.assertIn("a.md:2: 一覧にある言葉", out)
        (self.root / "架空商事.md").write_text("ok", encoding="utf-8")
        out = self.run_main()[1]
        self.assertNotIn("架空商事", out)
        self.assertIn("一覧にある言葉（ファイル名）", out)

    def test_images_and_secret_names_need_eyes(self):
        (self.root / "a.png").write_bytes(b"\x89PNG\0")
        (self.root / ".env").write_text("A=1", encoding="utf-8")
        rc, out = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("a.png: 目で見る必要があるファイル", out)
        self.assertIn(".env: 鍵の入りそうなファイル名", out)

    def test_commit_author_mail_and_name(self):
        (self.root / "a.md").write_text("ok", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "a.md")
        self.git("-c", "user.name=taro", "-c", "user.email=" + MAIL, "commit", "-q", "-m", "x")
        self.assertEqual(self.run_main()[0], 0)
        rc, out = self.run_main("--commits", "--author", "pen-name")
        self.assertEqual(rc, 1)
        self.assertIn("変更の記録のメールアドレス", out)
        self.assertIn("変更の記録の作者名", out)

    def test_removed_line_in_history_is_found(self):
        self.git("init", "-q")
        for text in (MAIL, "消した"):
            (self.root / "a.md").write_text(text, encoding="utf-8")
            self.git("add", "a.md")
            self.git("-c", "user.name=pen", "-c", "user.email=pen" + "@example.com", "commit", "-q", "-m", "x")
        self.assertEqual(self.run_main()[0], 0)
        rc, out = self.run_main("--commits", "--author", "pen")
        self.assertEqual(rc, 1)
        self.assertIn("過去に足した行のメールアドレス", out)

    def test_removed_files_in_history_are_found(self):
        self.git("init", "-q")
        me = ("-c", "user.name=pen", "-c", "user.email=pen" + "@example.com")
        (self.root / "a.md").write_text("ok", encoding="utf-8")
        (self.root / ".env").write_text("A=1\n", encoding="utf-8")
        (self.root / "a.png").write_bytes(b"\x89PNG\0")
        self.git("add", "-A")
        self.git(*me, "commit", "-q", "-m", "x")
        self.git("rm", "-q", ".env", "a.png")
        self.git(*me, "commit", "-q", "-m", "y")
        rc, out = self.run_main("--commits", "--author", "pen")
        self.assertEqual(rc, 1)
        self.assertRegex(out, r"(?m)^[0-9a-f]{7,}: 過去に足した、鍵の入りそうなファイル$")
        self.assertRegex(out, r"(?m)^[0-9a-f]{7,}: 過去に足した、目で見る必要があるファイル$")

    def test_long_line_is_fast(self):
        start = time.monotonic()
        cp.scan_text("a" * 200000)
        self.assertLess(time.monotonic() - start, 5)

    def test_files_that_cannot_be_read_as_text_are_reported(self):
        (self.root / "a.txt").write_bytes("架空商事".encode("shift_jis"))
        self.assertIn("UTF-8 でない", self.run_main()[1])
        (self.root / "words").write_bytes("架空商事".encode("shift_jis"))
        os.environ["BLOCK_WORDS_FILE"] = str(self.root / "words")
        self.assertEqual(self.run_main()[0], 2)

    def test_no_files_is_an_error_not_a_pass(self):
        self.assertEqual(self.run_main()[0], 2)

    def test_missing_word_list_is_an_error_not_a_pass(self):
        os.environ["BLOCK_WORDS_FILE"] = str(self.root / "none.txt")
        self.assertEqual(self.run_main()[0], 2)

    def test_this_repository_is_clean(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cp.main([str(REPO)])
        self.assertEqual(rc, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
