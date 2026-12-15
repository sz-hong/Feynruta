"""壓力測試：模擬很多玩家同時連線、移動，量測 Server 的延遲與上限。

    python tools/loadtest.py --server https://feynruta.onrender.com --stages 10,25,50 --scenario harbor

情境（--scenario）：
- harbor：每個人都在港口開船。港口會把每一次移動廣播給港口裡的所有人，是最重的情境（N²）。
- expedition：每 4 人一座探險島，在島上走動。移動只廣播給同一座島的人。
- mixed：一半在港口、一半在探險島。
- lab：SPEC-EXP-SYNC §11 的實驗循環。--rooms 間擴充房 × 4 人，每房反覆：建房 → 三人一組做日影實驗
  （group_lab → join → start → predict／observe → move 到正午 → evidence／transfer → leave）、第四人在旁邊走動
  → 離房再開新島（同一座島的委託完成後不能再做，所以每輪換島）。量測 EXP_LAB 的 RESULT 往返 p50／p95／p99、
  非注入錯誤、卡住的組、RSS 成長；--check-db 跑完後查重複與遺漏結算（§11.3）。
  活動村民在第三區，要先打倒兩位關主；這個情境只支援 --inproc（同一個事件迴圈裡啟動 Server，開島後直接把
  第一、二區的門設為已開，只為了把負載集中在實驗；關主戰不在量測範圍）。對遠端 Server 跑會得到 LOCKED。

    python tools/loadtest.py --scenario lab --inproc --rooms 10 --duration 60 --json out.json --check-db

每個階段（--stages）先讓 N 個帳號登入、連上 WebSocket，再一起移動 --duration 秒（預設每秒 10 次，同 Client），
期間每 2 秒送一次 LIST_ROOMS 量往返延遲。最後印出每個階段的：
- 登入時間、成功連線數
- 往返延遲（LIST_ROOMS → RESULT）p50／p95／p99
- 廣播延遲：A 送出移動 → B 收到 A 的新位置
- 每個 Client 每秒收到的訊息數、錯誤與斷線數

測試帳號是 <prefix>0000、<prefix>0001……，第一次執行會註冊，之後重複使用（Server 沒有刪除帳號的功能）。
不會作答，所以不會呼叫 AI、不產生 API 費用。只對自己的 Server 執行。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import statistics
import time
import uuid
from dataclasses import dataclass, field

import httpx
import websockets

PROBE_EVERY = 2.0


@dataclass
class Stats:
    login: list[float] = field(default_factory=list)
    rtt: list[float] = field(default_factory=list)
    fanout: list[float] = field(default_factory=list)
    received: int = 0
    errors: dict[str, int] = field(default_factory=dict)
    disconnects: int = 0
    connected: int = 0

    def err(self, code: str) -> None:
        self.errors[code] = self.errors.get(code, 0) + 1


def pct(xs: list[float], p: float) -> str:
    if not xs:
        return "-"
    xs = sorted(xs)
    return f"{xs[min(len(xs) - 1, int(len(xs) * p))] * 1000:.0f}"


class Player:
    """一個模擬玩家：登入 → WebSocket → 進港口或探險島 → 移動。"""

    sent: dict[tuple[str, float], float] = {}          # (user, heading) → 送出時間，用來算廣播延遲

    def __init__(self, name: str, args, stats: Stats) -> None:
        self.name, self.args, self.stats = name, args, stats
        self.ws = None
        self.rid = 0
        self.pending: dict[int, float] = {}
        self.kind_of: dict[int, str] = {}
        self.ready = asyncio.Event()
        self.pos = (0.0, 0.0)
        self.seq = random.randrange(5000)
        self.code: asyncio.Future | None = None

    async def login(self, http: httpx.AsyncClient) -> str | None:
        t = time.perf_counter()
        r = await http.post("/auth/login", json={"username": self.name, "password": self.args.password})
        if r.status_code == 401:
            reg = await http.post("/auth/register", json={"username": self.name, "password": self.args.password})
            if reg.status_code not in (201, 409):
                self.stats.err(f"register {reg.status_code}")
                return None
            r = await http.post("/auth/login", json={"username": self.name, "password": self.args.password})
        if r.status_code != 200:
            self.stats.err(f"login {r.status_code}")
            return None
        self.stats.login.append(time.perf_counter() - t)
        return r.json()["token"]

    async def send(self, type_: str, payload: dict, track: bool = False) -> int:
        self.rid += 1
        self.kind_of[self.rid] = type_
        if track:
            self.pending[self.rid] = time.perf_counter()
        await self.ws.send(json.dumps({"type": type_, "req_id": self.rid, "payload": payload}))
        return self.rid

    async def reader(self) -> None:
        async for raw in self.ws:
            now = time.perf_counter()
            m = json.loads(raw)
            self.stats.received += 1
            t, p = m.get("type"), m.get("payload") or {}
            if t == "RESULT" and "code" in p and self.code is not None and not self.code.done():
                self.code.set_result(p["code"])                              # CREATE_ROOM 的回覆
            if t == "RESULT" and m.get("req_id") in self.pending:
                self.stats.rtt.append(now - self.pending.pop(m["req_id"]))
            elif t == "ERROR":
                self.pending.pop(m.get("req_id"), None)
                self.stats.err(f'{self.kind_of.get(m.get("req_id"), "?")}:{p.get("code", "ERROR")}')
            elif t in ("BOAT_UPDATE", "BOAT_BATCH", "EXP_PLAYERS"):
                for b in (p.get("boats") or [] if t == "BOAT_BATCH" else [p]):   # BOAT_BATCH：合併廣播
                    if b.get("user") == self.name:
                        continue
                    sent = Player.sent.get((b.get("user"), b.get("heading")))
                    if sent is not None:
                        self.stats.fanout.append(now - sent)
            elif t == "RESULT" and isinstance(p.get("me"), dict):          # HARBOR_ENTER 的快照
                self.pos = (p["me"]["x"], p["me"]["z"])
                self.ready.set()
            elif t == "EXP_WORLD":
                self.pos = (p["me"]["x"], p["me"]["z"])
                self.ready.set()

    async def move_loop(self, kind: str, until: float) -> None:
        period = 1 / self.args.rate
        nxt = time.perf_counter() + random.random() * period
        last_probe = time.perf_counter() + random.random() * PROBE_EVERY
        x0, z0 = self.pos
        while time.perf_counter() < until:
            self.seq += 1
            heading = round(((self.seq % 5000) / 1000) - 2.5, 3)          # 每次不同，收到的人用它對回送出時間
            x = x0 + 0.3 * math.cos(self.seq / 10)
            z = z0 + 0.3 * math.sin(self.seq / 10)
            Player.sent[(self.name, heading)] = time.perf_counter()
            await self.send(kind, {"x": round(x, 2), "z": round(z, 2), "heading": heading})
            if time.perf_counter() - last_probe > PROBE_EVERY:
                last_probe = time.perf_counter()
                await self.send("LIST_ROOMS", {}, track=True)
            nxt += period
            await asyncio.sleep(max(0, nxt - time.perf_counter()))


async def run_stage(n: int, args) -> Stats:
    stats = Stats()
    Player.sent.clear()
    players = [Player(f"{args.prefix}{i:04d}", args, stats) for i in range(n)]
    ws_url = args.server.replace("https://", "wss://").replace("http://", "ws://") + "/ws"
    sem = asyncio.Semaphore(args.login_concurrency)
    readers: list[asyncio.Task] = []

    async with httpx.AsyncClient(base_url=args.server, timeout=60) as http:
        async def connect(p: Player) -> bool:
            async with sem:
                token = await p.login(http)
            if not token:
                return False
            try:
                p.ws = await websockets.connect(ws_url, max_size=2 ** 22, open_timeout=30)
                await p.ws.send(json.dumps({"type": "AUTH", "req_id": 0, "payload": {"token": token}}))
                json.loads(await asyncio.wait_for(p.ws.recv(), 15))
            except Exception as e:                                          # noqa: BLE001
                stats.err(f"ws {type(e).__name__}")
                return False
            readers.append(asyncio.create_task(watch(p)))
            stats.connected += 1
            return True

        async def watch(p: Player) -> None:
            try:
                await p.reader()
            except websockets.ConnectionClosed:
                pass
            if not stopping:
                stats.disconnects += 1

        stopping = False
        t0 = time.perf_counter()
        ok = await asyncio.gather(*(connect(p) for p in players))
        live = [p for p, good in zip(players, ok) if good]
        print(f"  {len(live)}/{n} 連線，用了 {time.perf_counter() - t0:.1f} 秒", flush=True)

        # 上一輪斷線後，帳號可能還留在場次裡（等重連的 60 秒）；先離開，錯誤不計
        for p in live:
            try:
                await p.send("LEAVE_ROOM", {})
            except websockets.ConnectionClosed:
                pass
        await asyncio.sleep(1)
        stats.errors.clear()

        # 分配情境
        kinds: dict[Player, str] = {}
        explorers = live if args.scenario == "expedition" else live[len(live) // 2:] if args.scenario == "mixed" else []
        for p in live:
            if p not in explorers:
                await p.send("HARBOR_ENTER", {})
                kinds[p] = "BOAT_MOVE"
        for i in range(0, len(explorers), 4):
            group = explorers[i:i + 4]
            host = group[0]
            host.code = asyncio.get_running_loop().create_future()
            await host.send("CREATE_ROOM", {"mode": "expedition", "pack_id": args.pack, "team_size": len(group), "fresh": True})
            try:
                code = await asyncio.wait_for(host.code, 15)
            except asyncio.TimeoutError:
                stats.err("CREATE_ROOM timeout")
                continue
            for q in group:
                kinds[q] = "EXP_MOVE"
            for q in group[1:]:
                await q.send("JOIN_ROOM", {"code": code, "team": "A", "fresh": True})
        await asyncio.gather(*(asyncio.wait_for(p.ready.wait(), 20) for p in kinds), return_exceptions=True)
        moving = [p for p in kinds if p.ready.is_set()]
        stats.rtt.clear(); stats.fanout.clear(); stats.received = 0
        print(f"  {len(moving)} 人開始移動 {args.duration} 秒……", flush=True)
        until = time.perf_counter() + args.duration
        async def safe_move(p: Player) -> None:
            try:
                await p.move_loop(kinds[p], until)
            except websockets.ConnectionClosed:
                pass                                                         # 斷線由 watch() 計數
        await asyncio.gather(*(safe_move(p) for p in moving))
        await asyncio.sleep(2)
        stopping = True
        for p in live:
            try:
                await p.ws.close()
            except Exception:                                               # noqa: BLE001
                pass
        for t in readers:
            t.cancel()
        stats.connected = len(moving)
    return stats


# ====================================================================== lab 情境（SPEC-EXP-SYNC §11）

LAB_ENC = "z2-villager-1"
EV_OK = ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]
VARIANT_OK = {"sa-p2-bamboo": ["b_09"], "sa-p2-two-poles": ["t_height"]}


@dataclass
class LabStats:
    lab_rtt: list[float] = field(default_factory=list)
    other_rtt: list[float] = field(default_factory=list)
    errors: dict[str, int] = field(default_factory=dict)
    injected: dict[str, int] = field(default_factory=dict)
    groups: int = 0
    groups_done: int = 0
    stuck: int = 0
    rss_mb: list[float] = field(default_factory=list)
    by_action: dict[str, list[float]] = field(default_factory=dict)
    tx: list[float] = field(default_factory=list)

    def err(self, code: str, injected: bool = False) -> None:
        d = self.injected if injected else self.errors
        d[code] = d.get(code, 0) + 1


def rss_mb() -> float:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return float("nan")


class LabClient:
    """一條 WebSocket：送出帶 req_id 的訊息、等對應的 RESULT／ERROR；其他訊框只記最後的 EXP_WORLD。"""

    def __init__(self, name: str, stats: LabStats) -> None:
        self.name, self.stats = name, stats
        self.ws = None
        self.rid = 0
        self.waiting: dict[int, asyncio.Future] = {}
        self.world: dict | None = None
        self.world_ev = asyncio.Event()
        self.task: asyncio.Task | None = None

    async def open(self, ws_url: str, token: str) -> None:
        self.ws = await websockets.connect(ws_url, max_size=2 ** 22, open_timeout=30)
        self.task = asyncio.create_task(self._read())
        r = await self.req("AUTH", {"token": token})
        assert r["type"] == "RESULT", r

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                fut = self.waiting.pop(m.get("req_id"), None) if m.get("type") in ("RESULT", "ERROR") else None
                if fut is not None and not fut.done():
                    fut.set_result(m)
                elif m.get("type") == "EXP_WORLD":
                    self.world = m["payload"]
                    self.world_ev.set()
        except websockets.ConnectionClosed:
            pass

    async def req(self, t: str, payload: dict, lab: bool = False) -> dict:
        self.rid += 1
        rid = self.rid
        fut = asyncio.get_running_loop().create_future()
        self.waiting[rid] = fut
        t0 = time.perf_counter()
        await self.ws.send(json.dumps({"type": t, "req_id": rid, "payload": payload}))
        m = await asyncio.wait_for(fut, 30)
        (self.stats.lab_rtt if lab else self.stats.other_rtt).append(time.perf_counter() - t0)
        return m

    async def lab(self, lab_id: str, action: str, inject: bool = True, **f) -> dict:
        aid = uuid.uuid4().hex
        payload = {"lab_id": lab_id, "action_id": aid, "action": action, **f}
        n0 = len(self.stats.lab_rtt)
        m = await self.req("EXP_LAB", payload, lab=True)
        self.stats.by_action.setdefault(action, []).extend(self.stats.lab_rtt[n0:])
        if m["type"] == "ERROR":
            self.stats.err(f"EXP_LAB {action}:{m['payload']['code']}")
            return m
        if inject and random.random() < 0.05:                    # §11.2：5% 同 action_id 同內容重送
            d = await self.req("EXP_LAB", payload, lab=True)
            if d["type"] != "RESULT" or not d["payload"].get("duplicate"):
                self.stats.err(f"duplicate resend {action}:{d['payload'].get('code')}")
            else:
                self.stats.err("dup_resend", injected=True)
        return m

    async def move_to(self, x: float, z: float) -> None:
        await self.ws.send(json.dumps({"type": "EXP_MOVE", "payload": {"x": x, "z": z, "heading": 0}}))
        await asyncio.sleep(0.06)


async def _lab_round(hub, clients: list[LabClient], st: LabStats, args) -> None:
    host, rest = clients[0], clients[1:]
    for c in clients:
        c.world, c.world_ev = None, asyncio.Event()
    r = await host.req("CREATE_ROOM", {"mode": "expedition", "pack_id": args.pack, "team_size": 4, "exp_ai_v1": True,
                                       "fresh": True})
    if r["type"] != "RESULT" or r["payload"].get("exp_ai") != 1:
        st.err(f"CREATE_ROOM {r['payload']}")
        return
    code = r["payload"]["code"]
    for c in rest:
        j = await c.req("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "fresh": True})
        if j["type"] != "RESULT":
            st.err(f"JOIN_ROOM {j['payload'].get('code')}")
    await asyncio.gather(*(asyncio.wait_for(c.world_ev.wait(), 15) for c in clients))
    room = hub.lobby.room_of(host.name)
    room.game.opened |= {"z0-boss", "z1-boss"}                    # 見模組說明：只為了讓負載集中在實驗
    enc = next(e for e in host.world["encounters"] if e["encounter_id"] == LAB_ENC)
    members, walker = clients[:3], clients[3] if len(clients) > 3 else None
    for c in members:
        await c.move_to(enc["x"], enc["z"] + 1)
    r = await host.req("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"}, lab=True)
    if r["type"] != "RESULT":
        st.err(f"EXP_INTERACT {r['payload'].get('code')}")
        return
    lab_id = r["payload"]["lab"]["lab_id"]
    st.groups += 1
    for c in members[1:]:
        await c.lab(lab_id, "join")
    await host.lab(lab_id, "start")

    async def walk() -> None:
        if walker is None:
            return
        for i in range(20):
            await walker.move_to(enc["x"] + 8 + math.cos(i), enc["z"] + 8 + math.sin(i))
            await asyncio.sleep(0.04)
    roles = {}

    async def decide(c: LabClient, i: int) -> None:
        await asyncio.sleep(random.random() * args.think)
        if i > 0 and random.random() < 0.1:
            roles[c.name] = "observe"
            await c.lab(lab_id, "observe")
            return
        roles[c.name] = "wrong" if i == 2 else "ok"
        await c.lab(lab_id, "predict", choice_id="outside" if i == 2 else "inside", level=2)
    await asyncio.gather(walk(), *(decide(c, i) for i, c in enumerate(members)))
    game = room.game
    lab = game.labs.get(lab_id)
    if lab is not None and lab.phase == "operate":
        holder = next(c for c in members if c.name == lab.holder)
        rev = lab.rev
        if random.random() < 0.03:                                 # §11.2：舊 rev 的 move
            e = await holder.lab(lab_id, "move", inject=False, control_id="sun", value_id="a45", rev=rev + 7)
            st.err("stale_rev", injected=True)
            if e["type"] == "ERROR" and e["payload"]["code"] == "STALE_REVISION":
                st.errors["EXP_LAB move:STALE_REVISION"] -= 1
        for v in ("a45", "a60"):
            m = await holder.lab(lab_id, "move", control_id="sun", value_id=v, rev=rev)
            if m["type"] == "RESULT":
                rev = m["payload"]["lab"]["controls"]["sun"]["rev"]
    for c in members:
        if roles.get(c.name) in ("ok", "wrong") and game.labs.get(lab_id) is not None \
                and game.labs[lab_id].phase == "revealed":
            m = await c.lab(lab_id, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
            v = (m["payload"].get("private") or {}).get("variant") if m["type"] == "RESULT" else None
            if v:
                await c.lab(lab_id, "transfer", item_id=v["item_id"], choice_ids=VARIANT_OK[v["item_id"]])
    for c in members:
        if game.labs.get(lab_id) is not None and c.name in game.labs[lab_id].members:
            await c.lab(lab_id, "leave", inject=False)
    lab = game.labs.get(lab_id)
    if lab is not None and lab.phase != "closed":
        st.stuck += 1
    else:
        st.groups_done += 1
    for c in clients:
        await c.req("LEAVE_ROOM", {})


async def run_lab(args) -> LabStats:
    import sys
    import tempfile

    import uvicorn

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from backend.config import Settings
    from backend.main import create_app

    st = LabStats()
    tmp = tempfile.mkdtemp(prefix="feynruta-lab-")
    db_path = args.db or os.path.join(tmp, "lab.db")
    settings = Settings(db_path=db_path, packs_dir=args.packs_dir, exp_ai_enabled=True, ai=args.ai,
                        ws_msgs_per_sec=30)
    app = create_app(settings)
    hub = app.state.hub
    orig_tx = hub.db.transaction

    class TimedTx:                                    # §11.3「交易時間 p95」：進入到 COMMIT 完成
        def __init__(self) -> None:
            self.inner = orig_tx()

        async def __aenter__(self):
            self.t0 = time.perf_counter()
            return await self.inner.__aenter__()

        async def __aexit__(self, *exc):
            try:
                return await self.inner.__aexit__(*exc)
            finally:
                st.tx.append(time.perf_counter() - self.t0)
    hub.db.transaction = TimedTx
    port = args.port
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           ws_max_size=65536))
    srv_task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}/ws"
    clients: list[list[LabClient]] = []
    async with httpx.AsyncClient(base_url=base, timeout=60) as http:
        for r in range(args.rooms):
            room = []
            for i in range(4):
                name = f"{args.prefix}{r:03d}{i}"
                await http.post("/auth/register", json={"username": name, "password": args.password})
                tok = (await http.post("/auth/login", json={"username": name, "password": args.password})).json()["token"]
                c = LabClient(name, st)
                await c.open(ws_url, tok)
                room.append(c)
            clients.append(room)
        st.rss_mb.append(rss_mb())
        until = time.perf_counter() + args.duration

        async def loop_room(room: list[LabClient]) -> None:
            while time.perf_counter() < until:
                if any(c.task is not None and c.task.done() for c in room):
                    st.err("room stopped: a client socket closed")             # 不在死掉的連線上空轉
                    return
                try:
                    await _lab_round(hub, room, st, args)
                except Exception as e:                                  # noqa: BLE001
                    st.err(f"round {type(e).__name__}: {e}"[:120])
                    for c in room:
                        try:
                            await c.req("LEAVE_ROOM", {})
                        except Exception:                               # noqa: BLE001
                            pass
                st.rss_mb.append(rss_mb())
        await asyncio.gather(*(loop_room(room) for room in clients))
        active = sum(1 for rm in hub.lobby.rooms.values() if rm.game is not None
                     for lab in getattr(rm.game, "labs", {}).values() if lab.phase != "closed")
        st.stuck += active
        # 收工時仍開著的場次（組未關、或有人在斷線寬限中）：已鎖首答依 SYNC §3.2 在下次登島記 restart_closed，
        # 不算遺漏；--check-db 分開列出
        st.inflight = {rm.session_id for rm in hub.lobby.rooms.values()
                       if rm.game is not None and not rm.game.finished and getattr(rm, "session_id", None) is not None}
        for room in clients:
            for c in room:
                await c.ws.close()
    server.should_exit = True
    await srv_task
    if args.check_db:
        import sqlite3
        con = sqlite3.connect(db_path)
        dup = con.execute("SELECT COUNT(*) FROM (SELECT username, attempt_id FROM expedition_evidence "
                          "WHERE verb = 'predicted' GROUP BY 1, 2 HAVING COUNT(*) > 1)").fetchone()[0]
        locked = con.execute("SELECT COUNT(*) FROM exp_lab_actions WHERE action = 'predict'").fetchone()[0]
        predicted = con.execute("SELECT COUNT(*) FROM expedition_evidence WHERE verb = 'predicted'").fetchone()[0]
        rows = con.execute("SELECT COUNT(*) FROM expedition_evidence").fetchone()[0]
        inflight = sorted(getattr(st, "inflight", set()))
        marks = ",".join("?" * len(inflight)) or "NULL"
        missing_closed = con.execute(
            "SELECT COUNT(*) FROM exp_lab_actions a WHERE a.action = 'predict' "
            f"AND a.session_id NOT IN ({marks}) AND NOT EXISTS (SELECT 1 FROM expedition_evidence e "
            "WHERE e.session_id = a.session_id AND e.username = a.username AND e.lab_id = a.lab_id "
            "AND e.verb = 'predicted')", inflight).fetchone()[0]
        size = os.path.getsize(db_path) / 1e6
        con.close()
        st.check = {"duplicate_settlements": dup, "locked_predicts": locked, "predicted_rows": predicted,
                    "missing_settlements": max(0, locked - predicted),
                    "inflight_sessions_at_stop": len(inflight), "missing_in_finished_sessions": missing_closed,
                    "evidence_rows": rows, "db_mb": round(size, 2)}
    return st


async def main_lab(args) -> None:
    if not args.inproc:
        raise SystemExit("--scenario lab needs --inproc (the lab villager sits behind two bosses; see module docstring)")
    s = await run_lab(args)
    out = {"rooms": args.rooms, "players": args.rooms * 4, "duration_s": args.duration,
           "groups": s.groups, "groups_closed": s.groups_done, "stuck_groups": s.stuck,
           "exp_lab_requests": len(s.lab_rtt),
           "exp_lab_p50_ms": pct(s.lab_rtt, .5), "exp_lab_p95_ms": pct(s.lab_rtt, .95), "exp_lab_p99_ms": pct(s.lab_rtt, .99),
           "other_p95_ms": pct(s.other_rtt, .95),
           "transactions": len(s.tx), "tx_p50_ms": pct(s.tx, .5), "tx_p95_ms": pct(s.tx, .95),
           "exp_lab_p95_ms_by_action": {a: pct(v, .95) for a, v in sorted(s.by_action.items())},
           "errors": {k: v for k, v in s.errors.items() if v}, "injected": s.injected,
           "rss_mb_start": round(s.rss_mb[0], 1) if s.rss_mb else None,
           "rss_mb_end": round(s.rss_mb[-1], 1) if s.rss_mb else None,
           "rss_mb_max": round(max(s.rss_mb), 1) if s.rss_mb else None,
           "check_db": getattr(s, "check", None)}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--stages", default="10,25,50", help="每個階段的同時在線人數，逗號分隔")
    ap.add_argument("--scenario", choices=["harbor", "expedition", "mixed", "lab"], default="harbor")
    ap.add_argument("--rooms", type=int, default=10, help="lab：擴充房數（每房 4 人）")
    ap.add_argument("--inproc", action="store_true", help="lab：同一個事件迴圈裡啟動 Server（暫存資料庫）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--ai", default="fake", help="lab --inproc：off／fake")
    ap.add_argument("--packs-dir", default="content/packs")
    ap.add_argument("--db", default="", help="lab --inproc：資料庫路徑（預設暫存目錄）")
    ap.add_argument("--think", type=float, default=2.0, help="lab：放旗前最多想幾秒（每人隨機）")
    ap.add_argument("--json", default="", help="lab：把指標寫進這個 JSON 檔")
    ap.add_argument("--check-db", action="store_true", help="lab：跑完後查重複與遺漏結算（§11.3）")
    ap.add_argument("--duration", type=float, default=30, help="每個階段移動幾秒")
    ap.add_argument("--rate", type=float, default=10, help="每人每秒送幾次移動（Client 是 10）")
    ap.add_argument("--prefix", default="loadtest")
    ap.add_argument("--password", default=os.environ.get("LOADTEST_PASSWORD", "loadtest-password"))
    ap.add_argument("--pack", default="jh-science-seasons")
    ap.add_argument("--login-concurrency", type=int, default=8)
    args = ap.parse_args()
    if args.scenario == "lab":
        await main_lab(args)
        return

    rows = []
    for n in [int(s) for s in args.stages.split(",")]:
        print(f"階段：{n} 人（{args.scenario}）", flush=True)
        s = await run_stage(n, args)
        secs = args.duration
        row = {
            "人數": n, "連上": s.connected,
            "登入p50": pct(s.login, .5), "登入p95": pct(s.login, .95),
            "往返p50": pct(s.rtt, .5), "往返p95": pct(s.rtt, .95), "往返p99": pct(s.rtt, .99),
            "廣播p50": pct(s.fanout, .5), "廣播p95": pct(s.fanout, .95),
            "收訊/人/秒": f"{s.received / max(1, s.connected) / secs:.0f}",
            "錯誤": ", ".join(f"{k}×{v}" for k, v in s.errors.items()) or "0",
            "斷線": s.disconnects,
        }
        rows.append(row)
        print("  " + json.dumps(row, ensure_ascii=False), flush=True)
        await asyncio.sleep(3)

    print("\n延遲單位：毫秒")
    keys = list(rows[0])
    print(" | ".join(keys))
    for r in rows:
        print(" | ".join(str(r[k]) for k in keys))


if __name__ == "__main__":
    asyncio.run(main())
