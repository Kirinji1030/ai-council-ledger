# -*- coding: utf-8 -*-
"""完了報告の証拠の検査。

AI の最後の返事に「完了・通過・直した・動作確認・テスト成功」などの断定があるのに、
証拠（PR か CI の URL、または実行したコマンドとその出力）が1つも無ければ差し戻す。

- 証拠は会話の記録と突き合わせる。URL はツールの入出力に出てきたもの、コマンドは Bash で
  実際に打ったものだけを数える（書いただけの URL・コマンドは証拠にしない）
- コードブロック、「」『』の引用、「> 」の引用行、疑問文、他人の発言の引用、
  「未確認」「未検証」と正直に書いた文は、断定として扱わない

見ているのは証拠が書いてあるかどうかだけで、証拠の中身が正しいかは見ていない。

返事の取り方：最後の人間の発言より後で、返事用のツール（_REPLY_TOOL_SUFFIXES）に渡した本文と、
最後の作業ツールより後の本文を合わせたもの。

止めるとき：環境変数 REPORT_CHECK=off
"""

import json
import os
import re
import sys

OFF_ENV = "REPORT_CHECK"

# 返事を外へ出すツール（名前の末尾で見る）。使っているチャットの MCP に合わせて直す
_REPLY_TOOL_SUFFIXES = ("__post_message", "__send_message", "__reply")
# 返事でも作業でもない、ターンを閉じるだけのツール
_NEUTRAL_TOOL_SUFFIXES = ("__react", "__update_status")

# 完了・通過・修正・動作確認・テスト成功の断定。誤検知を避けるため語尾まで含めた形で持つ
# （「完了の定義」「完了したら」は拾わない）。
_CLAIM_PATTERNS = [
    r"完了しました", r"完了です", r"完了した(?:[。、\s]|$)", r"完了済み", r"終わりました",
    r"通りました", r"通過しました", r"通過です", r"パスしました", r"合格しました", r"合格です",
    r"(?:^|[、はがもで部て\s])できました", r"(?:実装|作成|対応|追加|修正)(?:いたしました|できました)", r"(?:実装|作成|対応)(?:しました|済み)",
    r"直しました", r"直した(?:[。、\s]|$)", r"直りました", r"直っています", r"修正しました", r"修正済み",
    r"動作確認(?:しました|済み|できました|が取れ|OK)", r"動くことを確かめ", r"動きました",
    r"テスト(?:は|が|も)?(?:全[部件て]?)?(?:成功|通過|通り|合格|パス)"
    r"(?!ません|ませんでした|し(?:てい)?(?:ません|ない|なかった)|(?:する|し)(?:か|まで|たら|ない))",
    r"テスト成功", r"成功しました",
    r"マージしました", r"マージ済み", r"デプロイしました", r"反映しました",
    # 受け身・状態の言い方（「マージされました」「直っています」など）
    r"マージされ(?:ました|ています|た(?:[。、\s]|$))", r"デプロイされ(?:ました|ています)", r"反映されました",
    r"修正されました", r"完了しています", r"完了となりました", r"解決しました", r"解消しました",
    r"問題なく動(?:きました|いています|作します)", r"テスト(?:は|が|も)?(?:全[部件て]?)?(?:通って|成功して|パスして)いま(?:す|した)",
    r"\ball tests pass", r"\btests? pass(?:ed|es)?\b", r"\b(?<!not )(?<!not yet )(?<!be )merged\b", r"\b(?<!not )(?<!be )fixed\b",
]
_CLAIM_RE = re.compile("|".join("(?:%s)" % p for p in _CLAIM_PATTERNS), re.IGNORECASE)

# まだ終わっていない話、これからの話、条件の話は断定として扱わない
_NOT_DONE_RE = re.compile(
    r"(?:ました|です)ら|ではありません|ではない|とは言え|合格の条件|まだ(?:です|完了|通|直|でき)"
    r"|\b(?:if|when|once|until|unless|not|never|to be)\b|n't\b|\bfixed[- ](?:size|width|length|point|number)\b", re.IGNORECASE)

# 正直に「確かめていない」と書いた文は断定として扱わない
_HONEST_RE = re.compile(r"未確認|未検証|確かめていない|確認できていない|まだ確かめ")

# PR・CI・コミットの URL
_EVIDENCE_URL_RE = re.compile(
    r"https://github\.com/[\w.-]+/[\w.-]+/(?:pull/\d+|actions/runs/\d+[\w/]*|commit/[0-9a-f]{7,40}|runs/\d+|checks[\w/?=&-]*)",
    re.IGNORECASE,
)
_FENCE_RE = re.compile(r"^(```+|~~~+)")
_PROMPT_RE = re.compile(r"^\s*[$%]\s+(\S.*)$")


# ----------------------------------------------------------------------
# 会話の記録と本文の前処理
# ----------------------------------------------------------------------

def iter_transcript_lines(transcript_path):
    """JSONLを1行ずつ辞書にして返す。壊れた行は読み飛ばす。"""
    try:
        with open(transcript_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue
    except Exception:
        return


_NOT_HUMAN_PREFIXES = (
    "Stop hook feedback:",
    "<task-notification>",
    "<cross-session-message",
    "<agent-message",
    "<system-reminder",
)


def _is_real_user_message(entry):
    """type=user かつ tool_result ではない（人間が実際に打った）行か。"""
    if not isinstance(entry, dict):
        return False

    entry_type = entry.get("type")
    if entry_type == "attachment":
        if entry.get("isSidechain"):
            return False
        attachment = entry.get("attachment")
        if not isinstance(attachment, dict) or attachment.get("type") != "queued_command":
            return False
        origin = attachment.get("origin")
        prompt = attachment.get("prompt")
        if not (
            isinstance(origin, dict)
            and origin.get("kind") == "human"
            and isinstance(prompt, str)
        ):
            return False
        return not prompt.lstrip().startswith(_NOT_HUMAN_PREFIXES)

    if entry_type != "user":
        return False
    if entry.get("isMeta") or entry.get("isSidechain"):
        return False

    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return False

    msg = entry.get("message")
    if not isinstance(msg, dict):
        return False

    content = msg.get("content")
    if isinstance(content, str):
        return not content.lstrip().startswith(_NOT_HUMAN_PREFIXES)

    if isinstance(content, list):
        if any(
            isinstance(block, dict) and block.get("type") == "tool_result"
            for block in content
        ):
            return False
        text = "".join(
            block["text"]
            for block in content
            if (
                isinstance(block, dict)
                and block.get("type") == "text"
                and isinstance(block.get("text"), str)
            )
        )
        return not text.lstrip().startswith(_NOT_HUMAN_PREFIXES)

    return False


def _strip_code_blocks(text):
    out = []
    in_block = False
    for line in text.split("\n"):
        if not in_block:
            if line.startswith("```"):
                in_block = True
                continue
            out.append(line)
        else:
            if line.startswith("```"):
                in_block = False
    return "\n".join(out)


def _strip_bracketed(text):
    # 「」『』で囲まれた引用（他人の発言の引用等）を判定対象から外す
    out = []
    open_to_close = {"「": "」", "『": "』"}
    close_chars = set(open_to_close.values())
    depth = 0
    close_char = None
    for ch in text:
        if ch == "\n":   # 閉じ忘れの「 が、次の行から先まで隠さないように、行の終わりで戻す
            depth = 0
        if depth > 0:
            if ch == close_char:
                depth = 0
            continue
        if ch in open_to_close:
            depth = 1
            close_char = open_to_close[ch]
            continue
        if ch in close_chars:
            out.append(ch)
            continue
        out.append(ch)
    return "".join(out)


def _clean_body(text):
    return _strip_bracketed(_strip_code_blocks(text or ""))



_ATTRIB_VERB_RE = re.compile(r"と(?:書き|記し|報告し|主張し|述べ|言っ)")
_THIRD_PARTY_RE = re.compile(
    r"(部下|ワーカー|エージェント|subagent|報告(?:文|書|は|には|にある|で)|"
    r"前回|前日|昨日|今朝|過去の自己申告)"
)


def _is_question(sentence):
    if not sentence:
        return False
    s = sentence.strip().rstrip("　 \t\r\n」』")
    return s.endswith("か？") or s.endswith("か?")


def is_attributed_quote(sentence):
    # 第三者の記述の引用であって、自分が書いたという主張ではない文を見分ける。
    if not sentence:
        return False
    return bool(_ATTRIB_VERB_RE.search(sentence) and _THIRD_PARTY_RE.search(sentence))


def _tool_suffix_match(name, suffixes):
    return any((name or "").endswith(s) for s in suffixes)


def is_reply_tool(name):
    return _tool_suffix_match(name, _REPLY_TOOL_SUFFIXES)


def is_neutral_tool(name):
    return _tool_suffix_match(name, _NEUTRAL_TOOL_SUFFIXES)


def _reply_text_of(tool_input):
    if not isinstance(tool_input, dict):
        return ""
    for key in ("text", "message", "body", "content"):
        v = tool_input.get(key)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def _flatten(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _flatten(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _flatten(v, out)


def read_transcript(transcript_path):
    """戻り値: (返事の本文, 作業の記録の文字列, Bash で打ったコマンドの一覧)。

    作業の記録 = 返事用ツール以外のツールの入力と、全ツールの結果（記録全体）。
    URL がそこに出てくれば「ツールで得た URL」とみなす。
    """
    entries = list(iter_transcript_lines(transcript_path))
    last_user = -1
    for i, e in enumerate(entries):
        if _is_real_user_message(e):
            last_user = i

    corpus = []
    commands = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        content = (e.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and not is_reply_tool(b.get("name")):
                inp = b.get("input") or {}
                _flatten(inp, corpus)
                if b.get("name") == "Bash" and isinstance(inp.get("command"), str):
                    commands.append(inp["command"])
            elif b.get("type") == "tool_result":
                _flatten(b.get("content"), corpus)
        if e.get("type") == "user" and isinstance(e.get("toolUseResult"), (dict, str)):
            _flatten(e.get("toolUseResult"), corpus)

    replies = []
    tail_texts = []
    for e in entries[last_user + 1:]:
        if not isinstance(e, dict) or e.get("type") != "assistant":
            continue
        content = (e.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text" and isinstance(b.get("text"), str):
                tail_texts.append(b["text"])
            elif bt == "tool_use":
                name = b.get("name") or ""
                if is_reply_tool(name):
                    t = _reply_text_of(b.get("input"))
                    if t:
                        replies.append(t)
                elif not is_neutral_tool(name):
                    # 作業ツールより前の本文は途中経過。最後の返事に含めない
                    tail_texts = []
    reply = "\n".join(replies + tail_texts)
    return reply, "\n".join(corpus), commands


# ----------------------------------------------------------------------
# 判定
# ----------------------------------------------------------------------

def _drop_quote_lines(text):
    return "\n".join(l for l in text.split("\n") if not l.lstrip().startswith(">"))


def find_claims(reply):
    """証拠が要る断定の文を返す。引用・コードブロック・疑問文・正直な文は外す。"""
    body = _clean_body(_drop_quote_lines(reply or ""))
    claims = []
    for sent in re.split(r"[。\n]", body):
        s = sent.strip()
        if not s or _is_question(s):
            continue
        if _HONEST_RE.search(s) or _NOT_DONE_RE.search(s) or is_attributed_quote(s):
            continue
        m = _CLAIM_RE.search(s)
        if m:
            claims.append({"phrase": m.group(0), "sentence": s[:80]})
    return claims


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _command_backed(cmd, commands):
    if commands is None:
        return True
    c = _norm(cmd)
    if not c:
        return False
    for ran in commands:
        # 報告に書いたコマンドが、実際に打ったものの中に、区切りのよい形でそのまま入っているか
        if re.search(r"(?<![\w./-])" + re.escape(c) + r"(?![\w./-])", _norm(ran)):
            return True
    return False


def find_command_evidence(reply, commands=None):
    """コードブロックの中の「$ コマンド」行と、その次の出力行の組を返す。

    commands が渡されたときは、Bash で実際に打ったコマンドと一致するものだけを数える。
    """
    found = []
    in_block = False
    lines = (reply or "").split("\n")
    for i, line in enumerate(lines):
        if _FENCE_RE.match(line.strip()):
            in_block = not in_block
            continue
        if not in_block:
            continue
        m = _PROMPT_RE.match(line)
        if not m:
            continue
        # 同じブロックの中に、次のプロンプトより前の出力行が1行以上あるか
        has_output = False
        for nxt in lines[i + 1:]:
            if _FENCE_RE.match(nxt.strip()) or _PROMPT_RE.match(nxt):
                break
            if nxt.strip():
                has_output = True
                break
        if has_output and _command_backed(m.group(1), commands):
            found.append(m.group(1).strip())
    return found


def find_url_evidence(reply, corpus=None):
    """PR・CI・コミットの URL を返す。corpus が渡されたときは、作業の記録に出てきたものだけ。"""
    urls = []
    for m in _EVIDENCE_URL_RE.finditer(reply or ""):
        u = m.group(0).rstrip(").,、。」')")
        if corpus is not None:
            # 末尾の番号まで一致するかを見る（/pull/12 と /pull/123 を取り違えない）
            if not re.search(re.escape(u) + r"(?![0-9])", corpus):
                continue
        urls.append(u)
    return urls


def check_reply(reply, corpus=None, commands=None):
    """戻り値: (差し戻すか, 引っかかった断定, 認めた証拠)。"""
    claims = find_claims(reply)
    if not claims:
        return False, [], []
    evidence = find_url_evidence(reply, corpus) + find_command_evidence(reply, commands)
    if evidence:
        return False, claims, evidence
    return True, claims, []


def build_reason(claims, reply, corpus, commands):
    raw_urls = find_url_evidence(reply, None)
    raw_cmds = find_command_evidence(reply, None)
    lines = ["返事に証拠の無い完了の断定があります。", "", "【断定】"]
    for c in claims[:5]:
        lines.append("- 「{0}」: {1}".format(c["phrase"], c["sentence"]))
    if raw_urls or raw_cmds:
        lines.append("")
        lines.append("書かれた URL・コマンドは、この会話のツールの入出力に出てこないので証拠にしていません: "
                     + ", ".join((raw_urls + raw_cmds)[:5]))
    lines += [
        "",
        "次のどれかを返事に入れてから終えること:",
        "- GitHub の PR、コミット、CI（Actions の実行）の URL。ツールで得たものに限る",
        "- 実際に打ったコマンドとその出力（コードブロックの中に「$ コマンド」の行と、次の行から出力）",
        "確かめていないなら、その文に「未確認」と書く。ほかの AI の報告をそのまま断定にしない。",
    ]
    return "\n".join(lines)


def is_disabled(env=None):
    env = os.environ if env is None else env
    return (env.get(OFF_ENV) or "").strip().lower() in ("off", "0", "false", "no")


def stop_decision(transcript_path, stop_hook_active, env=None, last_message=""):
    """戻り値: (止めるか, 理由文)。stop_hook_active のときは止めない（同じ返事を何度も差し戻さないため）。

    会話の記録は遅れて書かれるので、最後の文がまだ入っていないことがある。last_message は、
    Claude Code がフックに渡す最後の文（last_assistant_message）。
    """
    if stop_hook_active or is_disabled(env):
        return False, ""
    if not transcript_path or not os.path.isfile(transcript_path):
        return False, ""
    reply, corpus, commands = read_transcript(transcript_path)
    if last_message and last_message.strip() not in reply:
        reply += "\n" + last_message
    block, claims, _ = check_reply(reply, corpus, commands)
    return (True, build_reason(claims, reply, corpus, commands)) if block else (False, "")


def main():
    """手で返事を検査する： python3 report-check/report_evidence.py < reply.txt

    会話の記録と突き合わせないので、URL・コマンドは書いてあれば数える。差し戻しなら終了コード1。
    """
    reply = sys.stdin.read()
    block, claims, evidence = check_reply(reply)
    if block:
        print(build_reason(claims, reply, None, None))
        return 1
    print("通過: 断定 {0} 件、証拠 {1} 件".format(len(claims), len(evidence)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
