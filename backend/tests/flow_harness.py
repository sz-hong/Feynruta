"""W3 qa-security：經真的 Hub 與真的 WebSocket 端點（FastAPI TestClient）跑多人流程。

- 每位玩家走 REST 註冊／登入，再以 /ws 連線、送 AUTH；所有遊戲動作都是 WebSocket 訊框。
- 計時用注入的 FakeClock（SPEC-EXP-SYNC §8）：create_app 之後、lifespan 之前把 Hub 的 mono_clock／sleep_until
  換掉，時間只在 `srv.advance()` 時前進，不用真的 sleep。AI 一律 FakeAI（settings.ai = "fake"）。
- 每位玩家錄下自己收到的**每一則**訊框（`u.frames`，跨重連累積），金絲雀檢查逐則掃。
- `Oracle` 只**讀** Server 的記憶體（題目正解、存檔），用來替機器人挑答案與檢查不變量；不改任何狀態。

同步：Hub 對每條連線依序處理訊息（`ws_endpoint` 等 `hub.handle` 結束才收下一則），而 handle 會等廣播送完。
所以送出 A 後再送一則 AUTH 並等到它的 RESULT（`barrier`），A 造成的所有訊框都已在各收件人的佇列裡。
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import anyio
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import client_message

ROOT = Path(__file__).resolve().parents[2]
PACKS = ROOT / "content" / "packs"
PACK = "jh-science-seasons"
LAB_ENC = "z2-villager-1"              # 範例活動 sa-p2-flagpole 固定掛在第三區的 villager-1（SPEC-PACK §1.9）
ITEM = "sa-p2-flagpole"
PREDICT_OK = "inside"                  # rubric shadow_comparison_v1.predict.answer
PREDICT_WRONG = "outside"
EV_ITEM = "sa-p2-ev"
EV_OK = ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]
EV_CONFOUNDED = ["tall@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]
VARIANT_OK = {"sa-p2-bamboo": ["b_09"], "sa-p2-two-poles": ["t_height"]}
VARIANT_WRONG = {"sa-p2-bamboo": ["b_24"], "sa-p2-two-poles": ["t_yes"]}
PROBE_OK = ["m_a"]
PATH = ["a30", "a45", "a60"]            # 早晨 → 正午（parameters.path 的後段）
PASSWORD = "pw-flow-123456"
MAP_SEED = int(os.environ.get("FLOW_MAP_SEED", "1"))   # 地圖序列起點（找地圖相關問題時可換）
WAIT_S = 5.0                            # 真實時間的等待上限（只防實作錯誤時卡住，不是遊戲時間）


class FlowError(AssertionError):
    pass


# 地圖序列的補丁由所有開著的 FlowServer 共用：最新開的那台的序列生效；全部關掉才還原正式的 new_seed。
# 用登記表而不是「各自記住前一個值」：後者只在新的先關時正確，舊的先關會把新的序列留在模組上。
_SEED_OPEN: list = []
_SEED_ORIG: list = []


def _seed_push(srv) -> None:
    from backend.game.expedition import game as game_mod
    if not _SEED_OPEN:
        _SEED_ORIG[:] = [game_mod.new_seed]
    _SEED_OPEN.append(srv)
    game_mod.new_seed = srv._new_seed


def _seed_pop(srv) -> None:
    from backend.game.expedition import game as game_mod
    if srv not in _SEED_OPEN:
        return                                         # 已經關過（重複 close）
    _SEED_OPEN.remove(srv)
    if _SEED_OPEN:
        game_mod.new_seed = _SEED_OPEN[-1]._new_seed
    else:
        game_mod.new_seed = _SEED_ORIG.pop()


class FlowServer:
    """一台 in-process Server：真的 create_app、真的 Database（同一路徑可重建＝重啟）、注入時鐘。"""

    def __init__(self, db_path, clock: Optional[FakeClock] = None, map_seed: int = MAP_SEED, **kw) -> None:
        from backend import main
        from backend.game.expedition import game as game_mod
        self.main = main
        # 地圖固定：正式環境每座新島用 SystemRandom 抽地圖（world.new_seed），測試改成可重複的序列
        # （第 n 座島用 map_seed + n），否則與位置有關的斷言會隨機地圖偶發失敗。close() 還原。
        self._game_mod = game_mod
        seeds = itertools.count(map_seed)
        self._new_seed = lambda rng=None: next(seeds)
        _seed_push(self)
        self.clock = clock or FakeClock()
        self.db_path = str(db_path)
        try:
            self.settings = Settings(db_path=self.db_path, packs_dir=str(PACKS), exp_ai_enabled=True, ai="fake", **kw)
            self.app = main.create_app(self.settings)
        except BaseException:
            _seed_pop(self)                                   # 建構失敗時 close() 不會執行：還原地圖序列，不污染之後的測試
            raise
        self.hub = self.app.state.hub
        self.hub.mono_clock = self.clock
        self.hub.sleep_until = self.clock.sleep_until
        self.clock.busy_checks.append(self._timer_busy)
        self.tc = TestClient(self.app)
        self.tc.__enter__()
        self.users: dict[str, "FlowUser"] = {}
        self.rest_log: list[tuple[str, str, int, str]] = []     # (user, path, status, body) 金絲雀掃描用

    # ------------------------------------------------------------ 時鐘
    def _timer_busy(self) -> bool:
        for room in list(self.hub.lobby.rooms.values()):
            rt = getattr(room, "_timer", None)
            if rt is None:
                continue
            if rt.busy:
                return True
            if rt.task is not None and not rt.task.done() and rt.at is not None and rt.at <= self.clock() \
                    and not self.clock._blocked_on_clock(rt.task):
                return True
        return False

    def advance(self, seconds: float) -> None:
        self.tc.portal.call(self.clock.advance, seconds)
        for u in self.users.values():
            u.drain()

    def settle(self) -> None:
        self.tc.portal.call(self.clock.settle)

    def call(self, fn: Callable, *a):
        """在 Server 的事件迴圈裡執行一個 coroutine function（例如直接讀資料庫）。"""
        return self.tc.portal.call(fn, *a)

    def tick(self) -> None:
        self.tc.portal.call(asyncio.sleep, 0.001)

    # ------------------------------------------------------------ REST
    def register(self, name: str) -> None:
        r = self.tc.post("/auth/register", json={"username": name, "password": PASSWORD})
        assert r.status_code in (201, 409), r.text

    def login(self, name: str) -> str:
        r = self.tc.post("/auth/login", json={"username": name, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["token"]

    def get(self, user: str, path: str, token: Optional[str] = None):
        tok = token if token is not None else self.users[user].token
        r = self.tc.get(path, headers={"Authorization": f"Bearer {tok}"})
        self.rest_log.append((user, path, r.status_code, r.text))
        return r

    def user(self, name: str, connect: bool = True) -> "FlowUser":
        self.register(name)
        u = FlowUser(self, name, self.login(name))
        self.users[name] = u
        if connect:
            u.connect()
        return u

    # ------------------------------------------------------------ Server 端唯讀
    def room_of(self, user: str):
        return self.hub.lobby.room_of(user)

    def game_of(self, user: str):
        room = self.room_of(user)
        return room.game if room is not None else None

    def rows(self, sql: str, *args) -> list[tuple]:
        async def run():
            return [tuple(r) for r in await self.hub.db._run(lambda c: c.execute(sql, args).fetchall())]
        return self.call(run)

    def close(self) -> None:
        try:
            for u in self.users.values():
                u.close()
            self.tc.__exit__(None, None, None)
        finally:
            _seed_pop(self)


def wire(msg_type: str, payload: Optional[dict]) -> dict:
    """The payload the real Client puts on the wire (client_message). A payload the builder refuses, or would change
    by dropping a key, is a deliberately invalid one: sent as written."""
    payload = payload or {}
    try:
        built = client_message(msg_type, payload)["payload"]
    except ValueError:
        return payload
    return built if set(payload) <= set(built) else payload


class FlowUser:
    """一位玩家：一條（可重連的）WebSocket；`frames` 是這位玩家收過的全部訊框。"""

    def __init__(self, srv: FlowServer, name: str, token: str) -> None:
        self.srv, self.name, self.token = srv, name, token
        self.ws = None
        self.frames: list[dict] = []
        self.closed_code: Optional[int] = None
        self._req = itertools.count(1)
        self._cursor = 0                  # take_new() 用
        self.world: Optional[dict] = None

    # ------------------------------------------------------------ 連線
    def connect(self, token: Optional[str] = None) -> dict:
        if token is not None:
            self.token = token
        self.ws = self.srv.tc.websocket_connect("/ws")
        self.ws.__enter__()
        self.closed_code = None
        rid = next(self._req)
        self.ws.send_json({"type": "AUTH", "req_id": rid, "payload": {"token": self.token}})
        return self.reply(rid)

    def disconnect(self) -> None:
        """Client 端關閉（斷線）。等 Server 跑完 on_disconnected。"""
        if self.ws is None:
            return
        self.drain()
        if self.closed_code is not None:                     # Server 已關掉這條連線（被踢）
            self._abandon()
            return
        conn = self.srv.hub.connections.get(self.name)
        try:
            self.ws.send({"type": "websocket.disconnect", "code": 1001})
        except Exception:                                    # noqa: BLE001
            pass
        give_up = time.monotonic() + WAIT_S
        while conn is not None and self.srv.hub.connections.get(self.name) is conn and not conn.kicked:
            if time.monotonic() > give_up:
                raise FlowError(f"{self.name}: server did not process the disconnect")
            self.srv.tick()
        for _ in range(5):
            self.srv.tick()
        self.drain()
        self._abandon()

    def _abandon(self) -> None:
        ws, self.ws = self.ws, None
        if ws is not None:
            try:
                ws.exit_stack.close()
            except BaseException:                            # noqa: BLE001  (session 已關閉)
                pass

    def close(self) -> None:
        if self.ws is not None:
            self.disconnect()

    # ------------------------------------------------------------ 收訊
    def drain(self) -> list[dict]:
        if self.ws is None:
            return []
        ws = self.ws

        async def pull():
            got = []
            while True:
                try:
                    got.append(ws._send_rx.receive_nowait())
                except anyio.WouldBlock:
                    return got
                except (anyio.EndOfStream, anyio.ClosedResourceError):
                    return got

        new = []
        try:
            msgs = self.srv.tc.portal.call(pull)
        except Exception:                                    # noqa: BLE001
            msgs = []
        for m in msgs:
            if m.get("type") == "websocket.send":
                text = m.get("text")
                if text is None:
                    text = m.get("bytes", b"").decode("utf-8")
                f = json.loads(text)
                f["_raw"] = text
                new.append(f)
                if f.get("type") == "EXP_WORLD":
                    self.world = f["payload"]
            elif m.get("type") == "websocket.close":
                self.closed_code = m.get("code", 1000)
        self.frames.extend(new)
        return new

    def wait(self, pred: Callable[[dict], bool], since: int = 0, timeout: float = WAIT_S) -> dict:
        give_up = time.monotonic() + timeout
        while True:
            self.drain()
            for f in self.frames[since:]:
                if pred(f):
                    return f
            if time.monotonic() > give_up:
                raise FlowError(f"{self.name}: frame not found; last: {[x.get('type') for x in self.frames[-15:]]}")
            self.srv.tick()

    def reply(self, rid: int, since: int = 0) -> dict:
        return self.wait(lambda f: f.get("req_id") == rid and f.get("type") in ("RESULT", "ERROR"), since)

    def barrier(self) -> None:
        rid = next(self._req)
        self.ws.send_json({"type": "AUTH", "req_id": rid, "payload": {"token": self.token}})
        self.reply(rid, since=max(0, len(self.frames) - 1))
        for u in self.srv.users.values():
            u.drain()

    # ------------------------------------------------------------ 送訊
    def send_raw(self, obj) -> None:
        if isinstance(obj, str):
            self.ws.send_text(obj)
        else:
            self.ws.send_json(obj)

    def req(self, msg_type: str, payload: Optional[dict] = None, barrier: bool = True) -> dict:
        rid = next(self._req)
        start = len(self.frames)
        self.ws.send_json({"type": msg_type, "req_id": rid, "payload": wire(msg_type, payload)})
        r = self.reply(rid, since=start)
        if barrier:
            self.barrier()
        return r

    def ok(self, msg_type: str, payload: Optional[dict] = None) -> dict:
        r = self.req(msg_type, payload)
        if r["type"] != "RESULT":
            raise FlowError(f"{self.name} {msg_type} {payload} -> {r['payload']}")
        return r["payload"]

    def lab(self, action: str, lab_id: str, action_id: Optional[str] = None, **fields) -> dict:
        payload = {"lab_id": lab_id, "action_id": action_id or uuid.uuid4().hex, "action": action, **fields}
        return self.req("EXP_LAB", payload)

    def lab_ok(self, action: str, lab_id: str, **fields) -> dict:
        r = self.lab(action, lab_id, **fields)
        if r["type"] != "RESULT":
            raise FlowError(f"{self.name} EXP_LAB {action} -> {r['payload']}")
        return r["payload"]

    def move(self, x: float, z: float, heading: float = 0.0) -> None:
        self.srv.advance(0.1)                                # MOVE_INTERVAL 0.05：同一人兩次移動之間要隔一點時間
        self.ws.send_json({"type": "EXP_MOVE", "payload": {"x": x, "z": z, "heading": heading}})
        self.barrier()

    # ------------------------------------------------------------ 查詢
    def of_type(self, t: str, since: int = 0) -> list[dict]:
        self.drain()
        return [f for f in self.frames[since:] if f.get("type") == t]

    def mark(self) -> int:
        self.drain()
        return len(self.frames)

    def encounter(self, enc_id: str) -> dict:
        assert self.world is not None, f"{self.name} has no EXP_WORLD"
        return next(e for e in self.world["encounters"] if e["encounter_id"] == enc_id)

    def last_state(self) -> dict:
        return self.of_type("EXP_STATE")[-1]["payload"]


def raw_text(frames: list[dict]) -> str:
    return "\n".join(f.get("_raw", json.dumps(f, ensure_ascii=False)) for f in frames)


# ====================================================================== 機器人（只送訊框；答案問 Oracle）

class Oracle:
    """唯讀：讀 Server 記憶體裡的正解與存檔，替機器人選答案、替測試檢查不變量。"""

    def __init__(self, srv: FlowServer) -> None:
        self.srv = srv

    def game(self, user: str):
        g = self.srv.game_of(user)
        assert g is not None, f"{user} not in a game"
        return g

    def player(self, user: str):
        return self.game(user).players[user]

    def current(self, user: str) -> Optional[dict]:
        return self.player(user).current

    def answer_for(self, user: str, correct: bool = True):
        cur = self.current(user)
        key, qt = cur["key"], cur["qtype"]
        if qt in ("quiz", "scenario"):
            return key["answer"] if correct else (key["answer"] + 1) % 2
        if qt == "fog":
            return {"sentence_id": key["error_id"], "choice": key["correct_choice"]} if correct else \
                {"sentence_id": "nope", "choice": None}
        if qt == "chain":
            return key["order"] if correct else list(reversed(key["order"]))
        return key["answer_card"]["content"] if correct else "不知道"

    def rec(self, user: str) -> dict:
        p = self.player(user)
        g = self.game(user)
        return ((p.eai.get("pending") or {}).get(g._pkey()) or {}).get(ITEM, {})


def walk_to(u: FlowUser, enc_id: str, dz: float = 1.0) -> None:
    e = u.encounter(enc_id)
    u.move(e["x"], e["z"] + dz)


def land(srv: FlowServer, users: list[FlowUser], fresh: bool = True) -> str:
    """第一人建擴充房（exp_ai_v1），其餘加入（SPEC-EXP-SYNC §5）。回房號。"""
    host = users[0]
    r = host.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": PACK, "team_size": 4, "exp_ai_v1": True,
                                "fresh": fresh})
    assert r["exp_ai"] == 1, r
    code = r["code"]
    host.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in users[1:]:
        u.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "fresh": fresh})
        u.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in users:
        u.barrier()
    return code


def play_encounter(srv: FlowServer, oracle: Oracle, u: FlowUser, enc_id: str, level: int = 3,
                   correct: bool = True) -> dict:
    """一般遭遇（奇花、寶箱、迷霧怪）：走過去 → EXP_INTERACT → EXP_ANSWER；回傳 result。"""
    walk_to(u, enc_id)
    u.ok("EXP_INTERACT", {"encounter_id": enc_id})
    r = u.ok("EXP_ANSWER", {"encounter_id": enc_id, "level": level, "answer": oracle.answer_for(u.name, correct)})
    res = r.get("result") or {}
    if oracle.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})
    return res


def prepare_zone(srv: FlowServer, oracle: Oracle, u: FlowUser, zone: int) -> None:
    """讓這一區的關主可以挑戰（boss_ready：全隊燈火 ≥ 6 或完成 ≥ 3）：用 u 答對兩題押 3 的奇花／寶箱／迷霧怪。"""
    g = oracle.game(u.name)
    cands = [e for e in u.world["encounters"] if e.get("zone") == zone and e["kind"] in ("flower", "chest", "monster")]
    n = 0
    for e in cands:
        if g._boss_ready(g.players[u.name], zone):
            break
        if e["encounter_id"] in g.players[u.name].done:
            continue
        play_encounter(srv, oracle, u, e["encounter_id"], level=3)
        n += 1
    assert g._boss_ready(g.players[u.name], zone), f"zone {zone} boss not ready after {n} encounters"


def fight_boss(srv: FlowServer, oracle: Oracle, users: list[FlowUser], boss_id: str) -> None:
    """關主集合（所有在線者到齊即開戰）→ 每回合每人答對押 3 → 直到勝利（SPEC expedition §6.1、SYNC §9）。"""
    g = oracle.game(users[0].name)
    for u in users:
        walk_to(u, boss_id, dz=1.0)
    for u in users:
        r = u.req("EXP_INTERACT", {"encounter_id": boss_id})
        assert r["type"] == "RESULT", (u.name, r)
    for _ in range(40):
        if boss_id in g.opened:
            break
        for u in users:
            cur = oracle.current(u.name)
            if cur is None or "battle" not in cur or u.name in cur["battle"]["answered"]:
                continue
            if u.name not in cur["battle"]["alive"]:
                continue
            u.ok("EXP_ANSWER", {"encounter_id": boss_id, "level": 3, "answer": oracle.answer_for(u.name)})
    assert boss_id in g.opened, f"{boss_id} not defeated"


def lab_noon(u: FlowUser, lab_id: str, start_rev: int = 0) -> dict:
    """控制者把太陽從早晨轉到正午（L09，每步帶目前 rev）。回最後一則 RESULT payload。"""
    rev, last = start_rev, None
    for v in PATH[1:]:
        last = u.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)
        rev = last["lab"]["controls"]["sun"]["rev"]
    return last


def play_villager(srv: FlowServer, oracle: Oracle, u: FlowUser, enc_id: str, text: Optional[str] = None,
                  level: int = 2) -> dict:
    """一般村民的文字講解（FakeAI verify_repair 判 ok）：RESULT {pending: ai} → EXP_RESULT。回 EXP_RESULT payload。"""
    walk_to(u, enc_id)
    u.ok("EXP_INTERACT", {"encounter_id": enc_id})
    mark = u.mark()
    r = u.ok("EXP_ANSWER", {"encounter_id": enc_id, "level": level,
                            "answer": text if text is not None else oracle.answer_for(u.name)})
    if "result" in r:
        res = r
    else:
        res = u.wait(lambda f: f.get("type") == "EXP_RESULT", since=mark)["payload"]
    u.barrier()
    if oracle.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})
    return res


def to_lab_zone(srv: FlowServer, oracle: Oracle, users: list[FlowUser]) -> None:
    """打倒第一、二區關主，讓所有人能走到第三區的活動村民（P01 守衛：區域已解鎖）。"""
    for z in (0, 1):
        prepare_zone(srv, oracle, users[0], z)
        fight_boss(srv, oracle, users, f"z{z}-boss")
