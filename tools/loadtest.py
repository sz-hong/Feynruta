"""壓力測試：模擬很多玩家同時連線、移動，量測 Server 的延遲與上限。

    python tools/loadtest.py --server https://feynruta.onrender.com --stages 10,25,50 --scenario harbor

情境（--scenario）：
- harbor：每個人都在港口開船。港口會把每一次移動廣播給港口裡的所有人，是最重的情境（N²）。
- expedition：每 4 人一座探險島，在島上走動。移動只廣播給同一座島的人。
- mixed：一半在港口、一半在探險島。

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


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--stages", default="10,25,50", help="每個階段的同時在線人數，逗號分隔")
    ap.add_argument("--scenario", choices=["harbor", "expedition", "mixed"], default="harbor")
    ap.add_argument("--duration", type=float, default=30, help="每個階段移動幾秒")
    ap.add_argument("--rate", type=float, default=10, help="每人每秒送幾次移動（Client 是 10）")
    ap.add_argument("--prefix", default="loadtest")
    ap.add_argument("--password", default=os.environ.get("LOADTEST_PASSWORD", "loadtest-password"))
    ap.add_argument("--pack", default="jh-science-seasons")
    ap.add_argument("--login-concurrency", type=int, default=8)
    args = ap.parse_args()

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
