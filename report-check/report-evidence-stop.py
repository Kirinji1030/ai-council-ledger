#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Claude Code の Stop フック。最後の返事の完了の断定に証拠が無ければ、1回だけ差し戻す。

判定は report_evidence.py。入力が壊れているときや例外のときは止めずに通す。
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    try:
        data = json.loads(sys.stdin.read())
        import report_evidence
        block, reason = report_evidence.stop_decision(
            data.get("transcript_path"), bool(data.get("stop_hook_active")),
            last_message=str(data.get("last_assistant_message") or ""))
    except Exception:
        return 0
    if block:
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
