#!/usr/bin/env python3
"""公開する前に、私的な情報が残っていないかを全ファイルで探す。標準ライブラリのみ。

    python3 scripts/check_private.py                 # このリポジトリの全ファイル（.gitignore で外したものは除く）
    python3 scripts/check_private.py --commits --author 筆名
                                                     # 変更の記録（作者名・メール・説明文・過去に消した行）も見る
    python3 scripts/check_private.py --lines         # 手元で直すとき用に、行番号も出す
    BLOCK_WORDS_FILE=~/words.txt python3 scripts/check_private.py   # 名前の一覧で探す

名前の一覧（家族・勤務先・地名など）は1行に1語で書き（ひらがなとカタカナは両方）、リポジトリの外に置く。
見つけた中身は表示しない。種類とファイル名だけを出す（結果の記録から漏れるのを防ぐため）。
見つかれば終了コード1、検査できなければ2。

機械で見つかるのは、形の決まった情報と、一覧に書いた言葉だけ。住所や、文脈で人が分かる話は見つからない。
「見つかりませんでした」は安全の保証ではないので、最後は人が全文を読む。
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import unicodedata

MAX_BYTES = 10 * 1024 * 1024

SECRET_FILE = re.compile(
    r"(^|/)(\.env(?!\.(?:example|sample|template)$)(\.[^/]*)?|id_rsa|id_ed25519|.*\.pem|.*\.p12|.*\.pfx|credentials\.json|service[-_]account.*\.json)$", re.I)
BINARY_FILE = re.compile(r"\.(png|jpe?g|gif|webp|pdf|docx|xlsx|pptx|zip|mp3|mp4|mov)$", re.I)

# 決まった書き出しを持つ鍵。例や見本らしく見えても見逃さない
SECRET_STRICT = [re.compile(p) for p in (
    r"\bsk-[A-Za-z0-9_\-]{20,}", r"sk-ant-[A-Za-z0-9_\-]{8,}", r"sb_secret_[A-Za-z0-9_\-]{8,}",
    r"\bglpat-[A-Za-z0-9_\-]{16,}", r"\bnpm_[A-Za-z0-9]{30,}", r"\bya29\.[A-Za-z0-9_\-]{20,}",
    r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.", r"hooks\.slack\.com/services/T\w+/B\w+/\w+",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}", r"\bgithub_pat_[A-Za-z0-9_]{20,}", r"\bxox[baprs]-[A-Za-z0-9\-]{10,}",
    r"\bAKIA[0-9A-Z]{16}\b", r"\bAIza[0-9A-Za-z_\-]{30,}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bAuthorization:\s*Bearer\s+[A-Za-z0-9._\-]{16,}",
    r"\b[a-z][a-z0-9+]{2,}://[^:/\s\"']*:[^@/\s\"']+@",
)]
# 「password = "..."」「DB_PASSWORD=...」「"client_secret": "..."」の形。設定の見本を拾いやすいので、見本らしい値だけ見逃す
SECRET_LOOSE = [
    re.compile(r"""(?i)(?:api[_-]?key|secret|password|passwd|token)["']?\s*[:=]\s*["'][^"'\s]{8,}["']"""),
    re.compile(r"""(?:API_?KEY|SECRET|PASSWORD|PASSWD|TOKEN)=(?!["'$]|process\.|os\.)[^\s"'$(){}]{8,}"""),
    re.compile(r"(?:パスワード|暗証番号|合言葉)\s*(?:は|[:=])\s*[!-~]{6,}"),
]
PLACEHOLDER = re.compile(r"(?i)(xxx|your[-_]?|example|placeholder|dummy|sample|<[^>]+>|\.\.\.|\*{4,}|ここに)")

MAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
MAIL_OK = re.compile(r"@(?:[\w.-]+\.)?example\.(?:com|org|net)$|@users\.noreply\.github\.com$|^noreply@|^git@(?:github|gitlab)\.com$|@\dx\.(?:png|jpe?g|webp|gif)$", re.I)

SHAPES = [
    ("電話番号", re.compile(r"(?<![\w.-])(?:0[5789]0[- ]?\d{4}[- ]?\d{4}|0\d{1,4}-\d{2,4}-\d{4}(?<!0\d-\d\d-\d{4})|\(?0\d{1,4}\)\s?\d{1,4}-?\d{4}"
                          r"|\+81[- ]?\d{1,4}[- ]?\d{1,4}[- ]?\d{4})(?![\w-])")),
    ("郵便番号", re.compile(r"〒\s*\d{3}-?\d{4}")),
    ("カード番号らしい数字", re.compile(r"(?<![\w-])(?!(?:19|20)\d\d[- ](?:19|20)\d\d)\d{4}([- ])\d{4}\1\d{4}\1\d{4}(?![\w-])")),
    ("端末のパス", re.compile(r"(?<![\w.])/(?:Users|home)/(?!USER\b|you\b)[^\s/\"'`<>()|\[\]:]+|[A-Za-z]:\\Users\\[^\s\\\"'`]+")),
    ("文書やシートのID", re.compile(r"docs\.google\.com/\w+/d/[\w-]{20,}|drive\.google\.com/\S*[\w-]{25,}"
                               r"|(?<![\w-])1(?=[\w-]*[A-Z])(?=[\w-]*[a-z])(?=[\w-]*\d)[A-Za-z0-9_-]{32,43}(?![\w-])")),
]


def scan_secret(line):
    if any(p.search(line) for p in SECRET_STRICT):
        return True
    return any(not PLACEHOLDER.search(m.group(0)) for p in SECRET_LOOSE for m in p.finditer(line))


def normalize(s):
    """全角と半角、大文字と小文字、空白の違いを無くす。ひらがなとカタカナは別の語として扱う"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).lower())


def scan_text(text, words=()):
    """本文を調べて [(行番号, 種類), ...] を返す。見つけた中身は返さない"""
    found = []
    for i, raw in enumerate(text.splitlines(), 1):
        line = unicodedata.normalize("NFKC", raw)   # 全角の＠や数字も同じに扱う
        if scan_secret(line):
            found.append((i, "鍵・パスワードらしい値"))
        if any(not MAIL_OK.search(m) for m in MAIL.findall(line)):
            found.append((i, "メールアドレス"))
        found += [(i, label) for label, pat in SHAPES if pat.search(line)]
        if words:
            n = normalize(line)
            if any(w in n for w in words):
                found.append((i, "一覧にある言葉"))
    return found


def load_words():
    raw = os.environ.get("BLOCK_WORDS", "")
    path = os.environ.get("BLOCK_WORDS_FILE")
    if path:
        raw += "\n" + pathlib.Path(path).expanduser().read_text(encoding="utf-8")
    return [normalize(w.strip()) for w in raw.splitlines() if w.strip()]


def git(root, *args):
    return subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, check=True).stdout.decode("utf-8", "replace")


def list_files(root):
    """Git が知っているファイルと、まだ足していないファイル。Git でなければ全ファイル"""
    try:
        out = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        return sorted({f for f in out.split("\0") if f and (root / f).is_file()})
    except (subprocess.CalledProcessError, OSError):
        return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and not {".git", "__pycache__"} & set(p.parts))


def check_files(root, files, words):
    found = []
    for i, path_name in enumerate(files, 1):
        rel = path_name
        in_name = scan_text(rel, words)
        if in_name:   # ファイル名そのものが漏れになるので、名前は出さない
            rel = "（%d番目のファイル。名前は伏せます）" % i
            found += [(rel, 0, k + "（ファイル名）") for _, k in in_name]
        if SECRET_FILE.search(path_name):
            found.append((rel, 0, "鍵の入りそうなファイル名"))
        if BINARY_FILE.search(path_name):
            found.append((rel, 0, "目で見る必要があるファイル（画像・文書）"))
            continue
        path = root / path_name
        if path.stat().st_size > MAX_BYTES:
            found.append((rel, 0, "10MBを超えるファイル"))
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            found.append((rel, 0, "目で見る必要があるファイル（文字でない）"))
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            found.append((rel, 0, "目で見る必要があるファイル（UTF-8 でない）"))
            continue
        found += [(rel, n, k) for n, k in scan_text(text, words)]
    return found


def check_commits(root, words, names):
    """作者名は names（--author で渡した名前）だけ、メールは公開用のアドレスだけを通す"""
    found = []
    for rec in git(root, "log", "--all", "--format=%h%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e").split("\x1e"):
        parts = rec.strip("\n").split("\x1f")
        if len(parts) != 6:
            continue
        sha, an, ae, cn, ce, body = parts
        if any(not MAIL_OK.search(m) for m in (ae, ce)):
            found.append((sha, 0, "変更の記録のメールアドレス"))
        if names and any(n not in names for n in (an, cn)):
            found.append((sha, 0, "変更の記録の作者名"))
        found += [(sha, n, "変更の説明文の" + k) for n, k in scan_text("%s\n%s\n%s" % (an, cn, body), words)]
    # 後の変更で消した行も、履歴からは読める。足された行を全部見る
    sha = ""
    for line in git(root, "log", "--all", "--no-color", "-p", "--format=%x1e%h").split("\n"):
        if line.startswith("\x1e"):
            sha = line[1:]
        elif line.startswith("+++ b/"):
            name = line[6:].strip()
            if SECRET_FILE.search(name):
                found.append((sha, 0, "過去に足した、鍵の入りそうなファイル"))
        elif line.startswith("Binary files ") and not line.endswith("/dev/null differ"):
            found.append((sha, 0, "過去に足した、目で見る必要があるファイル"))
        elif line.startswith("+") and not line.startswith("+++"):
            found += [(sha, 0, "過去に足した行の" + k) for _, k in scan_text(line[1:], words)]
    found += [("タグ", 0, "タグの説明文の" + k)
              for _, k in scan_text(git(root, "for-each-ref", "refs/tags", "--format=%(refname:short) %(contents)"), words)]
    return found


def main(argv=None):
    p = argparse.ArgumentParser(description="公開する前に、私的な情報が残っていないかを探す")
    p.add_argument("root", nargs="?", default=str(pathlib.Path(__file__).resolve().parent.parent))
    p.add_argument("--commits", action="store_true", help="変更の記録も見る")
    p.add_argument("--author", action="append", default=[], help="変更の記録に出てよい作者名（何度でも）")
    p.add_argument("--lines", action="store_true", help="行番号も出す（手元で直すとき用）")
    a = p.parse_args(argv)
    if a.commits and not a.author:
        p.error("--commits には、出てよい作者名を --author で渡してください")
    root = pathlib.Path(a.root).resolve()
    try:
        words = load_words()
        files = list_files(root)
        if not files:
            print("調べるファイルがありません。場所か .gitignore を確かめてください", file=sys.stderr)
            return 2
        found = check_files(root, files, words)
        if a.commits:
            found += check_commits(root, words, a.author)
    except (OSError, UnicodeError, subprocess.CalledProcessError) as e:
        print("検査できませんでした: %s" % type(e).__name__, file=sys.stderr)
        return 2
    shown = []
    for where, n, kind in found:
        line = "%s%s: %s" % (where, ":%d" % n if a.lines and n else "", kind)
        if line not in shown:
            shown.append(line)
    print("\n".join(shown) if shown else "見つかりませんでした")
    print("調べたのは %d ファイル、名前の一覧は %d 語%s" % (
        len(files), len(words), "" if words else "（一覧が無いので、名前や地名は調べていません）"))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
