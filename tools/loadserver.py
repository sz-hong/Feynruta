"""壓力測試專用的 Server 啟動器（SPEC-EXP-SYNC §11.1、§11.4）。**不是**正式環境的進入點。

    FEYNRUTA_LOADTEST_SEAM=1 FEYNRUTA_LOADTEST_TOKEN=<至少 16 字> FEYNRUTA_FAKE_AI=off|fast|timeout|saturate \\
        python -m uvicorn tools.loadserver:app --factory --port 8000 --ws-max-size 65536

為什麼要另外一個啟動器（W3 qa-load）：
- 活動村民在第三區，要先打倒兩位關主；壓測只量實驗，所以需要「把第一、二區的門設為已開」。遠端 Client 做不到，
  所以這裡提供一個只在壓測用的接縫：`POST /_loadtest/open_gates`。
- FakeAI 的四種模式（§11.1：關閉、快速 50 ms、逾時、滿載）只能在自架 Server 以環境變數設定（§11.4）。
  正式的 `backend.main._make_ai` 只有 off／fake／claude，所以由這裡把 FakeAI 傳進 `create_app(ai_backend=...)`。

安全性（為什麼正式設定不可能打開）：
1. 接縫只存在這個檔案；正式環境跑的是 `uvicorn backend.main:app`，`backend/` 從不 import `tools`；
   Dockerfile 也只複製 backend／shared／content，映像檔裡根本沒有這個檔案。
2. 就算有人誤用這個啟動器，沒有 `FEYNRUTA_LOADTEST_SEAM=1` 或 token 少於 16 字就拒絕啟動；
   每個 `/_loadtest/*` 端點都要 `Authorization: Bearer <FEYNRUTA_LOADTEST_TOKEN>`。
測試：backend/tests/test_flow_loadseam.py。
"""
from __future__ import annotations

import asyncio
import hmac
import os
from typing import Mapping, Optional

from fastapi import FastAPI, Header, HTTPException

ENV_FLAG = "FEYNRUTA_LOADTEST_SEAM"
ENV_TOKEN = "FEYNRUTA_LOADTEST_TOKEN"
ENV_AI = "FEYNRUTA_FAKE_AI"
ENV_TRACE = "FEYNRUTA_LOADTEST_TRACEMALLOC"         # 1：開 /_loadtest/memtop（只用於找記憶體成長）
ENV_SQLITE = "FEYNRUTA_LOADTEST_SQLITE"           # default｜wal（只用於剖析）
AI_MODES = ("off", "fast", "timeout", "saturate")
GATES = {"z0-boss", "z1-boss"}


class SaturatedAI:
    """§11.1「FakeAI 滿載（不回應，佇列填滿）」：每個呼叫都不回應，直到 AIRunner 自己的逾時。"""

    def __init__(self) -> None:
        self.calls = 0
        self._never = asyncio.Event()

    async def call(self, kind: str, data: dict, timeout: float = 0) -> dict:
        self.calls += 1
        await self._never.wait()
        raise AssertionError("unreachable")


class DelayedAI:
    """FakeAI 的預設輸出，延遲 delay 秒；只計次數，不像 backend.ai.fake.FakeAI 保存每次的輸入（那會讓 RSS 一直長）。"""

    def __init__(self, delay: float) -> None:
        self.delay, self.calls = delay, 0

    async def call(self, kind: str, data: dict, timeout: float = 0) -> dict:
        from backend.ai.fake import default_output
        self.calls += 1
        await asyncio.sleep(self.delay)
        return default_output(kind, data)


def make_ai(mode: str):
    if mode == "off":
        return None
    if mode == "fast":
        return DelayedAI(0.05)                       # §11.1「FakeAI 快速（50 ms）」
    if mode == "timeout":
        return DelayedAI(120.0)                      # 比 AIRunner 的逾時（15–30 秒）長：每次都逾時
    if mode == "saturate":
        return SaturatedAI()
    raise SystemExit(f"{ENV_AI} must be one of {AI_MODES}, got {mode!r}")


def _rss_mb() -> Optional[float]:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return None


def _answer(cur: dict):
    """目前題目的正解（題面還收著：None）。"""
    if cur.get("question") is None:
        return None
    if cur.get("boss_mode") == "compose":
        return list(cur["compose_answers"][0])
    key, qt = cur["key"], cur["qtype"]
    if qt in ("quiz", "scenario"):
        return key["answer"]
    if qt == "fog":
        return {"sentence_id": key["error_id"], "choice": key["correct_choice"]}
    if qt == "chain":
        return key["order"]
    return key["answer_card"]["content"]


def build_app(env: Optional[Mapping[str, str]] = None) -> FastAPI:
    env = os.environ if env is None else env
    if env.get(ENV_FLAG) != "1":
        raise SystemExit(f"tools.loadserver is a load-test launcher; set {ENV_FLAG}=1 to use it (never in production)")
    token = env.get(ENV_TOKEN, "")
    if len(token) < 16:
        raise SystemExit(f"{ENV_TOKEN} must be at least 16 characters")
    mode = env.get(ENV_AI, "off")

    from backend.config import get_settings
    from backend.main import create_app

    settings = get_settings()
    settings.exp_ai_enabled = True
    backend = make_ai(mode)
    if backend is None:
        settings.ai = "off"
    app = create_app(settings, ai_backend=backend)
    hub = app.state.hub
    if env.get(ENV_SQLITE, "default") == "wal":
        # 只為了剖析（W3 qa-load）：比較 SQLite rollback journal＋synchronous=FULL（產品預設）與 WAL＋NORMAL。
        # 不是產品設定；產品要不要改由 backend-core 決定。
        connect = hub.db._connect

        def connect_wal():
            first = hub.db._conn is None
            conn = connect()
            if first:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
            return conn
        hub.db._connect = connect_wal
    elif env.get(ENV_SQLITE, "default") != "default":
        raise SystemExit(f"{ENV_SQLITE} must be default or wal")
    app.state.loadtest_ai = backend

    def check(authorization: Optional[str]) -> None:
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
            raise HTTPException(status_code=401, detail="bad loadtest token")

    @app.post("/_loadtest/open_gates")
    async def open_gates(body: dict, authorization: Optional[str] = Header(default=None)):
        """把 body.user 所在擴充房的第一、二區關主設為已打倒（只為了把負載集中在實驗）。"""
        check(authorization)
        room = hub.lobby.room_of(str(body.get("user", "")))
        if room is None or room.game is None or not hasattr(room.game, "opened") or not hub.exp_ai_of(room):
            raise HTTPException(status_code=409, detail="user is not on an extension island")
        async with hub._room_lock(room):
            room.game.opened |= GATES
        return {"opened": sorted(room.game.opened)}

    @app.post("/_loadtest/reset_round")
    async def reset_round(body: dict, authorization: Optional[str] = Header(default=None)):
        """--no-room-churn（qa W5）：同一座島上再做一輪，不離房重建。§11.2 的循環只寫實驗本身；換島的
        CREATE_ROOM／JOIN_ROOM／LEAVE_ROOM 是工具加的。這裡把房內每人本島的個人紀錄清回 idle（換島時
        新的 pending 鍵也是空的），body.boss 給了就把那位關主改回沒打倒（--g08-traffic 每輪要打一場）。"""
        check(authorization)
        room = _island(str(body.get("user", "")))
        enc_id, boss = str(body.get("encounter_id", "")), body.get("boss")
        async with hub._room_lock(room):
            g = room.game
            cleared, skipped = 0, []
            for p in g.players.values():
                if p.current is not None:                        # 還在遭遇裡：不動它的紀錄，回報給工具
                    skipped.append({"user": p.user, "current": {k: p.current.get(k) for k in ("encounter_id", "kind", "lab_id")}
                                    if isinstance(p.current, dict) else str(p.current)})
                    continue
                # 換島時新的 pending 鍵整組是空的；這裡清掉本島整組（組員跟著組的題目，不一定是自己的 activity_for）
                pend = p.eai.get("pending") or {}
                cleared += len(pend.get(g._pkey()) or {})
                if pend.get(g._pkey()):                          # 換成新的 dict：寫入時複製的實驗計畫可能共用舊的
                    p.eai = {**p.eai, "pending": {**pend, g._pkey(): {}}}
                # 同 Player.move_to_island 換島時清的三項（不改 island：存檔與燈火照舊）；一樣換成新的物件
                p.done, p.attempts, p.talk_bonus = set(), {}, set()
            if boss:
                g.opened.discard(str(boss))
                b = g.battles.get(str(boss))
                if b is not None and b.get("over"):
                    g.battles.pop(str(boss), None)
        return {"cleared": cleared, "skipped": skipped}

    def _island(user: str):
        room = hub.lobby.room_of(user)
        if room is None or room.game is None or not hasattr(room.game, "opened") or not hub.exp_ai_of(room):
            raise HTTPException(status_code=409, detail="user is not on an extension island")
        return room

    @app.post("/_loadtest/boss_ready")
    async def boss_ready(body: dict, authorization: Optional[str] = Header(default=None)):
        """--g08-traffic：讓 body.zone 的關主可以挑戰（boss_ready：全隊這一區燈火 ≥ 6），不必先打一般遭遇。"""
        check(authorization)
        user = str(body.get("user", ""))
        room = _island(user)
        zone = int(body.get("zone", 0))
        async with hub._room_lock(room):
            p = room.game.players.get(user)
            if p is None:
                raise HTTPException(status_code=409, detail="user is not on an extension island")
            p.zone_lights[zone] = max(p.zone_lights.get(zone, 0), 6)
            opened = any(e.zone == zone and e.kind == "boss" and e.encounter_id in room.game.opened
                         for e in room.game.world.encounters.values())
        return {"zone": zone, "opened": opened}            # 沿用存檔的島：這一區的關主可能已經打倒

    @app.post("/_loadtest/boss_state")
    async def boss_state(body: dict, authorization: Optional[str] = Header(default=None)):
        """--g08-traffic：本人這一回合的狀態與正解（同 backend/tests/flow_harness.Oracle；只給壓測 Client）。"""
        check(authorization)
        user = str(body.get("user", ""))
        room = _island(user)
        async with hub._room_lock(room):
            p = room.game.players.get(user)
            cur = p.current if p is not None else None
            b = cur.get("battle") if cur else None
            if not b or b["over"]:
                return {"in_battle": False}
            m = (b.get("modes") or {}).get(user)
            return {"in_battle": True, "round": b["round"] + 1, "mode": m["state"] if m else None,
                    "answered": user in b["answered"], "alive": user in b["alive"],
                    "waiting": len([u for u in b["alive"] if u not in b["answered"]]), "answer": _answer(cur)}

    if env.get(ENV_TRACE) == "1":
        # 只為了找記憶體成長（W3 qa-load）：tracemalloc 很慢，量延遲的跑次不要開
        import tracemalloc
        tracemalloc.start(8)
        marks: dict = {}

        @app.get("/_loadtest/memtop")
        async def memtop(n: int = 25, mark: str = "", authorization: Optional[str] = Header(default=None)):
            """mark=base 記下基準；之後的呼叫回傳與基準相比成長最多的配置位置（依檔案:行，含 8 層呼叫堆疊的最上層）。"""
            check(authorization)
            snap = tracemalloc.take_snapshot().filter_traces([tracemalloc.Filter(False, tracemalloc.__file__)])
            if mark == "base" or "base" not in marks:
                marks["base"] = snap
                return {"marked": True}
            diff = snap.compare_to(marks["base"], "traceback")
            return {"top": [{"size_kb": round(d.size_diff / 1024, 1), "count": d.count_diff,
                             "where": [str(f) for f in d.traceback.format()[-8:]]} for d in diff[:n]]}

    @app.post("/_loadtest/pos")
    async def pos(body: dict, authorization: Optional[str] = Header(default=None)):
        """TOO_FAR 現場（qa）：Server 端的位置、最後移動時刻、進行中的遭遇、前線、島的種子與關主座標。"""
        check(authorization)
        user = str(body.get("user", ""))
        room = hub.lobby.room_of(user)
        if room is None or room.game is None or not hasattr(room.game, "players"):
            return {"on_island": False}
        async with hub._room_lock(room):
            g = room.game
            p = g.players.get(user)
            if p is None:
                return {"on_island": False, "room": room.code}
            enc = g.world.encounters.get(str(body.get("encounter_id", "")))
            return {"on_island": True, "room": room.code, "x": p.x, "z": p.z, "now": g.clock(),
                    "last_move": p.last_move, "current": (p.current or {}).get("encounter_id"),
                    "in_peer": bool(g.in_peer(user)), "frontier": g.frontier(p),
                    "seed": getattr(g.world, "seed", None), "online": sorted(g.online()),
                    "enc": None if enc is None else {"x": enc.x, "z": enc.z, "zone": enc.zone}}

    @app.get("/_loadtest/state")
    async def state(authorization: Optional[str] = Header(default=None)):
        """RSS、還開著的實驗組、收工時仍在進行的場次（--check-db 用來區分「進行中」與「遺漏」）。"""
        check(authorization)
        rooms = list(hub.lobby.rooms.values())
        labs = [lab for rm in rooms if rm.game is not None for lab in getattr(rm.game, "labs", {}).values()]
        return {"rss_mb": _rss_mb(), "rooms": len(rooms),
                "active_labs": sum(1 for lab in labs if lab.phase != "closed"),
                "inflight_sessions": sorted(rm.session_id for rm in rooms if rm.game is not None
                                            and not rm.game.finished and rm.session_id is not None),
                "ai_mode": mode, "ai_calls": getattr(backend, "calls", 0)}

    return app


def app() -> FastAPI:                                  # uvicorn --factory tools.loadserver:app
    return build_app()
