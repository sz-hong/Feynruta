"""interfaces §4.2、§4.4：AIRunner、FakeAI、redact()。

依規格撰寫（TDD）；不呼叫真正的 Claude API。
"""
from __future__ import annotations

import asyncio
import time

import pytest

from backend.ai.client import (
    MAX_ATTEMPTS,
    TIMEOUTS,
    AIRunner,
    AIUnavailable,
    FatalAIError,
    RetryableAIError,
)
from backend.ai.fake import FakeAI
from backend.ai.redact import redact

MASK = "［已遮蔽］"  # spec: 「［已遮蔽］」（取全形中括號內字串為遮蔽記號）


# ---------------------------------------------------------------- helpers

class Recorder:
    """可自訂每次呼叫行為的 AIBackend；記錄 kind／data／timeout。"""

    def __init__(self, script):
        self.script = list(script)  # 每次呼叫：Exception 實例 → 拋出；("sleep", s) → 睡；dict → 回傳
        self.calls: list[tuple[str, dict, float]] = []

    async def call(self, kind, data, timeout):
        self.calls.append((kind, data, timeout))
        step = self.script.pop(0) if self.script else {"ok": True}
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, tuple) and step[0] == "sleep":
            await asyncio.sleep(step[1])
            if len(step) > 2:
                raise step[2]
            return {"ok": True}
        return step


def retry_log():
    log = []

    async def on_retry(attempt):
        log.append(attempt)

    return log, on_retry


ANSWER_CARD = {
    "concept_id": "c1",
    "points": [
        {"point_id": "p1", "name": "地軸", "content": "地軸傾斜約二十三度", "source": "課本 p.1"},
        {"point_id": "p2", "name": "直射", "content": "陽光直射時比較熱", "source": "課本 p.2"},
        {"point_id": "p3", "name": "公轉", "content": "公轉造成四季變化", "source": "課本 p.3"},
    ],
    "acceptable": ["補充"],
}


# ---------------------------------------------------------------- constants

def test_constants():
    assert MAX_ATTEMPTS == 3
    assert TIMEOUTS == {"verify_repair": 15, "generate_fog": 30, "fib_bluff": 20}
    for exc in (RetryableAIError, FatalAIError, AIUnavailable):
        assert issubclass(exc, Exception)


# ---------------------------------------------------------------- AIRunner

async def test_runner_success_first_try():
    be = Recorder([{"answer": 1}])
    log, on_retry = retry_log()
    out = await AIRunner(be).run("verify_repair", {"x": 1}, on_retry=on_retry)
    assert out == {"answer": 1}
    assert len(be.calls) == 1
    kind, data, timeout = be.calls[0]
    assert kind == "verify_repair" and data == {"x": 1}
    assert 0 < timeout <= TIMEOUTS["verify_repair"]
    assert log == []


async def test_runner_retries_then_succeeds():
    be = Recorder([RetryableAIError("t1"), RetryableAIError("t2"), {"ok": 3}])
    log, on_retry = retry_log()
    out = await AIRunner(be).run("generate_fog", {}, on_retry=on_retry)
    assert out == {"ok": 3}
    assert len(be.calls) == 3
    # spec: 先 await on_retry(下一次的嘗試序號)（2、3），再重試
    assert log == [2, 3]


async def test_runner_gives_up_after_max_attempts():
    be = Recorder([RetryableAIError("a")] * 5)
    log, on_retry = retry_log()
    with pytest.raises(AIUnavailable):
        await AIRunner(be).run("generate_fog", {}, on_retry=on_retry)
    assert len(be.calls) == 3
    assert log == [2, 3]


async def test_runner_custom_max_attempts():
    be = Recorder([RetryableAIError("a")] * 5)
    log, on_retry = retry_log()
    with pytest.raises(AIUnavailable):
        await AIRunner(be, max_attempts=2).run("verify_repair", {}, on_retry=on_retry)
    assert len(be.calls) == 2
    assert log == [2]


async def test_runner_without_on_retry():
    be = Recorder([RetryableAIError("a"), {"done": True}])
    out = await AIRunner(be).run("verify_repair", {})
    assert out == {"done": True}
    assert len(be.calls) == 2


async def test_runner_fatal_not_retried():
    be = Recorder([FatalAIError("bad request"), {"never": True}])
    log, on_retry = retry_log()
    with pytest.raises(AIUnavailable):
        await AIRunner(be).run("generate_fog", {}, on_retry=on_retry)
    assert len(be.calls) == 1
    assert log == []


async def test_runner_total_timeout():
    be = Recorder([("sleep", 2.0)])
    t0 = time.monotonic()
    with pytest.raises(AIUnavailable):
        await AIRunner(be, timeouts={"generate_fog": 0.2}).run("generate_fog", {})
    assert time.monotonic() - t0 < 1.5


async def test_runner_total_timeout_spans_retries():
    """總時間從第一次呼叫起算，不是每次重新計時。"""
    err = RetryableAIError("slow")
    be = Recorder([("sleep", 0.15, err), ("sleep", 0.15, err), ("sleep", 0.15)])
    t0 = time.monotonic()
    with pytest.raises(AIUnavailable):
        await AIRunner(be, timeouts={"verify_repair": 0.25}).run("verify_repair", {})
    assert time.monotonic() - t0 < 1.0
    assert len(be.calls) <= 2


async def test_runner_passes_remaining_seconds():
    err = RetryableAIError("slow")
    be = Recorder([("sleep", 0.2, err), {"ok": 1}])
    out = await AIRunner(be, timeouts={"generate_fog": 2.0}).run("generate_fog", {})
    assert out == {"ok": 1}
    t1 = be.calls[0][2]
    t2 = be.calls[1][2]
    assert 0 < t1 <= 2.0
    # spec: 傳給 backend.call 的 timeout 是剩餘秒數
    assert t2 < t1
    assert t2 <= 2.0 - 0.15


async def test_runner_default_timeouts_used():
    be = Recorder([{"ok": 1}])
    await AIRunner(be).run("generate_fog", {})
    assert be.calls[0][2] <= TIMEOUTS["generate_fog"]
    assert be.calls[0][2] > TIMEOUTS["verify_repair"]  # 不是用別的 kind 的逾時


async def test_runner_unknown_kind():
    be = Recorder([{"ok": 1}])
    with pytest.raises(AIUnavailable):
        await AIRunner(be).run("no_such_kind", {})


async def test_runner_with_fake_backend():
    fake = FakeAI(fail_times=2)
    log, on_retry = retry_log()
    out = await AIRunner(fake).run("verify_repair", {"items": [{"key": "k1", "text": "地軸傾斜"}]}, on_retry=on_retry)
    assert out["items"][0]["verdict"] == "ok"
    assert log == [2, 3]
    assert len(fake.calls) == 3


async def test_runner_with_fake_backend_all_fail():
    fake = FakeAI(fail_times=3)
    with pytest.raises(AIUnavailable):
        await AIRunner(fake).run("verify_repair", {"items": [{"key": "k1", "text": "地軸傾斜"}]})
    assert len(fake.calls) == 3


# ---------------------------------------------------------------- FakeAI

async def test_fake_records_calls():
    canned = {"items": [{"key": "k1", "verdict": "wrong", "why_ok": False, "too_similar": False}]}
    fake = FakeAI(responses={"verify_repair": canned})
    data = {"items": [{"key": "k1", "text": "地軸傾斜"}]}
    out = await fake.call("verify_repair", data, 10)
    assert out == canned
    assert fake.calls == [("verify_repair", data)]


async def test_fake_callable_response():
    seen = []

    def resp(data):
        seen.append(data)
        return {"items": [{"key": it["key"], "verdict": "partial", "why_ok": False, "too_similar": False} for it in data["items"]]}

    fake = FakeAI(responses={"verify_repair": resp})
    out = await fake.call("verify_repair", {"items": [{"key": "k1", "text": "地軸傾斜"}]}, 5)
    assert out["items"][0]["verdict"] == "partial"
    assert seen and seen[0]["items"][0]["key"] == "k1"


async def test_fake_fail_times_retryable():
    fake = FakeAI(fail_times=2)
    data = {"items": [{"key": "k1", "text": "地軸傾斜"}]}
    for _ in range(2):
        with pytest.raises(RetryableAIError):
            await fake.call("verify_repair", data, 5)
    out = await fake.call("verify_repair", data, 5)
    assert out["items"][0]["verdict"] == "ok"
    assert len(fake.calls) == 3


async def test_fake_fatal():
    fake = FakeAI(fail_times=1, fatal=True)
    data = {"items": [{"key": "k1", "text": "地軸傾斜"}]}
    with pytest.raises(FatalAIError):
        await fake.call("verify_repair", data, 5)
    out = await fake.call("verify_repair", data, 5)
    assert out["items"][0]["verdict"] == "ok"


async def test_fake_delay():
    fake = FakeAI(delay=0.2)
    t0 = time.monotonic()
    await fake.call("verify_repair", {"items": [{"key": "k1", "text": "地軸傾斜"}]}, 5)
    assert time.monotonic() - t0 >= 0.18


async def test_fake_default_verify_repair():
    fake = FakeAI()
    items = [
        {"key": "k1", "concept_id": "c1", "point_id": "p1", "chain": False, "text": "修好", "why_wrong": "因為",
         "original": "錯", "point_content": "地軸傾斜約二十三度"},
        {"key": "k2", "concept_id": "c1", "point_id": None, "chain": True, "text": "修好", "why_wrong": None,
         "original": "錯", "point_content": None},
    ]
    out = await fake.call("verify_repair", {"items": items}, 15)
    got = {it["key"]: it for it in out["items"]}
    assert set(got) == {"k1", "k2"}
    for it in got.values():
        assert it["verdict"] == "ok" and it["why_ok"] is True and it["too_similar"] is False


async def test_fake_default_generate_fog():
    fake = FakeAI()
    data = {
        "concept_id": "c1",
        "answer_card": ANSWER_CARD,
        "misconceptions": [{"id": "m1", "wrong": "夏天比較熱是因為地球離太陽近", "correct": "是因為陽光直射"},
                           {"id": "m2", "wrong": "錯二", "correct": "對二"}],
        "stage": "novice",
    }
    out = await fake.call("generate_fog", data, 30)
    sents = out["sentences"]
    assert len(sents) == 3
    errors = [s for s in sents if s["is_error"]]
    assert len(errors) == 1
    assert errors[0]["text"] == "夏天比較熱是因為地球離太陽近"
    assert errors[0]["misconception"] == "m1"
    good = sorted(s["text"] for s in sents if not s["is_error"])
    assert good == sorted(["地軸傾斜約二十三度", "陽光直射時比較熱"])
    rc = out["reason_choices"]
    assert len(rc) == 3
    assert rc[0] == "是因為陽光直射"
    assert rc[2] == "其實沒有錯"
    # spec: 「另一條重點的 content」——不指定是哪一條，只要是答案卡中的重點內容
    assert rc[1] in {p["content"] for p in ANSWER_CARD["points"]}
    assert out["correct_choice"] == 0


# ---------------------------------------------------------------- redact

@pytest.mark.parametrize("pii", [
    "0912345678",
    "0912-345-678",
    "0912 345 678",
    "A123456789",
    "B223456789",
    "student.one@example.com",
])
def test_redact_masks_pii(pii):
    text = f"我的資料是{pii}，請保密"
    out = redact(text)
    assert pii not in out
    assert MASK in out
    assert out.startswith("我的資料是") and out.endswith("，請保密")


def test_redact_multiple():
    out = redact("電話0912345678，信箱a@b.com，身分證A123456789")
    assert out.count(MASK) == 3
    for s in ("0912345678", "a@b.com", "A123456789"):
        assert s not in out


@pytest.mark.parametrize("text", [
    "地軸傾斜約 23.5 度",
    "因為公轉所以有四季",
    "x = 1234567",
    "A323456789",  # spec: 身分證字號（1 英文 + 1/2 + 8 數字）；第二碼 3 不符合
])
def test_redact_leaves_normal_text(text):
    assert redact(text) == text
