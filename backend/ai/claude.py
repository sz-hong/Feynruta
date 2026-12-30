"""以 Anthropic SDK 呼叫 Claude（specs/ai.md §3）。"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Optional

import anthropic

from .client import FatalAIError, RetryableAIError
from .redact import redact
from .schemas import SCHEMAS

PROMPTS = Path(__file__).parent / "prompts"
EFFORT = {"verify_repair": "medium", "generate_fog": "low", "fib_bluff": "low"}
_REDACT_FIELDS = {"text", "why_wrong", "target_text", "original"}


@lru_cache(maxsize=None)
def load_prompt(kind: str) -> str:
    return (PROMPTS / f"{kind}.md").read_text(encoding="utf-8")


def _redacted(value):
    if isinstance(value, dict):
        return {k: (redact(v) if k in _REDACT_FIELDS and isinstance(v, str) else _redacted(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    return value


class ClaudeAI:
    def __init__(self, client: anthropic.AsyncAnthropic, model: str = "claude-opus-5-5",
                 schemas: Optional[dict] = None, effort: Optional[dict] = None) -> None:
        """schemas、effort：這個實例另外支援的 kind（例如旗標開啟時的 P1_SCHEMAS）；不改模組的表。"""
        self.client = client
        self.model = model
        self.schemas = {**SCHEMAS, **(schemas or {})}
        self.effort = {**EFFORT, **(effort or {})}

    async def call(self, kind: str, data: dict, timeout: float) -> dict:
        schema = self.schemas.get(kind)
        if schema is None:
            raise FatalAIError(f"unknown kind {kind}")
        data = _redacted(data)
        card = data.get("answer_card")
        rest = {k: v for k, v in data.items() if k != "answer_card"}
        system = [{"type": "text", "text": load_prompt(kind)}]
        if card is not None:
            # 答案卡放在 system 前段並快取：同一場次的多次呼叫可命中快取
            system.append({"type": "text", "text": "答案卡：\n" + json.dumps(card, ensure_ascii=False),
                           "cache_control": {"type": "ephemeral"}})
        try:
            response = await self.client.with_options(timeout=timeout, max_retries=0).beta.messages.parse(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": json.dumps(rest, ensure_ascii=False)}],
                output_config={"effort": self.effort[kind]},
                output_format=schema,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except (anthropic.APITimeoutError, anthropic.APIConnectionError, anthropic.RateLimitError,
                anthropic.InternalServerError) as exc:
            raise RetryableAIError(type(exc).__name__) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise RetryableAIError(f"status {exc.status_code}") from exc
            raise FatalAIError(f"status {exc.status_code}") from exc
        except anthropic.APIError as exc:   # 例如輸出解析失敗
            raise FatalAIError(type(exc).__name__) from exc
        if response.stop_reason == "refusal":
            raise FatalAIError("refusal")
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            raise FatalAIError(f"no parsed output ({response.stop_reason})")
        return response.parsed_output.model_dump()
