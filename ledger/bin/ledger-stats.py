"""台帳Markdownの表を型別に集計してMarkdownで出す。標準ライブラリのみ。"""
import argparse
import datetime
import pathlib
import re
import sys

DEFAULT_LEDGER = str(pathlib.Path(__file__).resolve().parent.parent / "ledger.md")
DATE_RE = re.compile(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|")


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("ledger", nargs="?", default=DEFAULT_LEDGER)
    p.add_argument("--out", default=None)
    p.add_argument("--days", type=int, default=30)
    return p.parse_args(argv)


def count_rows(text):
    """表のデータ行だけを (日付, 型) の組にして返す"""
    rows = []
    for line in text.splitlines():
        m = DATE_RE.match(line)
        if not m:
            continue
        try:
            d = datetime.datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            continue
        # 2列目の型を取り出す
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or not cells[1]:
            continue
        rows.append((d, cells[1]))
    return rows


def summarize(rows, today, days):
    """(日付, 型) の組の列を集計し、Markdown の文字列を返す"""
    if isinstance(today, datetime.datetime):
        today = today.date()
    elif isinstance(today, str):
        today = datetime.datetime.strptime(today, "%Y-%m-%d").date()

    rows = list(rows)
    # N日前（その日を含む）の下限
    since = today - datetime.timedelta(days=days - 1)

    all_counts = {}
    recent_counts = {}
    for d, kind in rows:
        all_counts[kind] = all_counts.get(kind, 0) + 1
        if since <= d <= today:
            recent_counts[kind] = recent_counts.get(kind, 0) + 1

    # 全件の多い順、同数なら型名の昇順
    kinds = sorted(all_counts, key=lambda k: (-all_counts[k], k))

    lines = []
    lines.append("# 台帳の型別集計（%s）" % today.isoformat())
    lines.append("")
    lines.append("全%d件 / 直近%d日 %d件" % (
        len(rows), days,
        sum(1 for d, _ in rows if since <= d <= today)))
    lines.append("")
    lines.append("| 型 | 全件 | 直近%d日 | 再発 |" % days)
    lines.append("|---|---|---|---|")
    has_star = False
    for k in kinds:
        star = ""
        if recent_counts.get(k, 0) >= 2:
            star = "★"
            has_star = True
        lines.append("| %s | %d | %d | %s |" % (
            k, all_counts[k], recent_counts.get(k, 0), star))
    lines.append("")
    if has_star:
        lines.append("★の型は文章を足さず、検査を1つ強める。")
    else:
        lines.append("再発している型は無い。")

    return "\n".join(lines) + "\n"


def main(argv=None, today=None):
    args = parse_args(argv)
    try:
        with open(args.ledger, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        sys.stderr.write("台帳が読めません: %s\n" % args.ledger)
        sys.exit(1)

    if today is None:
        today = datetime.date.today()
    output = summarize(count_rows(text), today, args.days)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(output)
    else:
        sys.stdout.write(output)


if __name__ == "__main__":
    main()
