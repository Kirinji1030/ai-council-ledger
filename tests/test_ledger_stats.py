"""ledger/bin/ledger-stats.py の単体テスト。実行：python3 -m unittest discover -s tests"""
import contextlib
import datetime
import importlib.util
import io
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "ledger" / "bin" / "ledger-stats.py"


def load_module(path=SCRIPT, name="ledger_stats"):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load_module()


class LedgerStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def test_default_ledger_is_next_to_bin(self):
        self.assertEqual(mod.parse_args([]).ledger, str(REPO / "ledger" / "ledger.md"))
        # 別フォルダに置いたときも、そのスクリプトの親の親の ledger.md を指して読めること
        relocated = self.tmp / "work" / "bin" / "ledger-stats.py"
        relocated.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, relocated)
        relocated_mod = load_module(relocated, "ledger_stats_relocated")
        default_ledger = self.tmp / "work" / "ledger.md"
        self.assertEqual(relocated_mod.parse_args([]).ledger, str(default_ledger))
        default_ledger.write_text(
            "| 2026-10-10 | 型X | 事象 | 対策 | 出典 |\n",
            encoding="utf-8",
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            relocated_mod.main([], today=datetime.date(2026, 10, 10))
        self.assertIn("| 型X | 1 | 1 |  |", buf.getvalue())

    def test_count_rows_skips_non_date_short_and_broken_date_lines(self):
        text = "\n".join([
            "# 不備の台帳",
            "",
            "説明文 2026-10-01 は表ではない。",
            "| 日付 | 型 | 何が起きたか | 対応した仕組み | 出典 |",
            "|---|---|---|---|---|",
            "| 2026-10-01 | 型A | 事象1 | 対策1 | 出典1 |",
            "  | 2026-10-02 | 型A | 行頭に空白 | 対策 | 出典 |",
            "| 見出し | 型A | 日付でない | 対策 | 出典 |",
            "| 2026-10-03 | 型B | 4列しかない | 対策 |",
            "| 2026-10-04 | 型B | 3列 |",
            "| 2026-10-05 |   | 型が空欄 | 対策 | 出典 |",
            "| 2026-02-30 | 型C | 存在しない日 | 対策 | 出典 |",
            "| 2026-13-01 | 型C | 存在しない月 | 対策 | 出典 |",
            "| 2026-00-10 | 型C | 0月 | 対策 | 出典 |",
            "|  2026-10-06  |  型B  | 空白つきでも有効 | 対策2 | 出典2 |",
        ])
        self.assertEqual(
            mod.count_rows(text),
            [
                (datetime.date(2026, 10, 1), "型A"),
                (datetime.date(2026, 10, 6), "型B"),
            ],
        )

    def test_recent_days_boundaries_include_lower_bound_and_exclude_older_and_future(self):
        today = datetime.date(2026, 10, 10)
        # days=7 の直近7日は 2026-10-04（下限、含む）〜 2026-10-10（今日、含む）
        rows = [
            (datetime.date(2026, 10, 3), "A_下限の1日前"),
            (datetime.date(2026, 10, 4), "B_下限ちょうど"),
            (datetime.date(2026, 10, 10), "C_今日ちょうど"),
            (datetime.date(2026, 10, 11), "D_未来の日付"),
        ]
        out = mod.summarize(rows, today, 7)
        expected = "\n".join([
            "# 台帳の型別集計（2026-10-10）",
            "",
            "全4件 / 直近7日 2件",
            "",
            "| 型 | 全件 | 直近7日 | 再発 |",
            "|---|---|---|---|",
            "| A_下限の1日前 | 1 | 0 |  |",
            "| B_下限ちょうど | 1 | 1 |  |",
            "| C_今日ちょうど | 1 | 1 |  |",
            "| D_未来の日付 | 1 | 0 |  |",
            "",
            "再発している型は無い。",
            "",
        ])
        self.assertEqual(out, expected)

    def test_star_marking_and_footer_when_present_or_absent(self):
        today = datetime.date(2026, 10, 10)
        # 全件が3件でも直近10日が1件なら★なし、直近10日が2件以上なら★あり
        rows_with_star = [
            (datetime.date(2026, 8, 1), "過去多発"),
            (datetime.date(2026, 8, 2), "過去多発"),
            (datetime.date(2026, 10, 5), "過去多発"),
            (datetime.date(2026, 10, 1), "直近再発"),
            (datetime.date(2026, 10, 10), "直近再発"),
        ]
        out_star = mod.summarize(rows_with_star, today, 10)
        self.assertIn("| 過去多発 | 3 | 1 |  |", out_star)
        self.assertIn("| 直近再発 | 2 | 2 | ★ |", out_star)
        self.assertTrue(out_star.endswith("\n★の型は文章を足さず、検査を1つ強める。\n"))
        self.assertNotIn("再発している型は無い。", out_star)

        # ★が1つも無いとき（全型で直近1件以下）
        rows_no_star = [
            (datetime.date(2026, 8, 1), "過去多発"),
            (datetime.date(2026, 10, 5), "過去多発"),
            (datetime.date(2026, 10, 10), "単発"),
        ]
        out_no_star = mod.summarize(rows_no_star, today, 10)
        self.assertTrue(out_no_star.endswith("\n再発している型は無い。\n"))
        self.assertNotIn("★", out_no_star)

        # 0件のときも★無しの文になること
        out_empty = mod.summarize([], today, 30)
        self.assertEqual(
            out_empty,
            "\n".join([
                "# 台帳の型別集計（2026-10-10）",
                "",
                "全0件 / 直近30日 0件",
                "",
                "| 型 | 全件 | 直近30日 | 再発 |",
                "|---|---|---|---|",
                "",
                "再発している型は無い。",
                "",
            ]),
        )

    def test_sort_order_by_total_desc_then_kind_asc(self):
        today = datetime.date(2026, 10, 10)
        # 全件数：型B=3、型C=2（直近2）、型A=2（直近0）、型D=1
        # 並び順は全件の多い順、同数なら型名の昇順 → 型B, 型A, 型C, 型D
        rows = [
            (datetime.date(2026, 10, 9), "型C"),
            (datetime.date(2026, 10, 10), "型C"),
            (datetime.date(2026, 10, 8), "型D"),
            (datetime.date(2026, 8, 1), "型B"),
            (datetime.date(2026, 8, 2), "型B"),
            (datetime.date(2026, 8, 3), "型B"),
            (datetime.date(2026, 8, 4), "型A"),
            (datetime.date(2026, 8, 5), "型A"),
        ]
        out = mod.summarize(rows, today, 30)
        table_rows = [line for line in out.splitlines() if line.startswith("| 型") and not line.startswith("| 型 |")]
        self.assertEqual(
            table_rows,
            [
                "| 型B | 3 | 0 |  |",
                "| 型A | 2 | 0 |  |",
                "| 型C | 2 | 2 | ★ |",
                "| 型D | 1 | 1 |  |",
            ],
        )

    def test_main_writes_out_file_and_stdout(self):
        ledger = self.tmp / "ledger.md"
        out_file = self.tmp / "stats.md"
        ledger.write_text(
            "\n".join([
                "| 日付 | 型 | 何が起きたか | 対応した仕組み | 出典 |",
                "|---|---|---|---|---|",
                "| 2026-10-05 | 型A | 事象1 | 対策1 | 出典1 |",
                "| 2026-10-09 | 型A | 事象2 | 対策2 | 出典2 |",
                "| 2026-09-01 | 型B | 事象3 | 対策3 | 出典3 |",
                "",
            ]),
            encoding="utf-8",
        )
        today = datetime.date(2026, 10, 10)
        expected = mod.summarize(mod.count_rows(ledger.read_text(encoding="utf-8")), today, 10)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mod.main([str(ledger), "--days", "10", "--out", str(out_file)], today=today)
        self.assertEqual(buf.getvalue(), "")
        self.assertEqual(out_file.read_text(encoding="utf-8"), expected)

        # --out 無しなら標準出力へ出す
        buf_stdout = io.StringIO()
        with contextlib.redirect_stdout(buf_stdout):
            mod.main([str(ledger), "--days", "10"], today=today)
        self.assertEqual(buf_stdout.getvalue(), expected)

        # CLI として起動しても --out に書き出せること
        cli_out = self.tmp / "cli-stats.md"
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(ledger), "--days", "10", "--out", str(cli_out)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(cli_out.is_file())
        self.assertIn("| 型A |", cli_out.read_text(encoding="utf-8"))

    def test_unreadable_ledger_exits_with_code_1(self):
        missing = self.tmp / "missing-ledger.md"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                mod.main([str(missing)], today=datetime.date(2026, 10, 10))
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("台帳が読めません", err.getvalue())

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(missing)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("台帳が読めません", proc.stderr)


if __name__ == "__main__":
    unittest.main()
