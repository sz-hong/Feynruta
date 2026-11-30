"""以真實 Claude 跑提示詞測試輸入並列出結果，供人工檢查（specs/ai.md §5）。

需要 ANTHROPIC_API_KEY；不屬於自動測試。用法：
    python -m backend.ai.eval_prompts [verify_bridge|verify_repair|judge_question|generate_fog ...]
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import anthropic

from .claude import ClaudeAI
from .client import TIMEOUTS, AIRunner, AIUnavailable

CASES = Path(__file__).parent / "prompts" / "cases"


async def main(kinds: list[str]) -> int:
    runner = AIRunner(ClaudeAI(anthropic.AsyncAnthropic(max_retries=0),
                               os.environ.get("FEYNRUTA_AI_MODEL", "claude-opus-5-5")))
    failures = 0
    for kind in kinds:
        for case in json.loads((CASES / f"{kind}.json").read_text(encoding="utf-8")):
            print(f"\n=== {kind}：{case['name']} ===")
            try:
                out = await runner.run(kind, case["data"])
                print(json.dumps(out, ensure_ascii=False, indent=1))
            except AIUnavailable as exc:
                failures += 1
                print(f"失敗（將使用備案）：{exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:] or list(TIMEOUTS))))
