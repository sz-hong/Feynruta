"""工作單元的資料型別與動作去重（ADR-0001 §5.2、SPEC-EXP-SYNC §4）。G01 擁有；給 lab-engine 使用的穩定 API。

- `LabPlan`：狀態機「規劃」的結果。Hub 依序 writes(tx) → commit → apply() → 送 reply → outbound()。
- `ActionLedger`：記憶體去重帳本，鍵 (session_id, username, action_id)；資料表部分見
  `UnitOfWork.record_lab_action`（Hub 在同一筆交易寫入）。
- `payload_hash`：JCS（RFC 8785）正規化後的 SHA-256 十六進位。
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Optional

from shared.protocol import ErrorCode, ProtocolError

from .base import Outbound


def _nothing(*_args) -> None:
    return None


def _no_outbound() -> list[Outbound]:
    return []


@dataclass(frozen=True)
class LabPlan:
    """ADR-0001 §5.2。

    reply：給請求者的 RESULT payload（伺服器端轉移為 {}）。
    writes(tx)：把存檔、證據等寫進 tx（`backend.store.db.UnitOfWork`）；不得讀資料庫、不得改正式狀態。
        EXP_LAB 的 `events` 紀錄與 `exp_lab_actions` 已處理動作由 Hub 寫入，writes 不要重寫。
    apply()：交易成功後才呼叫；只做指派（換入工作副本、設定計數），不得拋例外。
    outbound()：apply 之後才呼叫，依新狀態組裝通知（組員一律逐一 to_user）。
    users：這筆 plan 結算到誰的學習資料（選填）。伺服器端轉移撞 Conflict 時 Hub 只為這些人重讀；
        空的就重讀房內所有玩家（ADR-0001 §10）。
    """
    reply: dict
    writes: Callable[[Any], None]
    apply: Callable[[], None]
    outbound: Callable[[], list[Outbound]]
    users: tuple = ()

    @classmethod
    def noop(cls) -> "LabPlan":
        """空的 plan（例如已結算、重複觸發）：Hub 不開交易、不送任何訊息。"""
        return _NOOP

    @property
    def is_noop(self) -> bool:
        return self is _NOOP


_NOOP = LabPlan(reply={}, writes=_nothing, apply=_nothing, outbound=_no_outbound)


# ---------------------------------------------------------------------- JCS（RFC 8785）與雜湊

def _num(x: float) -> str:
    if isinstance(x, bool):
        raise TypeError
    if isinstance(x, int):
        return str(x)
    if not math.isfinite(x):
        raise ValueError("JCS does not allow NaN or Infinity")
    if x == 0:
        return "0"
    if x.is_integer() and abs(x) < 1e21:
        return str(int(x))
    r = repr(x)                         # Python 的最短往返表示；指數格式改成 ECMAScript 的寫法
    if "e" in r:
        mant, exp = r.split("e")
        exp_i = int(exp)
        return f"{mant}e{'+' if exp_i > 0 else '-'}{abs(exp_i)}"
    return r


def jcs(value: Any) -> str:
    """JSON Canonicalization Scheme：鍵以 UTF-16 code unit 排序、無空白、數字用 ECMAScript 格式。"""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _num(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(jcs(v) for v in value) + "]"
    if isinstance(value, dict):
        items = sorted(((str(k), v) for k, v in value.items()), key=lambda kv: kv[0].encode("utf-16-be"))
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + jcs(v) for k, v in items) + "}"
    raise TypeError(f"not JSON: {type(value).__name__}")


# W2d 之後才加的選填欄位：沒帶（None）就不進雜湊，既有 action 的雜湊不變（帳本裡的舊列仍能去重）
HASH_IF_PRESENT = frozenset({"text", "user"})


def payload_hash(payload: Any) -> str:
    """SPEC-EXP-SYNC §4.1 第 3 點：pydantic 模型先 model_dump(mode="json")（補齊預設值），剔除 req_id，
    再取 JCS 的 SHA-256 十六進位。"""
    if hasattr(payload, "model_dump"):
        payload = payload.model_dump(mode="json")
    data = {k: v for k, v in dict(payload).items()
            if k != "req_id" and not (k in HASH_IF_PRESENT and v is None)}
    return hashlib.sha256(jcs(data).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------- 去重帳本（§4.2）

def encode_payload(payload: dict) -> str:
    """RESULT payload 的 JSON 文字：與 Hub 送出時（main.encode、starlette send_json）同一格式。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def result_text(req_id, payload_text: str) -> str:
    """與 encode(result(req_id, payload)) 相同的文字（payload_text＝encode_payload(payload)）。"""
    return f'{{"type":"RESULT","req_id":{json.dumps(req_id)},"payload":{payload_text}}}'


class ActionLedger:
    """本場次已成功的動作：(username, action_id) → (payload_hash, 原 RESULT payload 的 JSON 文字)。

    只記成功的動作：驗證錯誤、STALE_REVISION、STORAGE_RETRY 一律不 record，所以同 action_id 重送視為新動作。
    房間不跨重啟存活，重啟後不需要從資料表重建（§2.1）。
    W5.16：每一筆存成一個字串（不可變、GC 不追蹤、不必 deepcopy）。QA 50 房：每筆約 7 KB 的小 dict 整個場次都留著，
    gen-2 GC 的暫停跟著追蹤的物件數變長。記憶體約為「本場次成功動作數 × 編碼後的 RESULT 大小」。"""

    def __init__(self, session_id: Optional[int] = None) -> None:
        self.session_id = session_id
        self._done: dict[tuple[str, str], tuple[str, str]] = {}

    def __len__(self) -> int:
        return len(self._done)

    def check_text(self, username: str, action_id: str, digest: str) -> Optional[str]:
        """新動作回 None；同雜湊回原 payload 的 JSON 文字；同 id 不同雜湊拋 INVALID_MESSAGE。"""
        hit = self._done.get((username, action_id))
        if hit is None:
            return None
        if hit[0] != digest:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "action_id reused")
        return hit[1]

    def check(self, username: str, action_id: str, digest: str) -> Optional[dict]:
        """同 check_text，但回原結果的 dict（每次新的一份）。"""
        text = self.check_text(username, action_id, digest)
        return None if text is None else json.loads(text)

    def record(self, username: str, action_id: str, digest: str, result: dict) -> str:
        """記下原結果（此刻的內容；之後改 result 不影響帳本）；回傳它的 JSON 文字（Hub 拿來送第一次的 RESULT）。"""
        text = encode_payload(result)
        self._done[(username, action_id)] = (digest, text)
        return text

    @staticmethod
    def replay(req_id, text: str) -> str:
        """重送的 RESULT 文字：原 payload 加 "duplicate": true（§4.2），與 encode(result(req_id, {**原, "duplicate": True}))
        相同。原 payload 已有 duplicate 鍵時照 dict 的規則（位置不變、值換掉）。"""
        if text == "{}":
            body = '{"duplicate":true}'
        elif '"duplicate"' in text and "duplicate" in json.loads(text):
            body = encode_payload({**json.loads(text), "duplicate": True})
        else:
            body = text[:-1] + ',"duplicate":true}'
        return result_text(req_id, body)
