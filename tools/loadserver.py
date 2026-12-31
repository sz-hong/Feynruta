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
ENV_TXLOG = "FEYNRUTA_LOADTEST_TXLOG"               # 1：每筆寫入交易的分解（qa W5 診斷；包住 hub.db 的實例方法）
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
            if body.get("persist"):                      # W6-10 重啟驗收：隨下一筆交易寫進存檔（SIGKILL 後也在）
                room.game._saves.append((user, p.save()))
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

    @app.post("/_loadtest/boss_peek")
    async def boss_peek(body: dict, authorization: Optional[str] = Header(default=None)):
        """W6-10 重啟驗收（只讀）：本人的體力、燈火，與他所在（或還原後）的關主戰公開狀態；不含題目與答案。"""
        check(authorization)
        user = str(body.get("user", ""))
        room = hub.lobby.room_of(user)
        g = getattr(room, "game", None) if room is not None else None
        p = (getattr(g, "players", None) or {}).get(user) if g is not None else None
        if p is None:
            return {"on_island": False}
        async with hub._room_lock(room):
            b = (getattr(g, "battles", None) or {}).get(str(body.get("encounter_id", "")))
            out = {"on_island": True, "room": room.code, "hp": p.hp, "lights": p.lights,
                   "current": (p.current or {}).get("encounter_id"), "online": user not in g.disconnected}
            if b is not None:
                out["battle"] = {"battle_id": b.get("battle_id"), "round": b["round"], "hp": b["hp"],
                                 "over": bool(b["over"]), "alive": sorted(b["alive"]), "answered": sorted(b["answered"]),
                                 "out": sorted(b.get("out") or ())}
            return out

    @app.post("/_loadtest/set_hp")
    async def set_hp(body: dict, authorization: Optional[str] = Header(default=None)):
        """W6-10 重啟驗收：把本人的體力設成 body.hp（1 以上），隨下一筆交易寫進存檔（只為了讓「被擊倒」快一點發生）。"""
        check(authorization)
        user = str(body.get("user", ""))
        room = _island(user)
        async with hub._room_lock(room):
            p = room.game.players.get(user)
            if p is None:
                raise HTTPException(status_code=409, detail="user is not on an extension island")
            p.hp = max(1, min(int(body.get("hp", p.hp)), p.hp_max))
            room.game._saves.append((user, p.save()))
        return {"hp": p.hp}

    @app.post("/_loadtest/room_of")
    async def room_of(body: dict, authorization: Optional[str] = Header(default=None)):
        """錯誤現場（JOIN_ROOM／等 EXP_WORLD 逾時）：Hub 認為這位玩家在哪一房、是否連線、是否在寬限期（只讀）。"""
        check(authorization)
        user = str(body.get("user", ""))
        room = hub.lobby.room_of(user)
        g = getattr(room, "game", None) if room is not None else None
        grace = hub._grace_room.get(user)
        return {"room": getattr(room, "code", None), "connected": user in hub.connections,
                "grace_room": getattr(grace, "code", None), "grace_task": user in hub.grace_tasks,
                "in_game": bool(g is not None and user in getattr(g, "players", {})),
                "game_disconnected": bool(g is not None and user in getattr(g, "disconnected", ())),
                "members": sorted(getattr(g, "players", {}) or ()) if g is not None else None}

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

    @app.get("/_loadtest/owners")
    async def owners(authorization: Optional[str] = Header(default=None)):
        """記憶體依擁有者（qa W5 診斷）：深度 sizeof，共用 memo，依下列順序先算先得（共用的物件只算一次）。
        只在診斷跑次呼叫：會阻塞事件迴圈數百毫秒。"""
        check(authorization)
        import gc, sys as _sys, types
        seen: set = set()
        skip = (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType)
        stop_ids = {id(getattr(hub, "packs", None)), id(hub)}

        def deep(o, limit=2_000_000) -> int:
            total, stack, n = 0, [o], 0
            while stack and n < limit:
                x = stack.pop()
                i = id(x)
                if i in seen or i in stop_ids or isinstance(x, skip):
                    continue
                seen.add(i); n += 1
                try:
                    total += _sys.getsizeof(x)
                except TypeError:
                    continue
                if isinstance(x, dict):
                    stack.extend(x.keys()); stack.extend(x.values())
                elif isinstance(x, (list, tuple, set, frozenset)) or type(x).__name__ in ("deque", "OrderedDict"):
                    stack.extend(x)
                elif isinstance(x, (str, bytes, int, float, bool)) or x is None:
                    pass
                else:
                    d = getattr(x, "__dict__", None)
                    if d is not None:
                        stack.append(d)
                    for sl in getattr(type(x), "__slots__", ()) or ():
                        if hasattr(x, sl):
                            stack.append(getattr(x, sl))
            return total

        out: dict = {}
        rooms = [r for r in hub.lobby.rooms.values()] if hasattr(hub.lobby, "rooms") else []
        games = [r.game for r in rooms if getattr(r, "game", None) is not None]
        for name, objs in (("load seam (tracemalloc marks)", [marks] if env.get(ENV_TRACE) == "1" else []),
                           ("action_ledger", [getattr(g, "action_ledger", None) for g in games]),
                           ("player eai blobs", [p.eai for g in games for p in getattr(g, "players", {}).values()])):
            out[name] = sum(deep(o) for o in objs if o is not None)
        lh = hub.learning_history
        uh = list({id(h): h for h in list(lh._lru.values()) + list(lh._live.values())}.values())
        for f in ("_win", "_prefix", "_sealed", "_base", "_keys", "_latest"):
            out[f"LearningHistory.{f}"] = sum(deep(getattr(h, f, None)) for h in uh)
        out["LearningHistory users (lru, live)"] = [len(lh._lru), len(lh._live)]
        out["LearningHistory other"] = deep(lh)
        pc, ps = lh._mirror.execute("PRAGMA page_count").fetchone()[0], lh._mirror.execute("PRAGMA page_size").fetchone()[0]
        out["LearningHistory mirror sqlite pages bytes"] = pc * ps
        pl_attr: dict = {}
        for g in games:                                       # 玩家物件，依欄位（eai 已在上面算過）
            for p in getattr(g, "players", {}).values():
                for k, v in vars(p).items():
                    pl_attr[k] = pl_attr.get(k, 0) + deep(v)
        out["player attrs top"] = dict(sorted(pl_attr.items(), key=lambda kv: -kv[1])[:10])
        per_attr: dict = {}
        for g in games:                                       # 其餘的遊戲狀態，依屬性
            for k, v in vars(g).items():
                per_attr[k] = per_attr.get(k, 0) + deep(v)
        out["game attrs top"] = dict(sorted(per_attr.items(), key=lambda kv: -kv[1])[:15])
        hub_attr = {k: deep(v) for k, v in vars(hub).items() if k not in ("packs", "learning_history", "lobby")}
        out["hub attrs top"] = dict(sorted(hub_attr.items(), key=lambda kv: -kv[1])[:10])
        out["counted objects"] = len(seen)
        out["ledger entries"] = sum(len(g.action_ledger) for g in games if hasattr(g, "action_ledger"))
        out["rooms"] = len(games)
        if env.get(ENV_TRACE) == "1":
            import tracemalloc
            out["tracemalloc traced bytes"] = tracemalloc.get_traced_memory()[0]
        out["gc counts"] = gc.get_count()
        with open("/proc/self/status") as f:
            out["proc"] = {l.split(":")[0]: l.split(":")[1].strip() for l in f if l.startswith(("VmRSS", "RssAnon", "RssFile"))}
        return out

    if env.get(ENV_TXLOG) == "1":
        _install_txlog(app, hub, check)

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


def _install_txlog(app, hub, check) -> None:
    """qa W5 診斷：包住 hub.db 的 _write／_commit_async／_run／_record_pause（實例屬性，不改產品碼），
    每筆交易記下標籤、語句數、參數位元組、等 checkpoint、等執行緒、等寫入鎖、執行、回到事件迴圈的延遲、
    期間的 CFS 節流次數與 GC 暫停。GET /_loadtest/txlog?min_ms=… 取回並清空。"""
    import asyncio as _aio, gc, threading, time as _t
    db = hub.db
    T = _t.perf_counter
    log: list = []
    holds: list = []                     # WAL 停寫 (start, end)
    gcs: list = []                       # GC (start, end, gen)
    totals = {"n": 0}
    holder: dict = {}                    # 目前拿著寫入鎖的（標籤、從何時、哪條路）：每筆交易記下它到達時的持有者
    cur = threading.local()
    gc_t0: dict = {}
    last = {"t": 0.0}                    # 上一次取回的時刻：gc_timeline 只回之後的

    def _thr() -> int:
        for f in ("/sys/fs/cgroup/cpu/cpu.stat", "/sys/fs/cgroup/cpu.stat"):
            try:
                with open(f) as fh:
                    for line in fh:
                        if line.startswith("nr_throttled"):
                            return int(line.split()[1])
            except OSError:
                continue
        return -1

    def on_gc(phase, info):
        if phase == "start":
            gc_t0["t"] = T()
        elif "t" in gc_t0:
            gcs.append((gc_t0.pop("t"), T(), info.get("generation")))
            del gcs[:-5000]
    gc.callbacks.append(on_gc)

    stalls: list = []                    # 事件迴圈停頓：(開始 perf, 牆上, 長度 ms)，睡 20 ms 晚醒超過 100 ms 才記
    async def lag_probe():
        while True:
            t = T()
            await _aio.sleep(0.02)
            late = T() - t - 0.02
            if late > 0.1:
                stalls.append((round(t, 3), round(_t.time() - (T() - t), 3), round(late * 1000, 1)))
                del stalls[:-2000]

    probe = {"task": None}               # 第一筆寫入時在 Server 的事件迴圈上啟動（lifespan 由產品碼管）

    orig_stop = db._stop_writes
    def stop_writes():
        ok = orig_stop()
        if ok:
            holder.update({"label": "checkpoint stop-writes", "since": T(), "path": "ckpt"})
        return ok
    db._stop_writes = stop_writes

    orig_record = db._record_pause
    def record_pause(stopped_at):
        holder.clear()
        holds.append((stopped_at, T()))
        del holds[:-5000]
        return orig_record(stopped_at)
    db._record_pause = record_pause

    def _label_ops(ops) -> tuple[str, int, int]:
        tabs = []
        nbytes = 0
        for kind, sql, params in ops:
            w = sql.split()
            verb = w[0].upper() if w else "?"
            tab = next((w[i + 1] for i, x in enumerate(w[:-1]) if x.upper() in ("INTO", "UPDATE", "FROM")), "?")
            tabs.append(f"{verb} {tab}")
            for v in params or ():
                if isinstance(v, (str, bytes)):
                    nbytes += len(v)
        top = sorted(set(tabs))
        return ",".join(top)[:200], len(ops), nbytes

    orig_write = db._write
    async def _write(task, threaded: bool = False):
        """產品的 _write 照舊（W5.16 起爭用時在迴圈上排隊、不換執行緒）；這裡只包住 task 量排隊與執行。"""
        if probe["task"] is None:
            probe["task"] = _aio.get_running_loop().create_task(lag_probe())
        rec = getattr(cur, "rec", None)
        if rec is None:
            rec = {"label": getattr(task, "__qualname__", "task"), "stmts": None, "bytes": None}
        t0 = T(); th0 = _thr()
        rec["holder_at_start"] = ({"label": holder.get("label"), "held_ms": round((t0 - holder["since"]) * 1000, 2),
                                   "path": holder.get("path")} if holder else None)
        wq = getattr(db, "_wq", None)
        if threaded:
            path = "thread"
        elif (wq is not None and len(wq)) or db._lock.locked():
            path = "queued"                              # 產品碼：排進 _wq，由 _drain 在迴圈上做
        else:
            path = "inline"
        rec["queue_len_at_start"] = len(wq) if wq is not None else None
        m: dict = {}

        def timed():
            s1 = T(); m["start"] = s1
            holder.update({"label": rec.get("label"), "since": s1, "path": path})
            try:
                return task()
            finally:
                m["end"] = T()
                holder.clear()
        out = await orig_write(timed, threaded=threaded)
        t2 = T()
        st, en = m.get("start", t2), m.get("end", t2)
        totals["n"] += 1
        rec.update({"t": t0, "total_ms": (t2 - t0) * 1000, "path": path,
                    "queue_wait_ms": (st - t0) * 1000,   # 等 checkpoint 硬上限＋排隊／等鎖（inline 時約 0）
                    "exec_ms": (en - st) * 1000, "resume_ms": (t2 - en) * 1000,
                    "throttled_during": (_thr() - th0) if th0 >= 0 else None, "end": t2})
        log.append(rec)
        del log[:-20000]
        return out
    db._write = _write

    orig_commit_async = db._commit_async
    async def _commit_async(ops):
        lab, n, b = _label_ops(ops)
        cur.rec = {"label": lab, "stmts": n, "bytes": b, "kind": "commit"}
        try:
            return await orig_commit_async(ops)
        finally:
            cur.rec = None
    db._commit_async = _commit_async

    orig_run = db._run
    async def _run(fn, *args, threaded: bool = False):
        cur.rec = {"label": "run:" + getattr(fn, "__qualname__", "?").replace(".<locals>.fn", ""), "stmts": None, "bytes": None, "kind": "run"}
        try:
            return await orig_run(fn, *args, threaded=threaded)
        finally:
            cur.rec = None
    db._run = _run

    @app.get("/_loadtest/txlog")
    async def txlog(min_ms: float = 20.0, authorization: Optional[str] = Header(default=None)):
        check(authorization)
        out = []
        for r in log:
            if r["total_ms"] >= min_ms:
                a, z = r["t"], r["end"]
                r = dict(r)
                r["wal_hold_overlap_ms"] = round(sum(max(0.0, min(z, e) - max(a, s)) for s, e in holds) * 1000, 3)
                r["gc_overlap"] = [(g, round((min(z, e) - max(a, s)) * 1000, 3)) for s, e, g in gcs if s < z and e > a]
                out.append(r)
        n = totals["n"]
        dist = sorted(x["total_ms"] for x in log)
        res = {"n_total": n, "n_logged": len(log), "over": out,
               "p95": dist[int(0.95 * (len(dist) - 1))] if dist else None,
               "gc_pauses_over_10ms": [(round((e - s) * 1000, 2), g) for s, e, g in gcs if e - s > 0.010][-50:],
               "gc_timeline": [(round(s, 3), round((e - s) * 1000, 2), g) for s, e, g in gcs if e - s > 0.005 and s > last["t"]],
               "now": T(),
               "wall": _t.time(),
               "loop_stalls": [x for x in stalls if x[0] > last["t"]],
               "wal_holds_ms": [round((e - s) * 1000, 2) for s, e in holds][-50:]}
        log.clear()
        last["t"] = T()
        return res
