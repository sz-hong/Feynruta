"""壓力測試：模擬很多玩家同時連線、移動，量測 Server 的延遲與上限。

    python tools/loadtest.py --server https://feynruta.onrender.com --stages 10,25,50 --scenario harbor

情境（--scenario）：
- harbor：每個人都在港口開船。港口會把每一次移動廣播給港口裡的所有人，是最重的情境（N²）。
- expedition：每 4 人一座探險島，在島上走動。移動只廣播給同一座島的人。
- mixed：一半在港口、一半在探險島。
- lab：SPEC-EXP-SYNC §11 的混合負載。--rooms 間擴充房 × 4 人（§11.1：50 × 4），每房反覆：甲建新島、乙丙丁加入
  → 甲乙一組做日影實驗（group_lab → join → start → 兩人 predict，其中一人延遲 0–25 秒、10% 改 observe → 控制者
  move 3–6 次、每秒 1 次 → 正午揭曉 → evidence／transfer → leave），丙丁每秒移動 10 次並每 2 秒 LIST_ROOMS、
  每 6 秒 EXP_CHAT → 全部離房再開新島（同一座島的委託完成後不能再做）。故障（§11.2）：5% 同 action_id 同內容
  重送、1% 同 action_id 換內容、3% 舊 rev、每組每 2 分鐘控制者斷線重連（另一人 take）、全場每 5 分鐘一次 REST
  重新登入（被踢後重連）。前 --warmup 秒不計。量測 EXP_LAB 與一般訊息往返 p50／p95／p99、非注入錯誤與斷線；
  每 10 秒取 GET /debug/stats（交易時間、房鎖等待）與 /_loadtest/state（RSS、還開著的組）；--check-db 查結算。
  Server 必須用 tools/loadserver.py 啟動（壓測接縫：打開第一、二區的門；FakeAI 模式），Client 在另一個程序：

    docker run --cpus 0.5 --memory 512m -e FEYNRUTA_LOADTEST_SEAM=1 -e FEYNRUTA_LOADTEST_TOKEN=... \
        -e FEYNRUTA_STATS_TOKEN=... -e FEYNRUTA_FAKE_AI=off ... uvicorn tools.loadserver:app --factory ...
    python tools/loadtest.py --scenario lab --server http://127.0.0.1:8000 --rooms 50 --duration 600 \
        --json out.json --check-db data/feynruta.db

  --faults none 關閉 §11.2 的五項故障（預設 all）。--fake-ai off|fast|timeout|saturate（AC-SYNC-41 用 saturate）
  只能在 Server 端設定：加 --launch-server 時本工具在另一個程序啟動 tools/loadserver.py，並以 FEYNRUTA_FAKE_AI
  帶入（不限 CPU，只供本機檢查；§11.1 的正式量測仍用上面的 Docker）；對外部 Server 只印警告，輸出的 ai_mode
  是 Server 實際的模式：

    python tools/loadtest.py --scenario lab --launch-server --server http://127.0.0.1:8123 --rooms 2 \
        --warmup 5 --duration 30 --fake-ai saturate --faults none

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
import collections
import json
import math
import os
import random
import secrets
import subprocess
import sys
import tempfile
import statistics
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
import websockets

PROBE_EVERY = 2.0
G08_BOSS, G08_ZONE = "z2-boss", 2       # --g08-traffic：每輪實驗後全房打第三區關主（第一、二區已由 open_gates 打開）
BOSS_MAX_S = 180                        # 一場關主戰最多等幾秒（8 回合；逾時回合由 Server 計時）
BOSS_MODES = (("compose", .35), ("free", .30), ("skip", .15), ("wait", .12), ("reconnect", .08))


def predict_choice(share: float, rnd=random.random, choice=random.choice, first: bool = True,
                   sure_wrong: bool = False) -> tuple[str, int]:
    """實驗預測的 (choice_id, level)。關主個人化選題（FR-EAI-07，SPEC-EXP-LEARN §3.6）要本人有未解決的「信心 3
    答錯」：只看正式首答（learning metrics `sure_wrong`：is_first），之後獨立答對的 predicted／answered／revised
    就算解決（director.build_director_view）。主題包只有一個實驗，所以只有本人第一次預測算數。
    share 比例的玩家在第一次預測送錯的選項、信心 3，之後一直選錯（sure_wrong=True：持續的迷思，也不做變式，
    見 Room._evidence）；其餘照舊（隨意選、信心 2）。"""
    if sure_wrong:
        return "outside", 2
    if first and share > 0 and rnd() < share:
        return "outside", 3                    # rubric shadow_comparison_v1：正解是 inside
    return choice(["inside", "outside"]), 2


def blind_answer(q: dict | None):
    """--g08-blind：照題面形狀作答（不知正解；compose 取前 slots 張、fog 任一句、chain 原順序、quiz 任一選項）。"""
    if not q:
        return None
    if q.get("mode") == "compose":
        ids = [e["evidence_id"] for e in q.get("evidence", [])]
        return random.sample(ids, min(len(ids), int(q.get("slots", len(ids)))))
    t = q.get("type") or q.get("qtype")
    if t == "fog":
        n = len(q.get("reason_choices") or [])
        return {"sentence_id": random.choice(q["sentences"])["sentence_id"], "choice": random.randrange(n) if n else None}
    if t == "chain":
        return [c["card_id"] for c in q.get("cards", [])]
    if t in ("quiz", "scenario"):
        return random.randrange(max(1, len(q.get("choices") or [])))
    return "因為太陽比較高，所以影子比較短"


def pick_boss_mode(name: str, rnd: int) -> str:
    """G08 §G.6：每人每個講的回合各自選；wait＝不選，等 Server 的 boss_mode_timeout_s；reconnect＝選前斷線重連。"""
    x, acc = random.random(), 0.0
    for m, w in BOSS_MODES:
        acc += w
        if x < acc:
            return m
    return BOSS_MODES[-1][0]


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
#
# 對「另一個程序」裡的 Server 跑（§11.1：Server 在 Docker --cpus 0.5，Client 另一個程序）。Server 要用
# tools/loadserver.py 啟動：它提供壓測專用的 /_loadtest/open_gates（打開第一、二區的門，只為了把負載集中在
# 實驗）與 /_loadtest/state（RSS、還開著的組、進行中的場次）。正式進入點 backend.main 沒有這些端點。

LAB_ENC = "z2-villager-1"
EV_OK = ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]
VARIANT_OK = {"sa-p2-bamboo": ["b_09"], "sa-p2-two-poles": ["t_height"]}
SWEEP = ["a15", "a30", "a45"]                         # 正午前的角度（parameters.path）
NOON = "a60"


@dataclass
class LabStats:
    t0: float = 0.0
    warmup: float = 60.0
    lab_rtt: list[tuple[float, float]] = field(default_factory=list)       # (送出時刻, 秒)
    other_rtt: list[tuple[float, float]] = field(default_factory=list)
    by_action: dict[str, list[float]] = field(default_factory=dict)
    errors: dict[str, int] = field(default_factory=dict)                   # 非注入：門檻是 0
    injected: dict[str, int] = field(default_factory=dict)                 # 注入的故障與預期的回應
    groups: int = 0
    groups_done: int = 0
    server: list[dict] = field(default_factory=list)                        # 每 10 秒的 /debug/stats＋/_loadtest/state
    client_cpu_s: float = 0.0
    faults: bool = True                                                     # --faults all（§11.4）
    loop_lag: list[tuple[float, float]] = field(default_factory=list)      # (時刻, 晚醒秒數)：Client 事件迴圈延遲
    w4: bool = False                                                        # --w4-traffic：W4 動作（P1-A）
    w4_sent: dict[str, int] = field(default_factory=dict)                   # 每種 W4 動作送了幾次（覆蓋率）
    g08: bool = False                                                       # --g08-traffic：關主作答方式（G08）
    g08_sent: dict[str, int] = field(default_factory=dict)
    boss_s: list = field(default_factory=list)          # 每場關主戰從開打到全員離開戰鬥的秒數
    g08_closed: dict[str, dict[str, int]] = field(default_factory=dict)     # 已收工場次：每人 answered／unanswered
    samples: list[dict] = field(default_factory=list)
    pos: dict[str, int] = field(default_factory=dict)                      # W5m：位置訊框與最後位置檢查（覆蓋率）
    pos_late: list = field(default_factory=list)                           # 晚到的最後位置：停下後幾毫秒才收到
    pos_late_at: list = field(default_factory=list)                        # (停下的牆上時刻, 房, 延遲 ms)

    def pos_count(self, name: str, n: int = 1) -> None:
        self.pos[name] = self.pos.get(name, 0) + n

    def w4_count(self, name: str) -> None:
        self.w4_sent[name] = self.w4_sent.get(name, 0) + 1

    def sample(self, where: str, **f) -> None:
        """非注入錯誤的現場（送出的 payload、回覆、之前的快照），最多 20 筆，寫進輸出的 error_samples。"""
        if len(self.samples) < 20:
            self.samples.append({"where": where, "t": round(time.perf_counter() - self.t0, 1), **f})

    def g08_count(self, name: str) -> None:
        self.g08_sent[name] = self.g08_sent.get(name, 0) + 1

    def counted(self, t: float) -> bool:
        return t >= self.t0 + self.warmup

    def err(self, code: str, injected: bool = False) -> None:
        d = self.injected if injected else self.errors
        d[code] = d.get(code, 0) + 1


def pcts(xs: list[float]) -> dict:
    v = sorted(xs)
    if not v:
        return {"n": 0}
    q = lambda p: round(v[min(len(v) - 1, int(p * len(v)))] * 1000, 1)       # noqa: E731
    return {"n": len(v), "p50_ms": q(.5), "p95_ms": q(.95), "p99_ms": q(.99)}


class SocketClosed(ConnectionError):
    """讀取迴圈結束時，等待中的請求收到這個：帶著是哪條連線、收到的 close code（可能沒有）。"""

    def __init__(self, client: "LabClient", code: int | None) -> None:
        super().__init__(f"socket closed code={code}")
        self.client, self.code = client, code


class LabClient:
    """一條（可重連的）WebSocket。RESULT／ERROR 對應 req_id；記住最後的 EXP_WORLD 與每個實驗組的公開快照。"""

    def __init__(self, name: str, st: LabStats, http: httpx.AsyncClient, ws_url: str, password: str) -> None:
        self.name, self.st, self.http, self.ws_url, self.password = name, st, http, ws_url, password
        self.ws = None
        self.token = ""
        self.rid = 0
        self.waiting: dict[int, asyncio.Future] = {}
        self.world: dict | None = None
        self.world_ev = asyncio.Event()
        self.labs: dict[str, dict] = {}
        self.task: asyncio.Task | None = None
        self.expect_close = False                     # 注入的斷線／被踢：不算非注入斷線
        self.closed_code: int | None = None
        self.injected_codes: list[int] = []          # 每次注入關閉預期的 close code；open() 不清（R-5）
        self.features: list[str] = []                 # AUTH 的 features（SPEC-PROTO 啟用與版本協商）
        self.seen_pos: dict[str, tuple[float, float]] = {}   # 收到的其他人最後位置（EXP_PLAYERS／EXP_PLAYERS_BATCH）
        self.last_sent: tuple[float, float] | None = None
        self.last_chat = 0.0
        self.room_code: str | None = None             # 目前所在探險島的代號（CREATE_ROOM／JOIN_ROOM 成功後）
        self.pos_batch_auto = False                   # 這個 Client 宣告 pos_batch_v1（--pos-batch auto）
        self.redeclare: str | None = None             # None／armed／sent（W5q 重連後重新宣告）
        self.seen_at: dict[str, float] = {}
        self.frozen_watch: dict[str, tuple[str, object]] = {}   # 離組者 → (原組 lab_id, 離組當下看到的位置)
        self.boss_reset()

    # ------------------------------------------------------------ --g08-blind：只靠收到的訊框推回合狀態
    def boss_reset(self) -> None:
        self.bpub: dict | None = None                # 最後一則公開戰況（battle）
        self.bmode: dict[int, str] = {}              # 回合 → offered／free／compose／skip／timeout／disconnected
        self.bq: tuple[int, dict] | None = None      # (回合, 本人的題面)
        self.bdone: set[int] = set()                 # 本人已作答或跳過的回合（RESULT 不一定帶戰況）

    def boss_world(self) -> None:
        """EXP_WORLD（登入或重新宣告後的快照）：先當作不在戰鬥裡，和 client/app.py `_track_battle` 一樣；
        Server 仍把本人留在戰鬥裡時，緊接著會送帶 encounter 的 EXP_BATTLE 副本（boss_on_reconnect），由 boss_seen 取回。
        Server 沒留他時（離開島、或未作答的非講解回合斷線：expedition.md §6.1；SPEC-EXP-SYNC §9.4）不會再收到戰況：
        不重置就會一直以為還在打（W5.17）。"""
        self.bpub = None

    def boss_seen(self, p: dict) -> None:
        res = p.get("result")
        if isinstance(res, dict) and res is not p:
            # 最後一個作答者的 RESULT：新回合的戰況、mode_offer、next_question 都在 result 裡
            self.boss_seen({k: v for k, v in res.items() if k != "result"})
        enc = p.get("encounter") if isinstance(p.get("encounter"), dict) else {}
        pub = p.get("battle") if isinstance(p.get("battle"), dict) else enc.get("battle")
        res = p.get("result") if isinstance(p.get("result"), dict) else {}
        pub = pub if isinstance(pub, dict) else res.get("battle") if isinstance(res.get("battle"), dict) else None
        if pub is not None and "round" in pub:
            self.bpub = pub
            h = self.__dict__.setdefault("bhist", collections.deque(maxlen=30))     # 錯誤現場：收到的戰況
            h.append((round(time.perf_counter() - self.st.t0, 2), pub.get("round"), bool(pub.get("won")),
                      bool(pub.get("retreat")), sorted(m.get("user") for m in pub.get("members", [])
                                                       if isinstance(m, dict) and m.get("answered"))))
        rnd = (self.bpub or {}).get("round")
        if isinstance(p.get("mode_offer"), dict):
            self.bmode.setdefault(p["mode_offer"]["round"], "offered")
        if p.get("my_mode") and rnd is not None:
            self.bmode[rnd] = p["my_mode"]
        if isinstance(p.get("unanswered"), dict):
            reason = p["unanswered"].get("reason")
            self.bmode[p["unanswered"]["round"]] = {"skipped": "skip"}.get(reason, reason)
        q = p.get("next_question") or res.get("next_question") or enc.get("question")
        if isinstance(q, dict) and rnd is not None:
            self.bq = (rnd, q)

    def boss_state(self) -> dict:
        """與 /_loadtest/boss_state 同形，但只用收到的訊框；正解不可得 → 形狀正確的隨意作答。"""
        pub = self.bpub
        if not pub or pub.get("won") or pub.get("retreat"):
            return {"in_battle": False}
        rnd = pub["round"]
        me = next((m for m in pub.get("members", []) if m.get("user") == self.name), {})
        q = self.bq[1] if self.bq and self.bq[0] == rnd else None
        return {"in_battle": True, "round": rnd, "mode": self.bmode.get(rnd),
                "answered": bool(me.get("answered")) or rnd in self.bdone, "alive": bool(me.get("alive", True)),
                "waiting": len(pub.get("waiting", [])), "answer": blind_answer(q),
                "members": len(pub.get("members", []))}

    @property
    def injected_closes(self) -> int:
        return len(self.injected_codes)

    def expect_injected_close(self, code: int) -> None:
        """接下來的關閉是注入的（§11.2 斷線重連：drop() 的 code；被踢：4000）。"""
        self.expect_close = True
        self.injected_codes.append(code)

    async def login(self) -> None:
        await self.http.post("/auth/register", json={"username": self.name, "password": self.password})
        r = await self.http.post("/auth/login", json={"username": self.name, "password": self.password})
        r.raise_for_status()
        self.token = r.json()["token"]

    def note(self, *ev) -> None:
        """錯誤現場用的近期事件（TOO_FAR 樣本）：開連線、AUTH、關閉、EXP_WORLD、自己被移動、送出的移動。"""
        h = self.__dict__.setdefault("ev_hist", collections.deque(maxlen=30))
        h.append((round(time.perf_counter() - self.st.t0, 2), *ev))

    async def open(self) -> None:
        self.note("open")
        self.opens_n = getattr(self, "opens_n", 0) + 1
        self.expect_close, self.closed_code = False, None
        self.opened_at = round(time.perf_counter() - self.st.t0, 1)
        self.ws = await websockets.connect(self.ws_url, max_size=2 ** 22, open_timeout=30)
        self.task = asyncio.create_task(self._read(self.ws))
        r = await self.req("AUTH", {"token": self.token})
        if r["type"] != "RESULT":
            raise RuntimeError(f"AUTH {r}")
        feats = (r.get("payload") or {}).get("features")
        self.features = [f for f in feats if isinstance(f, str)] if isinstance(feats, list) else []
        self.note("auth ok")
        # W5q（protocol「啟用與版本協商」，同 client/app.py）：重連回島、這次 AUTH 有 pos_batch_v1 →
        # 登入後第一則 EXP_WORLD 時對原島送一次 JOIN_ROOM（不帶 fresh）重新宣告；第一次登入不送
        self.redeclare = ("armed" if self.pos_batch_auto and "pos_batch_v1" in self.features and self.room_code
                          else None)

    @property
    def alive(self) -> bool:
        return self.task is not None and not self.task.done()

    def _remember(self, lab: dict | None) -> None:
        if isinstance(lab, dict) and lab.get("lab_id"):
            self.labs[lab["lab_id"]] = lab
            h = self.__dict__.setdefault("lab_hist", collections.deque(maxlen=40))      # 錯誤現場用（error_samples）
            h.append((round(time.perf_counter() - self.st.t0, 2), lab["lab_id"][-6:], lab.get("phase"),
                      [(m.get("user"), m.get("status"), m.get("online")) for m in lab.get("members", [])]))

    def _frozen_check(self, user: str, pos, frame: str) -> None:
        """SPEC-EXP-LAB §2.5 發布閘門：原組還在 predict 時，離組者的位置對原組成員凍結在離組當下。
        收到與凍結值不同的位置就記一筆（附樣本）；原組離開 predict 後不再看。"""
        w = self.frozen_watch.get(user)
        if w is None:
            return
        lab = self.labs.get(w[0]) or {}
        if lab.get("phase") != "predict":
            self.frozen_watch.pop(user, None)
            return
        if w[1] is not None and pos == tuple(w[1]):
            self.st.pos_count("frozen position resent unchanged")
            return
        self.st.pos_count("frozen position LEAKED")
        self.st.sample("frozen position leak", observer=self.name, departed=user, frame=frame, got=pos, frozen=w[1],
                       lab_phase=lab.get("phase"), members=[(m.get("user"), m.get("status")) for m in lab.get("members", [])])

    async def _read(self, ws) -> None:
        try:
            async for raw in ws:
                m = json.loads(raw)
                t, p = m.get("type"), m.get("payload") or {}
                if t in ("RESULT", "ERROR", "EXP_BATTLE") and isinstance(p, dict):
                    self.boss_seen(p)
                if t in ("RESULT", "EXP_LAB", "EXP_STATE") and isinstance(p, dict) and knocked_out(p):
                    self.knocked = round(time.perf_counter() - self.st.t0, 2)
                if t in ("RESULT", "ERROR"):
                    if isinstance(p, dict):
                        self._remember(p.get("lab"))
                    fut = self.waiting.pop(m.get("req_id"), None)
                    if fut is not None and not fut.done():
                        fut.set_result(m)
                elif t == "EXP_LAB":
                    self._remember(p.get("lab"))
                elif t == "EXP_WORLD":
                    self.world = p
                    self.boss_world()
                    self.world_ev.set()
                    self.note("EXP_WORLD", p.get("seed"))
                    if self.redeclare == "armed" and ws is self.ws:
                        self.redeclare = "sent"
                        asyncio.create_task(self._redeclare(self.room_code))
                elif t == "EXP_PLAYERS" and isinstance(p, dict):
                    if p.get("user") == self.name:
                        self.note("moved by server", p.get("x"), p.get("z"))
                    elif isinstance(p.get("user"), str):
                        self._frozen_check(p["user"], (p.get("x"), p.get("z")), "EXP_PLAYERS")
                        self.seen_pos[p["user"]] = (p.get("x"), p.get("z"))
                        self.seen_at[p["user"]] = time.perf_counter()
                        if not p.get("joined"):
                            self.st.pos_count("EXP_PLAYERS frames (per move)")
                elif t == "EXP_PLAYERS_BATCH" and isinstance(p, dict):
                    self.st.pos_count("EXP_PLAYERS_BATCH frames")
                    for q in p.get("players") or []:
                        if isinstance(q, dict) and isinstance(q.get("user"), str) and q["user"] != self.name:
                            self._frozen_check(q["user"], (q.get("x"), q.get("z")), "EXP_PLAYERS_BATCH")
                            self.seen_pos[q["user"]] = (q.get("x"), q.get("z"))
                            self.seen_at[q["user"]] = time.perf_counter()
                            self.st.pos_count("EXP_PLAYERS_BATCH entries")
                if t == "ERROR" and isinstance(p, dict) and p.get("code") == "TOO_FAR":
                    self.note("TOO_FAR")
                if t in ("RESULT", "EXP_LAB", "EXP_STATE") and isinstance(p, dict) and knocked_out(p):
                    self.note("knocked out")
        except websockets.ConnectionClosed as exc:
            self.closed_code = exc.rcvd.code if exc.rcvd else None
            self.note("closed", self.closed_code)
        finally:
            if ws is self.ws and not self.expect_close:
                self.st.err(f"unexpected disconnect code={self.closed_code}")
            for fut in list(self.waiting.values()):
                if not fut.done():
                    fut.set_exception(SocketClosed(self, self.closed_code))
            self.waiting.clear()

    async def _redeclare(self, code: str | None) -> None:
        """W5q：重連後對原島的 JOIN_ROOM。Server 只對本人重送快照；這裡照常套用（快照就是目前狀態，工具
        沒有拖到一半的拉桿等畫面狀態要保護），失敗則留在逐則位置（同 Client：不提示）。"""
        self.note("re-declare JOIN_ROOM", code)
        try:
            r = await self.req("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "pos_batch_v1": True})
        except (ConnectionError, asyncio.TimeoutError, websockets.ConnectionClosed, SocketClosed):
            self.st.pos_count("re-declare after reconnect: connection closed")
            return
        self.st.pos_count("re-declare after reconnect: RESULT" if r["type"] == "RESULT"
                          else f"re-declare after reconnect: {r['payload'].get('code')}")

    async def req(self, t: str, payload: dict, kind: str | None = None, timeout: float = 30) -> dict:
        self.rid += 1
        rid = self.rid
        fut = asyncio.get_running_loop().create_future()
        self.waiting[rid] = fut
        t0 = time.perf_counter()
        await self.ws.send(json.dumps({"type": t, "req_id": rid, "payload": payload}))
        m = await asyncio.wait_for(fut, timeout)
        dt = time.perf_counter() - t0
        if kind == "lab" and self.st.counted(t0):
            self.st.lab_rtt.append((t0, dt))
        elif kind == "other" and self.st.counted(t0):
            self.st.other_rtt.append((t0, dt))
        return m

    async def lab(self, lab_id: str, action: str, *, action_id: str | None = None, dup: bool = True, **f) -> dict:
        payload = {"lab_id": lab_id, "action_id": action_id or uuid.uuid4().hex, "action": action, **f}
        t0 = time.perf_counter()
        m = await self.req("EXP_LAB", payload, "lab")
        self.__dict__.setdefault("lab_sent", collections.deque(maxlen=20)).append(
            (round(t0 - self.st.t0, 2), lab_id[-6:], action, m["type"], (m.get("payload") or {}).get("code")))
        if self.st.counted(t0):
            self.st.by_action.setdefault(action, []).append(time.perf_counter() - t0)
        if m["type"] == "ERROR":
            return m
        if dup and self.st.faults and random.random() < 0.05:                       # §11.2：5% 同 action_id 同內容重送
            d = await self.req("EXP_LAB", payload, "lab")
            if d["type"] == "RESULT" and d["payload"].get("duplicate"):
                self.st.err("dup_same_payload", injected=True)
            else:
                self.st.err(f"dup_same_payload unexpected {d['type']}:{d['payload'].get('code')}")
        return m

    async def move_to(self, x: float, z: float) -> None:
        self.note("move", x, z)
        self.last_sent = (x, z)
        if self.st.counted(time.perf_counter()):                 # 量測區間內送出的移動（CPU／動作的分母）
            self.st.pos_count("EXP_MOVE sent (measured)")
        await self.ws.send(json.dumps({"type": "EXP_MOVE", "payload": {"x": x, "z": z, "heading": 0}}))

    async def drop(self, code: int = 1000) -> None:
        self.expect_injected_close(code)
        await self.ws.close(code)
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)


CLOSED_ERRORS = (ConnectionError, websockets.ConnectionClosed)
KICK_CODE = 4000                                       # REST 重新登入：Server 以 4000 關掉舊連線
ALWAYS_ERROR_CODES = frozenset({1008, 1009, 1011})      # 洗訊息、訊息過大、keepalive／內部錯誤：注入不會產生


def close_codes(exc: BaseException) -> set[int]:
    """例外帶的 close code：websockets 的 rcvd／sent，或 SocketClosed 收到的 code。"""
    if isinstance(exc, websockets.ConnectionClosed):
        return {f.code for f in (exc.rcvd, exc.sent) if f is not None}
    code = getattr(exc, "code", None)
    return {code} if isinstance(code, int) else set()


def is_injected_close(exc: BaseException, clients: list[LabClient], marks: list[int],
                      raiser: LabClient | None = None) -> bool:
    """R-5：這個關閉造成的例外能不能算注入。三個條件都要成立：
    1. marks 之後（這一輪／這次請求開始後）有連線被注入關閉；
    2. 例外的 close code 是那次注入會產生的（被踢 4000、drop() 的 code）；沒有 code 時，
       只有在知道是哪條連線（raiser 或 SocketClosed.client）、且正是被注入關閉的那條時才算；
    3. 1008／1009／1011 一律是非注入錯誤，其他不是注入產生的 code 也是。"""
    if not isinstance(exc, CLOSED_ERRORS + (asyncio.TimeoutError,)):
        return False
    new = {c: c.injected_codes[m:] for c, m in zip(clients, marks) if c.injected_closes > m}
    if not new:
        return False
    owner = raiser or getattr(exc, "client", None)
    codes = close_codes(exc)
    if codes & ALWAYS_ERROR_CODES:
        return False
    if codes:
        if owner is not None:
            return owner in new and codes <= set(new[owner])
        return codes <= {x for v in new.values() for x in v}
    return owner is not None and owner in new


RECONNECT_WAIT_S = 15.0                                 # LEAVE_ROOM 前等注入的重連最多幾秒


async def back_from_injected_close(c: LabClient, wait_s: float | None = None) -> None:
    """注入的斷線／踢除還在重連：等它回來再送 LEAVE_ROOM。Server 把被踢的人留在島上（SPEC-EXP-SYNC §6.2），
    不送就還在舊房，下一次 JOIN_ROOM 回 ALREADY_IN_ROOM（W5.18 FX1）。非注入的關閉不等。"""
    wait_s = RECONNECT_WAIT_S if wait_s is None else wait_s
    for _ in range(int(wait_s / 0.05)):                  # 計次而不看時鐘（測試會凍結 perf_counter）
        if c.alive or not c.expect_close:
            return
        await asyncio.sleep(0.05)


def round_marks(clients: list[LabClient]) -> list[int]:
    """一輪開始時的注入關閉計數（is_injected_close 的 marks）。已宣告、還沒關上的注入（踢除還在 REST 登入：
    expect_close 為真、舊連線還開著）算在這一輪裡，否則落在這一輪的 4000 會被當成非注入（W5.17 RP2）。"""
    return [c.injected_closes - (1 if c.expect_close and c.alive and c.injected_closes else 0) for c in clients]


async def kick_relogin(c: LabClient, st: LabStats) -> None:
    """§11.2：REST 重新登入（被踢）。舊連線收到 close 4000，之後重連。"""
    c.expect_injected_close(KICK_CODE)
    c.note("kick_relogin")
    st.err("kick_relogin", injected=True)
    await c.login()                                    # 舊連線收到 KICKED／close 4000
    await asyncio.gather(c.task, return_exceptions=True)
    st.err(f"kicked_close_code={c.closed_code}", injected=True)
    await c.open()


def knocked_out(p: dict) -> bool:
    """P12（lab.py _w_knock）：答錯扣到體力歸零 → 回區域入口、離組；回覆的 result（或 private.result）帶 knocked_out。"""
    for r in (p.get("result"), (p.get("private") or {}).get("result") if isinstance(p.get("private"), dict) else None):
        if isinstance(r, dict) and r.get("knocked_out"):
            return True
    return False


def still_member(c, lab: dict | None) -> bool:
    return any(m.get("user") == c.name for m in (lab or {}).get("members", []))


ISLAND_HALF_WIDTH = 22.0   # backend/game/expedition/world.py HALF_WIDTH（工具不匯入 Server 模組）


def _pos_match(got, want) -> bool:
    """Server 位置取到小數兩位；容許 0.011。"""
    return got is not None and all(isinstance(v, (int, float)) for v in got) \
        and abs(got[0] - want[0]) <= 0.011 and abs(got[1] - want[1]) <= 0.011


def _sun(lab: dict) -> dict:
    return ((lab or {}).get("controls") or {}).get("sun") or {}


class Room:
    """一間擴充房：甲、乙一組反覆做實驗；丙、丁每秒移動 10 次（§11.1）。"""

    def __init__(self, idx: int, clients: list[LabClient], st: LabStats, args, seam) -> None:
        self.idx, self.clients, self.st, self.args, self.seam = idx, clients, st, args, seam
        self.next_disconnect = time.perf_counter() + random.uniform(30, args.disconnect_every)
        self.rounds = 0
        self.island_rounds = 0                                   # 這座島上做了幾輪（--rounds-per-island）
        self.final_wait_s = 5.0                                  # 最後位置：停下後最多等幾秒（測試設 0）
        self.code: str | None = None                  # --no-room-churn：沿用的房號
        self.kept_outcomes: collections.Counter = collections.Counter()   # --no-room-churn：收工前的關主結果

    def declare(self, c: LabClient, payload: dict) -> dict:
        """client/app.py _declare：AUTH features 有 pos_batch_v1 才宣告（--pos-batch off：照舊 Client）。"""
        c.redeclare = None                                        # Client 自己送了 CREATE／JOIN：不再重新宣告（W5q）
        if getattr(self.args, "pos_batch", "auto") == "auto" and "pos_batch_v1" in c.features:
            payload["pos_batch_v1"] = True
            c.pos_batch_auto = True
        return payload

    async def check_final_positions(self, marks: list[int]) -> None:
        """W5m：移動停下後，每位其他玩家都要收到每位走動者最後送出的位置（逐則或合併）。注入斷線的人不算。
        0.5 秒內收到算 seen；之後再等到 5 秒：收到算 late（記延遲），還沒收到算 MISSING，並問 Server 它記的位置。"""
        t_stop = time.perf_counter()
        await asyncio.sleep(0.5)                                  # 合併每 0.1 秒一則；待送的位置由計時器送出
        movers = self.clients[2:]
        pending = []
        for m in movers:
            if m.last_sent is None or not m.alive or m.injected_closes != marks[self.clients.index(m)]:
                continue
            # SPEC-EXP §EXP_MOVE：位置限制在島的範圍內（東西 ±ISLAND_HALF_WIDTH）；走動者的圓會碰到邊
            x = max(-ISLAND_HALF_WIDTH, min(ISLAND_HALF_WIDTH, m.last_sent[0]))
            want = (round(x, 2), round(m.last_sent[1], 2))
            for o in self.clients:
                if o is m or not o.alive or o.injected_closes != marks[self.clients.index(o)]:
                    continue
                if _pos_match(o.seen_pos.get(m.name), want):
                    self.st.pos_count("final position seen")
                else:
                    pending.append((m, o, want, o.seen_pos.get(m.name)))
        end = t_stop + self.final_wait_s
        while pending and time.perf_counter() < end:
            await asyncio.sleep(0.1)
            still = []
            for m, o, want, got0 in pending:
                if _pos_match(o.seen_pos.get(m.name), want):
                    self.st.pos_count("final position late (0.5–5 s)")
                    self.st.pos_late.append(round((o.seen_at.get(m.name, time.perf_counter()) - t_stop) * 1000))
                    self.st.pos_late_at.append((round(time.time() - (time.perf_counter() - t_stop), 3), self.idx,
                                                self.st.pos_late[-1]))   # 走動者停下的牆上時刻、房、延遲（對 Server 的 GC 時間線）
                else:
                    still.append((m, o, want, got0))
            pending = still
        for m, o, want, got0 in pending:
            server = None
            if self.seam is not None:
                try:
                    server = await self.seam("POST", "/_loadtest/pos", {"user": m.name})
                except Exception as exc:                         # 只是現場資料
                    server = {"error": repr(exc)}
            alive = o.alive and m.alive and o.injected_closes == marks[self.clients.index(o)] \
                and m.injected_closes == marks[self.clients.index(m)]
            self.st.pos_count("final position MISSING after 5 s" if alive else "final position: closed while waiting")
            self.st.sample("final position", observer=o.name, mover=m.name, want=want, got_at_0_5s=got0,
                           got_at_5s=o.seen_pos.get(m.name), server=server, batch=("pos_batch_v1" in o.features),
                           mover_events=list(getattr(m, "ev_hist", []))[-5:])

    def fresh_for_round(self) -> bool:
        """--w4-traffic：隔輪沿用存檔。探針（每人一次，存在 eai.probes_seen）優先於學徒追問（X-1），
        每輪 fresh 會清掉 probes_seen，追問就永遠不出現；沿用存檔的輪次完成實驗時改出追問（I-12）。"""
        return not (self.st.w4 and self.rounds % 2 == 1)

    async def _wait_lab(self, c: LabClient, lab_id: str, pred, timeout: float = 40) -> dict:
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            lab = c.labs.get(lab_id)
            if lab is not None and pred(lab):
                return lab
            await asyncio.sleep(0.05)
        raise TimeoutError(f"lab state not reached: {c.labs.get(lab_id, {}).get('phase')}")

    async def movers(self, enc: dict, stop: asyncio.Event) -> None:
        async def one(c: LabClient, k: int) -> None:
            i, last_probe = 0, 0.0
            while not stop.is_set() and c.alive:
                i += 1
                await c.move_to(enc["x"] + 8 + 3 * math.cos(i / 10 + k), enc["z"] + 8 + 3 * math.sin(i / 10 + k))
                now = time.perf_counter()
                if now - last_probe > 2:                          # §11.3 一般訊息：LIST_ROOMS、EXP_CHAT
                    last_probe = now
                    asyncio.create_task(self._probe(c, "LIST_ROOMS", {}))
                if now - c.last_chat > 6:                         # 跨輪保留：同一座島上一輪的聊天也算（CHAT_INTERVAL）
                    c.last_chat = now
                    asyncio.create_task(self._probe(c, "EXP_CHAT", {"text": f"hi {i}"}))
                    if self.st.w4:                                # W4：學徒模式切換（EXP_GUIDE，protocol 414）
                        self.st.w4_count("EXP_GUIDE mode")
                        asyncio.create_task(self._probe(c, "EXP_GUIDE",
                                                        {"action": random.choice(["follow", "hidden", "muted"])}))
                await asyncio.sleep(1 / self.args.rate)
        await asyncio.gather(*(one(c, k) for k, c in enumerate(self.clients[2:])))

    async def _probe(self, c: LabClient, t: str, payload: dict, expect: tuple[str, ...] = ()) -> None:
        mark = c.injected_closes
        if c.expect_close or not c.alive:
            # 已宣告注入關閉（被踢：REST 重新登入還在路上）而尚未重連，或連線已斷：不送。否則 Server 的 4000
            # 會在等待中到達，而 mark 已含這次注入，被誤記為非注入錯誤（G01 長跑的 LIST_ROOMS SocketClosed）。
            # 非注入的斷線由讀取迴圈記錯，這裡不重複記。
            return
        try:
            m = await c.req(t, payload, "other")
            if m["type"] == "ERROR" and m["payload"].get("code") in expect:      # 規格內的拒絕（呼叫端註明出處）
                self.st.w4_count(f"{t}:{m['payload'].get('code')} (expected)")
            elif m["type"] == "ERROR":
                self.st.err(f"{t}:{m['payload'].get('code')}")
        except (ConnectionError, asyncio.TimeoutError, websockets.ConnectionClosed) as exc:
            if not is_injected_close(exc, [c], [mark], raiser=c):
                self.st.err(f"{t} {type(exc).__name__}")

    async def round(self) -> None:
        a, b = self.clients[0], self.clients[1]
        fresh = self.fresh_for_round()
        self.rounds += 1
        marks = [c.injected_closes for c in self.clients]
        rpi = getattr(self.args, "rounds_per_island", 0)
        if self.code is not None and rpi and self.island_rounds >= rpi:   # 附加變體：這座島做滿了，收工換新島
            self.st.pos_count("islands finished after --rounds-per-island")
            outcomes, self.kept_outcomes = self.kept_outcomes, collections.Counter()
            await self.leave_all(outcomes)
        keep = bool(getattr(self.args, "no_room_churn", False)) and self.code is not None
        self.island_rounds = self.island_rounds + 1 if keep else 1
        if keep:                                                  # 同一座島再做一輪（§11.2 的循環不含換島）
            self.st.pos_count("rounds on the kept island")
            for c in self.clients:
                c.labs = {}
            r = await self.seam("POST", "/_loadtest/reset_round", {"user": a.name, "encounter_id": LAB_ENC,
                                                                   "boss": G08_BOSS if self.st.g08 else None})
            if isinstance(r, dict) and r.get("skipped"):
                self.st.pos_count("reset_round skipped (still in an encounter)")
                self.st.sample("reset_round skipped", reply=r)
        else:
            for c in self.clients:
                c.world, c.world_ev, c.labs = None, asyncio.Event(), {}
            a.note("CREATE_ROOM")
            r = await a.req("CREATE_ROOM", self.declare(a, {"mode": "expedition", "pack_id": self.args.pack,
                                                            "team_size": 4, "exp_ai_v1": True, "fresh": fresh}), "other")
            if r["type"] != "RESULT" or r["payload"].get("exp_ai") != 1:
                self.st.err(f"CREATE_ROOM {r['payload'].get('code')}")
                await asyncio.sleep(1)
                return
            code = r["payload"]["code"]
            for c in self.clients[1:]:
                c.note("JOIN_ROOM", code)
                j = await c.req("JOIN_ROOM", self.declare(c, {"code": code, "team": "A", "exp_ai_v1": True,
                                                              "fresh": fresh}), "other")
                if j["type"] != "RESULT":
                    self.st.err(f"JOIN_ROOM {j['payload'].get('code')}")
                    self.st.sample(f"JOIN_ROOM {j['payload'].get('code')}", user=c.name, code=code, reply=j["payload"],
                                   members=await self._where())
            await asyncio.gather(*(asyncio.wait_for(c.world_ev.wait(), 20) for c in self.clients))
            await self.seam("POST", "/_loadtest/open_gates", {"user": a.name})
            self.code = code
            for c in self.clients:
                c.room_code = code
        enc = next(e for e in a.world["encounters"] if e["encounter_id"] == LAB_ENC)
        stop = asyncio.Event()
        mv = asyncio.create_task(self.movers(enc, stop))
        try:
            await self._group(a, b, enc)
        finally:
            stop.set()
            await mv
        await self.check_final_positions(marks)
        outcomes = await self._boss() if self.st.g08 else collections.Counter()
        if getattr(self.args, "no_room_churn", False):
            self.kept_outcomes.update(outcomes)                   # 收工（最後離房）時才算進已收工場次
            return
        await self.leave_all(outcomes)

    async def _where(self) -> list[dict]:
        """錯誤現場：每位成員本端的狀態、近期事件，與 Hub 認為他在哪（/_loadtest/room_of；拿不到就記原因）。"""
        out = []
        for c in self.clients:
            try:
                srv = await self.seam("POST", "/_loadtest/room_of", {"user": c.name}) if self.seam else None
            except Exception as exc:                       # noqa: BLE001
                srv = {"seam_error": repr(exc)}
            out.append({"user": c.name, "alive": c.alive, "room_code": c.room_code,
                        "world": c.world_ev.is_set(), "redeclare": c.redeclare, "server": srv,
                        "events": [e for e in getattr(c, "ev_hist", ()) if e[1] != "move"][-12:]})
        return out

    async def leave_all(self, outcomes: collections.Counter) -> None:
        self.code = None
        for c in self.clients:
            c.room_code = None
        left = 0
        for c in self.clients:
            await back_from_injected_close(c)
            if c.alive:
                c.note("LEAVE_ROOM")
                r = await c.req("LEAVE_ROOM", {}, "other")
                left += r["type"] == "RESULT"
                c.note("LEAVE_ROOM reply", r["type"])
            else:
                c.note("LEAVE_ROOM skipped: socket not open")
        if left == len(self.clients):                             # 場次收工：這些結果必須都在資料庫裡（§2.3）
            for (name, kind), n in outcomes.items():
                d = self.st.g08_closed.setdefault(name, {})
                d[kind] = d.get(kind, 0) + n

    async def _group(self, a: LabClient, b: LabClient, enc: dict) -> None:
        st = self.st
        for c in (a, b):
            await c.move_to(enc["x"], enc["z"] + 1)
            await asyncio.sleep(0.06)
        r = await a.req("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"}, "lab")
        if r["type"] != "RESULT":
            st.err(f"EXP_INTERACT {r['payload'].get('code')}")
            return
        lab_id = r["payload"]["lab"]["lab_id"]
        st.groups += 1
        for c in (a, b):
            c.knocked = None
        j = await b.lab(lab_id, "join")
        if j["type"] == "ERROR":
            st.err(f"EXP_LAB join:{j['payload'].get('code')}")
            st.sample("join", user=b.name, reply=j["payload"], opened_at=getattr(b, "opened_at", None),
                      boss=b.boss_state() if st.g08 else None, bpub=getattr(b, "bpub", None))
        await a.lab(lab_id, "start")
        roles = {}

        async def decide(c: LabClient, delay: float, may_observe: bool) -> None:     # §11.2：一人延遲 0–25 秒
            await asyncio.sleep(delay)
            if may_observe and random.random() < 0.1:
                roles[c.name] = "observe"
                await c.lab(lab_id, "observe")
            else:
                roles[c.name] = "predict"
                if st.w4 and random.random() < 0.1:                   # W4：預測中求助（EXP_GUIDE help，H-7）
                    st.w4_count("EXP_GUIDE help")
                    # w4-companion §3：沒有提示卷時照現行回錯誤（lab_hint：INVALID_MESSAGE）
                    await self._probe(c, "EXP_GUIDE", {"action": "help"}, expect=("INVALID_MESSAGE",))
                choice_id, level = predict_choice(getattr(self.args, "sure_wrong_share", 0.0),
                                                  first=not getattr(c, "predicted_once", False),
                                                  sure_wrong=getattr(c, "sure_wrong", False))
                c.predicted_once = True
                if level == 3:
                    c.sure_wrong = True
                    st.g08_count("sure-wrong player (first predict wrong at confidence 3)")
                await c.lab(lab_id, "predict", choice_id=choice_id, level=level)
                if st.w4 and delay == 0 and random.random() < 0.15:   # W4：已鎖定、提早轉入私人副本（continue_solo）
                    m = await c.lab(lab_id, "continue_solo", dup=False)
                    st.w4_count("continue_solo")
                    if m["type"] == "RESULT" and (m["payload"].get("lab") or {}).get("lab_id"):
                        partner = b if c is a else a
                        partner.frozen_watch[c.name] = (lab_id, partner.seen_pos.get(c.name))   # SPEC-EXP-LAB §2.5
                        gone[c.name] = asyncio.create_task(self._solo_copy(c, m["payload"]["lab"], enc))
                    else:
                        st.err(f"EXP_LAB continue_solo:{m['payload'].get('code')}")
        gone: dict[str, asyncio.Task] = {}
        late = random.choice([a, b])
        await asyncio.gather(decide(a, 0 if late is b else random.uniform(0, 25), late is a),
                             decide(b, 0 if late is a else random.uniform(0, 25), late is b))
        stay = [c for c in (a, b) if c.name not in gone]
        lab = await self._wait_lab(stay[0], lab_id, lambda x: x.get("phase") in ("operate", "closed", "revealed"))
        author = None
        if lab["phase"] == "operate":
            if st.w4 and len(stay) == 2:                              # W4：查證／講解席位送草稿（protocol 424）
                author = next((c for c in stay for m in lab.get("members", []) if m.get("user") == c.name
                               and any(r in (m.get("role") or "") for r in ("verifier", "explainer"))), None)
                if author is not None and roles.get(author.name) == "predict":
                    st.w4_count("draft")
                    d = await author.lab(lab_id, "draft", dup=False, text=f"draft {author.name} {uuid.uuid4().hex[:6]}")
                    if d["type"] == "ERROR":
                        st.err(f"EXP_LAB draft:{d['payload'].get('code')}")
                        author = None
                else:
                    author = None
            if len(stay) == 2:
                await self._operate(a, b, lab_id)
            elif roles.get(stay[0].name) == "predict":
                await self._operate_alone(stay[0], lab_id)
            for c in stay:
                if roles.get(c.name) == "predict" and c.alive:
                    lab = await self._wait_lab(c, lab_id, lambda x: x.get("phase") == "revealed")
                    if not still_member(c, lab):
                        await asyncio.sleep(0.2)                        # 回覆與 EXP_LAB 推播可能先後到
                        if getattr(c, "knocked", None) is not None and not still_member(c, c.labs.get(lab_id)):
                            st.w4_count("knocked out at reveal (P12)")  # 合法：已離組，不能看草稿、交證據
                            continue
                    if author is not None and c is not author:          # W4：共同揭曉後展開組員草稿（PM-4）
                        st.w4_count("draft_view")
                        before = c.labs.get(lab_id)
                        d = await c.lab(lab_id, "draft_view", dup=False, user=author.name)
                        if d["type"] == "ERROR":
                            st.err(f"EXP_LAB draft_view:{d['payload'].get('code')}")
                            st.sample("draft_view", viewer=c.name, author=author.name, reply=d["payload"],
                                      viewer_opened_at=getattr(c, "opened_at", None),
                                      author_opened_at=getattr(author, "opened_at", None),
                                      roles=dict(roles), lab_before=before, lab_now=c.labs.get(lab_id),
                                      viewer_hist=[x for x in getattr(c, "lab_hist", []) if x[1] == lab_id[-6:]],
                                      viewer_sent=list(getattr(c, "lab_sent", [])),
                                      author_sent=list(getattr(author, "lab_sent", [])), is_a=c is a)
                    await self._evidence(c, lab_id)
        if gone:
            await asyncio.gather(*gone.values(), return_exceptions=True)
        for c in stay:
            lab = c.labs.get(lab_id) or {}
            if c.alive and any(m.get("user") == c.name for m in lab.get("members", [])) and lab.get("phase") != "closed":
                m = await c.lab(lab_id, "leave", dup=False)
                if m["type"] == "ERROR":
                    st.err(f"EXP_LAB leave:{m['payload'].get('code')}")
        st.groups_done += 1

    async def _evidence(self, c: LabClient, lab_id: str) -> None:
        m = await c.lab(lab_id, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
        v = (m["payload"].get("private") or {}).get("variant") if m["type"] == "RESULT" else None
        if v and v.get("item_id") in VARIANT_OK and not getattr(c, "sure_wrong", False):   # 變式答對會解決 sure_wrong
            m = await c.lab(lab_id, "transfer", item_id=v["item_id"], choice_ids=VARIANT_OK[v["item_id"]])
        if self.st.w4 and m["type"] == "RESULT":
            await self._followup(c, (m["payload"].get("result") or {}).get("followup"))

    async def _followup(self, c: LabClient, fu: dict | None) -> None:
        """W4：實驗完成後的學徒追問卡（I-12）以 EXP_TALK stage=followup 作答：點選、文字或略過。"""
        if not fu:
            return
        how = random.choice(["answer", "answer", "skip"])
        if how == "skip":
            payload = {"encounter_id": LAB_ENC, "stage": "followup", "skip": True}
        elif fu.get("modality") == "choice" and fu.get("choices"):
            payload = {"encounter_id": LAB_ENC, "stage": "followup", "choice_id": random.choice(fu["choices"])["choice_id"]}
        else:
            payload = {"encounter_id": LAB_ENC, "stage": "followup", "text": "因為太陽比較高，影子比較短"}
        self.st.w4_count(f"followup {how} {fu.get('modality')}")
        m = await c.req("EXP_TALK", payload, "other")
        if m["type"] == "ERROR":
            self.st.err(f"EXP_TALK followup:{m['payload'].get('code')}")

    async def _solo_copy(self, c: LabClient, solo: dict, enc: dict | None = None) -> None:
        """W4 continue_solo 之後：在私人副本裡自己轉到正午、交證據（與追問），離開副本。"""
        sid = solo["lab_id"]
        rev = _sun(solo).get("rev", 0)
        for v in ("a45", NOON):
            await asyncio.sleep(1.0)
            before = c.labs.get(sid)
            m = await c.lab(sid, "move", control_id="sun", value_id=v, rev=rev)
            if m["type"] == "ERROR":
                self.st.err(f"EXP_LAB solo move:{m['payload'].get('code')}")
                self.st.sample("solo move", sent={"lab_id": sid, "value_id": v, "rev": rev}, reply=m["payload"],
                               solo_at_continue=solo, lab_before=before, lab_now=c.labs.get(sid))
                return
            rev = _sun(m["payload"]["lab"]).get("rev", rev)
        await self._evidence(c, sid)
        m = await c.lab(sid, "leave", dup=False)
        if m["type"] == "ERROR":
            self.st.err(f"EXP_LAB solo leave:{m['payload'].get('code')}")
        elif enc is not None:                                     # 離開副本後走一步：原組還在預測時，這個位置不能送到原組（§2.5）
            await asyncio.sleep(0.1)
            await c.move_to(enc["x"] - 6, enc["z"] + 2)
            watching = [o for o in self.clients if c.name in o.frozen_watch
                        and (o.labs.get(o.frozen_watch[c.name][0]) or {}).get("phase") == "predict"]
            self.st.pos_count("departed moved while the group predicts" if watching
                              else "departed moved after the group's predict closed")

    async def _operate_alone(self, c: LabClient, lab_id: str) -> None:
        """另一人 continue_solo 之後原組只剩一人：控制在自己手上，直接轉到正午（不注入斷線）。"""
        lab = await self._wait_lab(c, lab_id, lambda x: _sun(x).get("holder") == c.name, timeout=15)
        rev = _sun(lab).get("rev", 0)
        for v in ("a45", NOON):
            await asyncio.sleep(1.0)
            m = await c.lab(lab_id, "move", control_id="sun", value_id=v, rev=rev)
            if m["type"] == "ERROR":
                self.st.err(f"EXP_LAB alone move:{m['payload'].get('code')}")
                return
            rev = _sun(m["payload"]["lab"]).get("rev", rev)

    async def _operate(self, a: LabClient, b: LabClient, lab_id: str) -> None:
        st = self.st
        by = {a.name: a, b.name: b}
        lab = a.labs[lab_id]
        holder = by.get(_sun(lab).get("holder"))
        if holder is None:
            st.err("operate without holder")
            return
        other = b if holder is a else a
        if st.faults and time.perf_counter() >= self.next_disconnect:          # §11.2：每組每 2 分鐘斷線重連一次
            self.next_disconnect = time.perf_counter() + self.args.disconnect_every
            st.err("disconnect_reconnect", injected=True)
            await holder.drop()
            lab = await self._wait_lab(other, lab_id, lambda x: _sun(x).get("holder") in (None, other.name)
                                       or any(m.get("user") == holder.name and not m.get("online")
                                              for m in x.get("members", [])), timeout=15)
            if _sun(lab).get("holder") != other.name:
                t = await other.lab(lab_id, "take", dup=False, control_id="sun", rev=_sun(lab)["rev"])  # L11
                if t["type"] == "ERROR":
                    st.err(f"EXP_LAB take:{t['payload'].get('code')}")
                    return
            asyncio.create_task(self._reconnect(holder, 2.0))
            holder = other
        rev = _sun(holder.labs[lab_id]).get("rev", 0)
        cur = _sun(holder.labs[lab_id]).get("value_id")
        if st.w4 and random.random() < 0.2:                       # W4：讓出角色控制（role_yield），再接回
            st.w4_count("role_yield")
            y = await holder.lab(lab_id, "role_yield", dup=False)
            if y["type"] == "ERROR":
                st.err(f"EXP_LAB role_yield:{y['payload'].get('code')}")
            else:
                rev = _sun(y["payload"]["lab"]).get("rev", rev)
                t = await holder.lab(lab_id, "take", dup=False, control_id="sun", rev=rev)
                if t["type"] == "ERROR":
                    st.err(f"EXP_LAB take after role_yield:{t['payload'].get('code')}")
                    return
                rev = _sun(t["payload"]["lab"]).get("rev", rev)
        for _ in range(random.randint(3, 6)):                     # §11.2：move 3–6 次（每秒 1 次）
            await asyncio.sleep(1.0)
            if st.faults and random.random() < 0.03:              # 舊 rev
                e = await holder.lab(lab_id, "move", dup=False, control_id="sun", value_id=SWEEP[0], rev=rev + 7)
                st.err(f"stale_rev->{e['type']}:{e['payload'].get('code')}", injected=True)
            value = random.choice([v for v in SWEEP if v != cur])
            if st.faults and random.random() < 0.01:              # 同 action_id 換內容
                aid = uuid.uuid4().hex
                m = await holder.lab(lab_id, "move", action_id=aid, dup=False, control_id="sun", value_id=value, rev=rev)
                other_v = next(v for v in SWEEP if v != value)
                d = await holder.req("EXP_LAB", {"lab_id": lab_id, "action_id": aid, "action": "move",
                                                 "control_id": "sun", "value_id": other_v, "rev": rev}, "lab")
                st.err(f"dup_changed_payload->{d['type']}:{d['payload'].get('code')}", injected=True)
            else:
                m = await holder.lab(lab_id, "move", control_id="sun", value_id=value, rev=rev)
            if m["type"] == "ERROR":
                st.err(f"EXP_LAB move:{m['payload'].get('code')}")
                lab = holder.labs.get(lab_id) or {}
            else:
                lab = m["payload"]["lab"]
            rev, cur = _sun(lab).get("rev", rev), _sun(lab).get("value_id", value)
        m = await holder.lab(lab_id, "move", control_id="sun", value_id=NOON, rev=rev)     # 正午 → 揭曉
        if m["type"] == "ERROR":
            st.err(f"EXP_LAB move noon:{m['payload'].get('code')}")

    async def _boss_sample(self, where: str, c: LabClient, state: dict, reply: dict) -> None:
        """關主戰中非預期的拒絕：本端用來決定的狀態、收到的戰況、近期事件（含踢除／重連）與 Server 的看法。"""
        try:
            srv = await self.seam("POST", "/_loadtest/boss_state", {"user": c.name})
        except Exception as exc:                           # noqa: BLE001
            srv = {"seam_error": repr(exc)}
        self.st.sample(where, user=c.name, state=state, reply=reply.get("payload"), now=c.boss_state(), server=srv,
                       opens=getattr(c, "opens_n", None), frames=list(getattr(c, "bhist", ()))[-8:],
                       events=[e for e in getattr(c, "ev_hist", ()) if e[1] != "move"][-12:])

    async def _boss_reconnect(self, c: LabClient) -> None:
        """G08 §A.5／§G.1：選前斷線、寬限期內回來，拿回 mode_offer（倒數不重計）。"""
        self.st.g08_count("reconnect before choosing")
        await c.drop(1000)
        await c.open()

    async def _resend(self, c: LabClient, t: str, payload: dict) -> None:
        """同一回合再送一次：裁定 (a)，已定案 → ALREADY_SUBMITTED（規格內，記在覆蓋率）。"""
        r = await c.req(t, payload, "other")
        code = r["payload"].get("code") if r["type"] == "ERROR" else None
        if code == "ALREADY_SUBMITTED":
            self.st.g08_count(f"{t} resend:ALREADY_SUBMITTED (expected)")
        else:
            self.st.err(f"{t} resend:{r['type']}:{code}")

    async def _state(self, c: LabClient) -> dict:
        """本人這一回合的狀態：--g08-blind 只看收到的訊框；否則問 seam（每次決策一個 HTTP 請求，記在覆蓋率）。"""
        if getattr(self.args, "g08_blind", False):
            return c.boss_state()
        self.st.g08_count("seam boss_state")
        return await self.seam("POST", "/_loadtest/boss_state", {"user": c.name})

    async def _settled_late(self, c, rnd: int, now: dict, wait_s: float = 8.0) -> dict:
        """ALREADY_SUBMITTED while the round still reads `offered`: the choice came after the player's own deadline
        but before the server's timer wrote the timeout (boss_modes: now >= deadline). Wait for that timeout."""
        end = time.perf_counter() + wait_s
        while (now.get("in_battle") and now.get("round") == rnd and now.get("mode") == "offered"
               and time.perf_counter() < end):
            await asyncio.sleep(0.25)
            now = await self._state(c)
        return now

    async def _boss(self) -> collections.Counter:
        """--g08-traffic：全房打第三區關主。講的回合每人照 pick_boss_mode 選；回傳每人 answered／unanswered 次數
        （只算方式回合：free／compose 作答 → answered；skip、逾時 → unanswered；SPEC-EVENT G08）。"""
        st, out = self.st, collections.Counter()
        cs = [c for c in self.clients if c.alive]
        if not cs:
            return out
        enc = next((e for e in (cs[0].world or {}).get("encounters", []) if e["encounter_id"] == G08_BOSS), None)
        if enc is None:
            st.err("g08: no zone-3 boss in EXP_WORLD")
            return out
        kmarks = dict(zip((c.name for c in cs), round_marks(cs)))   # 注入的踢除／斷線：從這裡起算
        ready = await self.seam("POST", "/_loadtest/boss_ready", {"user": cs[0].name, "zone": G08_ZONE})
        if ready.get("opened"):                                    # fresh: false 沿用的島，關主已打倒
            st.g08_count("boss already beaten (kept island)")
            return out
        for c in cs:
            c.boss_reset()
            await c.move_to(enc["x"], enc["z"] + 1)
        left_out: list = []
        for c in cs:
            r = await c.req("EXP_INTERACT", {"encounter_id": G08_BOSS}, "other")
            if r["type"] == "ERROR" and r["payload"].get("code") == "TOO_FAR":    # 位置還沒到（剛重連）：再走一次
                pos1 = await self.seam("POST", "/_loadtest/pos", {"user": c.name, "encounter_id": G08_BOSS})
                await c.move_to(enc["x"], enc["z"] + 1)
                await asyncio.sleep(0.5)
                r = await c.req("EXP_INTERACT", {"encounter_id": G08_BOSS}, "other")
                if r["type"] == "ERROR" and r["payload"].get("code") == "TOO_FAR":
                    pos2 = await self.seam("POST", "/_loadtest/pos", {"user": c.name, "encounter_id": G08_BOSS})
                    st.sample("EXP_INTERACT boss:TOO_FAR", user=c.name, client_enc={"x": enc["x"], "z": enc["z"]},
                              client_seed=(c.world or {}).get("seed"), cs0_seed=(cs[0].world or {}).get("seed"),
                              server_first=pos1, server_second=pos2, events=list(getattr(c, "ev_hist", [])))
            if r["type"] == "ERROR" and r["payload"].get("code") == "BUSY" and c.injected_closes > kmarks[c.name]:
                # 集合時他被踢（寬限中、不在線）：只等在線的人，戰鬥已開始、他進不去（coop._rally_check）。注入的結果
                st.g08_count("kicked while the rally filled: left out (expected)")
                left_out.append(c)
                continue
            if r["type"] == "ERROR":
                st.err(f"EXP_INTERACT boss:{r['payload'].get('code')}")
                return out
        cs = [c for c in cs if c not in left_out]
        st.g08_count("battles")
        plans: dict[tuple[str, int], str] = {}
        timed: set[tuple[str, int]] = set()
        end = time.perf_counter() + BOSS_MAX_S
        while time.perf_counter() < end:
            states = [await self._state(c) for c in cs]
            opened = [getattr(c, "opens_n", 0) for c in cs]       # 讀狀態時的連線；之後重連過 → 這份狀態作廢
            for (name, rnd), act in plans.items():                 # 不選的人：回合過了就是逾時（Server 記一筆）
                s = states[[c.name for c in cs].index(name)]
                if act == "wait" and (name, rnd) not in timed and (not s.get("in_battle") or s["round"] > rnd
                                                                   or s.get("mode") in ("timeout", "disconnected")):
                    timed.add((name, rnd))
                    out[(name, "unanswered")] += 1
                    st.g08_count("timeout")
            if not any(s.get("in_battle") for s in states):
                st.boss_s.append(round(time.perf_counter() - (end - BOSS_MAX_S), 2))
                break
            acted = False
            for c, s, o in zip(cs, states, opened):
                if getattr(c, "opens_n", 0) != o:
                    # 讀完狀態後被踢／重連：Server 可能已讓他退出戰鬥（game.py on_disconnect），EXP_WORLD 已重置本端；
                    # 用舊狀態送出會被拒（WRONG_STEP）。下一圈重讀（W5.18 KX4）
                    st.g08_count("state stale after a reconnect (re-read)")
                    continue
                if not s.get("in_battle") or s["answered"] or not s["alive"]:
                    continue
                rnd, mode = s["round"], s.get("mode")
                if mode == "offered":
                    act = plans.setdefault((c.name, rnd), pick_boss_mode(c.name, rnd))
                    if act == "wait" and s.get("members", len(cs)) < 2:
                        # 單人戰沒有方式倒數（specs/protocol.md G08：left_s = null），等不到逾時；真人會選，工具也選
                        act = plans[(c.name, rnd)] = "free"
                        st.g08_count("wait -> free (solo battle has no mode timeout)")
                    if act == "wait":
                        continue
                    if act == "reconnect":
                        await self._boss_reconnect(c)
                        act = "free"
                    base = {"encounter_id": G08_BOSS, "round": rnd}
                    await c.req("EXP_BOSS_MODE", {**base, "mode": "ready"}, "other")
                    r = await c.req("EXP_BOSS_MODE", {**base, "mode": act}, "other")
                    acted = True
                    if r["type"] == "ERROR":
                        now = await self._state(c)
                        if r["payload"].get("code") == "ALREADY_SUBMITTED":
                            now = await self._settled_late(c, rnd, now)
                        if r["payload"].get("code") in ("ALREADY_SUBMITTED", "WRONG_STEP") and (
                                not now.get("in_battle") or now["round"] > rnd
                                or (now["round"] == rnd and now.get("mode") in ("timeout", "disconnected"))):
                            # 選擇晚於本人的截止（選前重連、慢回應）：Server 已記逾時，回合可能已結算（§G.1 裁定 a）
                            out[(c.name, "unanswered")] += 1
                            st.g08_count("late choice after own deadline (expected)")
                        else:
                            st.err(f"EXP_BOSS_MODE:{r['payload'].get('code')}")
                            await self._boss_sample(f"EXP_BOSS_MODE:{r['payload'].get('code')}", c, s, r)
                        continue
                    st.g08_count(f"mode {act}")
                    blind = getattr(self.args, "g08_blind", False)
                    if blind and act == "skip":
                        c.bdone.add(rnd)
                    if random.random() < 0.2 and not (blind and act == "skip"):   # 回合還在才重送：最後一個 skip 會結算回合，
                        now = await self._state(c)   # 之後是別回合 → WRONG_STEP
                        if now.get("in_battle") and now["round"] == rnd:
                            await self._resend(c, "EXP_BOSS_MODE", {**base, "mode": act})
                    if act == "skip":
                        out[(c.name, "unanswered")] += 1
                        continue
                    s = await self._state(c)
                    mode = act
                if s.get("answer") is None:
                    continue
                payload = {"encounter_id": G08_BOSS, "level": 2, "answer": s["answer"]}
                r = await c.req("EXP_ANSWER", payload, "other")
                acted = True
                if r["type"] == "ERROR":
                    st.err(f"EXP_ANSWER boss:{r['payload'].get('code')}")
                    await self._boss_sample(f"EXP_ANSWER boss:{r['payload'].get('code')}", c, s, r)
                    continue
                c.bdone.add(rnd)
                if mode in ("free", "compose"):
                    out[(c.name, "answered")] += 1
                if random.random() < 0.1 and not getattr(self.args, "g08_blind", False):   # 回合還沒結算才重送
                    now = await self._state(c)
                    waiters = {n for (n, r_), a_ in plans.items() if r_ == rnd and a_ == "wait"}
                    others = [x for x, sx in zip(cs, states) if x is not c and sx.get("in_battle")
                              and not sx["answered"] and sx["alive"]]
                    if now.get("in_battle") and now["round"] == rnd and now["answered"] and now["waiting"] >= 1 \
                            and not waiters & {x.name for x in others}:
                        await self._resend(c, "EXP_ANSWER", payload)
            if not acted:
                await asyncio.sleep(0.25)
        else:
            st.err("g08: boss battle did not finish")
            snap = []
            for c in cs:                                   # 現場：本端與 Server 各自認為的回合（失敗時才多一次 seam）
                try:
                    srv = await self.seam("POST", "/_loadtest/boss_state", {"user": c.name})
                except Exception as exc:                   # noqa: BLE001
                    srv = {"seam_error": repr(exc)}
                snap.append({"user": c.name, "alive": c.alive, "bdone": sorted(getattr(c, "bdone", ())),
                             "frames": list(getattr(c, "bhist", ()))[-12:], "events": list(getattr(c, "ev_hist", ()))[-12:],
                             "client": (c.boss_state() if hasattr(c, "boss_state") else None), "server": srv})
            st.sample("g08: boss battle did not finish", room=getattr(cs[0], "room_code", None), clients=snap,
                      plans={f"{n}:{r}": a for (n, r), a in plans.items()}, timed=sorted(f"{n}:{r}" for n, r in timed))
        return out

    async def _reconnect(self, c: LabClient, after: float) -> None:
        await asyncio.sleep(after)
        try:
            await c.open()
        except Exception as exc:                                  # noqa: BLE001
            self.st.err(f"reconnect {type(exc).__name__}")

    async def loop(self, until: float) -> None:
        while time.perf_counter() < until:
            if not all(c.alive for c in self.clients):
                await asyncio.sleep(0.5)                          # 正在重連（注入）；非注入斷線已記錯
                if not all(c.alive for c in self.clients) and not any(c.expect_close for c in self.clients):
                    self.st.err("room stopped: a client socket closed")
                    return
                continue
            marks = round_marks(self.clients)
            try:
                await self.round()
            except Exception as exc:                              # noqa: BLE001
                # R-5：只有這一輪中注入的關閉、且 code 對得上才算注入（is_injected_close）。踢除可能已重連、
                # expect_close 已被 open() 清掉，所以看這一輪開始後的 injected_codes，不看 expect_close。
                if is_injected_close(exc, self.clients, marks):
                    self.st.err(f"round aborted by injected close: {type(exc).__name__}", injected=True)
                else:
                    self.st.err(f"round {type(exc).__name__}: {exc}"[:100])
                    self.st.sample(f"round {type(exc).__name__}", exc=repr(exc)[:300], members=await self._where())
                self.code, self.kept_outcomes = None, collections.Counter()    # 這一島的結果不算收工
                for c in self.clients:
                    c.room_code = None
                    try:
                        await back_from_injected_close(c)
                        if c.alive:
                            await c.req("LEAVE_ROOM", {}, timeout=10)
                    except Exception:                             # noqa: BLE001
                        pass
        if self.code is not None and all(c.alive for c in self.clients):     # --no-room-churn：最後才離房收工
            try:
                await self.leave_all(self.kept_outcomes)
            except Exception as exc:                              # noqa: BLE001
                self.st.err(f"final LEAVE_ROOM {type(exc).__name__}")


async def run_lab(args) -> dict:
    st = LabStats(warmup=args.warmup, faults=args.faults == "all", w4=bool(getattr(args, "w4_traffic", False)),
                  g08=bool(getattr(args, "g08_traffic", False)))
    base = args.server.rstrip("/")
    ws_url = base.replace("http", "ws", 1) + "/ws"
    seam_h = {"Authorization": f"Bearer {args.seam_token}"}
    stats_h = {"Authorization": f"Bearer {args.stats_token}"}
    limits = httpx.Limits(max_connections=50)
    async with httpx.AsyncClient(base_url=base, timeout=60, limits=limits) as http:

        async def seam(method: str, path: str, body: dict | None = None) -> dict:
            try:
                r = await http.request(method, path, json=body, headers=seam_h)
            except httpx.RemoteProtocolError:                     # keep-alive 連線剛被 Server 關掉：重送一次
                r = await http.request(method, path, json=body, headers=seam_h)
            r.raise_for_status()
            return r.json()

        rooms: list[Room] = []
        sem = asyncio.Semaphore(args.login_concurrency)

        async def make(name: str) -> LabClient:
            async with sem:
                c = LabClient(name, st, http, ws_url, args.password)
                await c.login()
                await c.open()
                return c
        for r in range(args.rooms):
            cs = await asyncio.gather(*(make(f"{args.prefix}{r:03d}{i}") for i in range(4)))
            rooms.append(Room(r, list(cs), st, args, seam))
        st.t0 = time.perf_counter()
        cpu0 = sum(os.times()[:2])
        until = st.t0 + args.warmup + args.duration

        async def poll() -> None:
            while time.perf_counter() < until + 5:
                row = {"t": round(time.perf_counter() - st.t0, 1)}
                try:
                    row["stats"] = (await http.get("/debug/stats", headers=stats_h)).json()
                    row["state"] = await seam("GET", "/_loadtest/state")
                except Exception as exc:                          # noqa: BLE001
                    row["error"] = repr(exc)
                st.server.append(row)
                await asyncio.sleep(10)

        async def kicks() -> None:                                # §11.2：全場每 5 分鐘一次 REST 重新登入（被踢）
            while True:
                await asyncio.sleep(args.kick_every)
                if time.perf_counter() >= until:
                    return
                room = random.choice(rooms)
                c = random.choice(room.clients[2:])
                if not c.alive:
                    continue
                await kick_relogin(c, st)
        pt = asyncio.create_task(poll())
        lt = asyncio.create_task(loop_lag_probe(st, until))
        kt = asyncio.create_task(kicks()) if kicks_enabled(args) else asyncio.create_task(asyncio.sleep(0))
        await asyncio.gather(*(rm.loop(until) for rm in rooms))
        kt.cancel()
        await asyncio.gather(pt, lt, return_exceptions=True)
        st.client_cpu_s = sum(os.times()[:2]) - cpu0
        final = await seam("GET", "/_loadtest/state")
        for rm in rooms:
            for c in rm.clients:
                if c.alive:
                    await c.drop()

    out = {"server": args.server, "rooms": args.rooms, "players": args.rooms * 4, "warmup_s": args.warmup,
           "duration_s": args.duration, "ai_mode": final.get("ai_mode"), "ai_calls": final.get("ai_calls"),
           "groups": st.groups, "groups_finished_by_clients": st.groups_done,
           "stuck_groups_at_end": final.get("active_labs"),
           "exp_lab": pcts([d for _, d in st.lab_rtt]), "other": pcts([d for _, d in st.other_rtt]),
           "exp_lab_by_action": {k: pcts(v) for k, v in sorted(st.by_action.items())},
           "exp_lab_p95_by_minute": by_minute(st.lab_rtt, st.t0 + st.warmup),
           "other_p95_by_minute": by_minute(st.other_rtt, st.t0 + st.warmup),
           "client_loop_lag": pcts([d for _, d in st.loop_lag]),
           "w4_traffic": st.w4, "w4_sent": dict(sorted(st.w4_sent.items())),
           "g08_traffic": st.g08, "g08_sent": dict(sorted(st.g08_sent.items())),
           "boss_battle_s": ({"n": len(st.boss_s), "p50": sorted(st.boss_s)[len(st.boss_s) // 2],
                              "p99": sorted(st.boss_s)[min(len(st.boss_s) - 1, int(.99 * len(st.boss_s)))],
                              "max": max(st.boss_s)} if st.boss_s else None),
           "pos_batch": getattr(args, "pos_batch", "auto"), "room_churn": not getattr(args, "no_room_churn", False), "rounds_per_island": getattr(args, "rounds_per_island", 0),
           "positions": dict(sorted(st.pos.items())),
           "positions_late_ms": sorted(st.pos_late),
           "positions_late_at": st.pos_late_at,
           "client_loop_lag_p95_by_minute": by_minute(st.loop_lag, st.t0 + st.warmup),
           "errors": st.errors, "error_samples": st.samples, "injected": st.injected, "client_cpu_s": round(st.client_cpu_s, 1),
           "server_samples": st.server, "inflight_sessions_at_end": final.get("inflight_sessions", [])}
    if args.check_db:
        out["check_db"] = check_db(args.check_db, final.get("inflight_sessions", []),
                                   g08_expect=st.g08_closed if st.g08 else None)
    return out


async def loop_lag_probe(st: LabStats, until: float, interval: float = 0.05) -> None:
    """Client 事件迴圈延遲：每 interval 秒醒一次，記晚了多久（暖身後才記）。RTT 在 Client 量，
    Client 忙時每個 RTT 都會被灌水；這條曲線和 RTT 並排，才分得出是 Client 還是 Server 慢（W5 drift）。"""
    while True:
        t = time.perf_counter()
        if t >= until:
            return
        await asyncio.sleep(interval)
        late = time.perf_counter() - t - interval
        if st.counted(t):
            st.loop_lag.append((t, max(0.0, late)))


def by_minute(samples: list[tuple[float, float]], start: float) -> list:
    """量測期間每分鐘的 p95（毫秒）：看延遲會不會隨時間變差。"""
    buckets: dict[int, list[float]] = {}
    for t, d in samples:
        buckets.setdefault(int((t - start) // 60), []).append(d)
    return [pcts(buckets[k]).get("p95_ms") for k in sorted(buckets)]


def check_db(path: str, inflight: list[int], g08_expect: dict | None = None) -> dict:
    """§11.3：重複結算（同 (username, attempt_id) 的 predicted > 1）與遺漏結算（已鎖首答沒有 predicted）。
    收工時仍在進行的場次另列：依 SYNC §3.2 下次登島記 restart_closed，不算遺漏。"""
    import sqlite3
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = lambda sql, *a: con.execute(sql, a).fetchone()[0]          # noqa: E731
    marks = ",".join("?" * len(inflight)) or "NULL"
    missing = ("SELECT COUNT(*) FROM exp_lab_actions a WHERE a.action = 'predict' AND a.session_id {} ({}) "
               "AND NOT EXISTS (SELECT 1 FROM expedition_evidence e WHERE e.session_id = a.session_id "
               "AND e.username = a.username AND e.lab_id = a.lab_id AND e.verb = 'predicted')")
    out = {"duplicate_settlements": q("SELECT COUNT(*) FROM (SELECT username, attempt_id FROM expedition_evidence "
                                      "WHERE verb = 'predicted' GROUP BY 1, 2 HAVING COUNT(*) > 1)"),
           "locked_predicts": q("SELECT COUNT(*) FROM exp_lab_actions WHERE action = 'predict'"),
           "predicted_rows": q("SELECT COUNT(*) FROM expedition_evidence WHERE verb = 'predicted'"),
           "missing_in_finished_sessions": q(missing.format("NOT IN", marks), *inflight),
           "unsettled_in_inflight_sessions": q(missing.format("IN", marks), *inflight),
           "evidence_rows": q("SELECT COUNT(*) FROM expedition_evidence"),
           "sessions": q("SELECT COUNT(*) FROM sessions"),
           "db_mb": round(os.path.getsize(path) / 1e6, 2)}
    cols = {r[1] for r in con.execute("PRAGMA table_info(expedition_evidence)")}
    if {"detail", "confidence", "verdict"} <= cols:
        out.update(_check_boss_picks(con))
    if g08_expect is not None:
        out.update(_check_g08(con, g08_expect))
    con.close()
    return out


def _check_boss_picks(con) -> dict:
    """W5v：關主個人化選題實際發生幾次（本人的 suggested {source: boss}，依 reason_key），與它的前提（信心 3 答錯的預測）。"""
    q = lambda sql: con.execute(sql).fetchone()[0]                   # noqa: E731
    boss = "verb = 'suggested' AND json_extract(detail, '$.source') = 'boss'"
    picks = con.execute(f"SELECT json_extract(detail, '$.reason_key'), COUNT(*) FROM expedition_evidence "
                        f"WHERE {boss} GROUP BY 1").fetchall()
    return {"boss_picks": {k: n for k, n in picks},
            "boss_pick_users": q(f"SELECT COUNT(DISTINCT username) FROM expedition_evidence WHERE {boss}"),
            "predicted_wrong_conf3": q("SELECT COUNT(*) FROM expedition_evidence "
                                       "WHERE verb = 'predicted' AND confidence = 3 AND verdict = 'wrong'")}


def _check_g08(con, expect: dict) -> dict:
    """G08 §G.1：每人每個講的回合恰一筆 answered（free／compose）或 unanswered。重複：同 attempt_id 的 answered、
    同 (場次, 關主, 回合) 的 unanswered 超過一筆。遺漏：已收工場次裡 Client 做過的結果，資料庫的「不同」結果比它少。"""
    q = lambda sql: con.execute(sql).fetchone()[0]                   # noqa: E731
    ans = ("verb = 'answered' AND path = 'boss' "
           "AND json_extract(detail, '$.answer_kind') IN ('explain', 'compose')")
    db: dict = {}
    for u, n in con.execute(f"SELECT username, COUNT(DISTINCT attempt_id) FROM expedition_evidence WHERE {ans} "
                            "GROUP BY 1"):
        db.setdefault(u, {})["answered"] = n
    for u, n in con.execute("SELECT username, COUNT(*) FROM (SELECT DISTINCT username, session_id, encounter_id, "
                            "json_extract(detail, '$.round') FROM expedition_evidence WHERE verb = 'unanswered') "
                            "GROUP BY 1"):
        db.setdefault(u, {})["unanswered"] = n
    missing = sum(max(0, n - db.get(u, {}).get(k, 0)) for u, d in expect.items() for k, n in d.items())
    return {"g08_answered_rows": q(f"SELECT COUNT(*) FROM expedition_evidence WHERE {ans}"),
            "g08_unanswered_rows": q("SELECT COUNT(*) FROM expedition_evidence WHERE verb = 'unanswered'"),
            "g08_duplicate_answered": q(f"SELECT COUNT(*) FROM (SELECT username, attempt_id FROM expedition_evidence "
                                        f"WHERE {ans} GROUP BY 1, 2 HAVING COUNT(*) > 1)"),
            "g08_duplicate_unanswered": q("SELECT COUNT(*) FROM (SELECT username, session_id, encounter_id, "
                                          "json_extract(detail, '$.round') FROM expedition_evidence "
                                          "WHERE verb = 'unanswered' GROUP BY 1, 2, 3, 4 HAVING COUNT(*) > 1)"),
            "g08_client_outcomes": {k: sum(d.get(k, 0) for d in expect.values()) for k in ("answered", "unanswered")},
            "g08_missing": missing}


def validate_args(args) -> None:
    """選項組合檢查。_check_g08 的 unanswered 以 (場次, 關主, 回合) 區分：同一場次反覆打同一位關主會誤判重複與遺漏，
    所以 --no-room-churn 不能和 --g08-traffic 一起用。"""
    if getattr(args, "rounds_per_island", 0) and not getattr(args, "no_room_churn", False):
        raise SystemExit("--rounds-per-island needs --no-room-churn")
    if getattr(args, "rounds_per_island", 0) < 0:
        raise SystemExit("--rounds-per-island must be >= 0")
    if getattr(args, "no_room_churn", False) and getattr(args, "g08_traffic", False):
        raise SystemExit("--no-room-churn cannot be combined with --g08-traffic "
                         "(the G08 DB check needs one battle per session)")


def kicks_enabled(args) -> bool:
    """全場踢除是 §11.2 的故障之一：--faults none 時不排。"""
    return args.faults == "all"


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def server_cmd(args) -> list[str]:
    """--launch-server：啟動壓測接縫 tools/loadserver.py（不是 backend.main），用產品映像同樣的 uvicorn 參數。"""
    u = urlparse(args.server)
    return [sys.executable, "-m", "uvicorn", "tools.loadserver:app", "--factory",
            "--host", u.hostname or "127.0.0.1", "--port", str(u.port or 8000),
            "--ws-max-size", "65536", "--ws-per-message-deflate", "false"]


def server_env(args, base: dict | None = None, db_path: str = "") -> dict:
    """--launch-server 的環境變數：接縫旗標與權杖、--fake-ai → FEYNRUTA_FAKE_AI（§11.4 第 2 點）、資料庫路徑。
    REST 登入／註冊頻率不限：200 個帳號從同一個 IP 登入，踢除故障又會重新登入（與正式壓測的設定相同）。"""
    env = dict(os.environ if base is None else base)
    env.update({"FEYNRUTA_LOADTEST_SEAM": "1", "FEYNRUTA_LOADTEST_TOKEN": args.seam_token,
                "FEYNRUTA_STATS_TOKEN": args.stats_token, "FEYNRUTA_FAKE_AI": args.fake_ai or "off",
                "FEYNRUTA_DB_PATH": db_path, "FEYNRUTA_LOGIN_PER_MIN": "0", "FEYNRUTA_REGISTER_PER_HOUR": "0",
                "FEYNRUTA_REGISTER_GLOBAL_HOUR": "0", "FEYNRUTA_LOGIN_FAIL_PER_USER": "0"})
    return env


def fake_ai_warning(args) -> str | None:
    """外部 Server：--fake-ai 只能在 Server 端以 FEYNRUTA_FAKE_AI 設定（§11.4 第 2 點），本工具套不上。"""
    if args.fake_ai is None or args.launch_server:
        return None
    return (f"WARNING: --fake-ai {args.fake_ai} cannot be applied to an external server ({args.server}); "
            f"start it with FEYNRUTA_FAKE_AI={args.fake_ai} (tools/loadserver.py), or use --launch-server. "
            "The run reports the server's actual ai_mode.")


def _wait_healthy(url: str, proc: subprocess.Popen, timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise SystemExit(f"launched server exited with code {proc.returncode}")
        try:
            if httpx.get(url.rstrip("/") + "/healthz", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise SystemExit("launched server did not become healthy")


async def main_lab(args) -> None:
    proc = None
    if args.launch_server:
        args.seam_token = args.seam_token or secrets.token_hex(16)
        args.stats_token = args.stats_token or secrets.token_hex(16)
        db = args.check_db or os.path.join(tempfile.mkdtemp(prefix="loadtest-"), "feynruta.db")
        args.check_db = db
        os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
        log_path = os.path.join(os.path.dirname(os.path.abspath(db)), "server.log")
        log = open(log_path, "ab")                       # Server 的輸出不混進本工具 stdout 的 JSON
        print(f"launched tools/loadserver.py (FEYNRUTA_FAKE_AI={args.fake_ai or 'off'}), log: {log_path}",
              file=sys.stderr, flush=True)
        proc = subprocess.Popen(server_cmd(args), cwd=ROOT, env=server_env(args, db_path=db),
                                stdout=log, stderr=subprocess.STDOUT)
        _wait_healthy(args.server, proc)
    try:
        await _main_lab(args)
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
            log.close()


async def _main_lab(args) -> None:
    warning = fake_ai_warning(args)
    if warning:
        print(warning, file=sys.stderr, flush=True)
    if not args.seam_token or not args.stats_token:
        raise SystemExit("--scenario lab needs --seam-token (FEYNRUTA_LOADTEST_TOKEN) and --stats-token "
                         "(FEYNRUTA_STATS_TOKEN); start the server with tools/loadserver.py or use --launch-server")
    out = await run_lab(args)
    out["faults"] = args.faults
    if args.fake_ai is not None and out.get("ai_mode") not in (None, args.fake_ai):
        print(f"WARNING: requested --fake-ai {args.fake_ai}, server runs ai_mode={out.get('ai_mode')}",
              file=sys.stderr, flush=True)
    summary = {k: v for k, v in out.items() if k != "server_samples"}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--stages", default="10,25,50", help="每個階段的同時在線人數，逗號分隔")
    ap.add_argument("--scenario", choices=["harbor", "expedition", "mixed", "lab"], default="harbor")
    ap.add_argument("--rooms", type=int, default=50, help="lab：擴充房數（每房 4 人；§11.1 是 50）")
    ap.add_argument("--warmup", type=float, default=60, help="lab：暖身秒數（不計入延遲）")
    ap.add_argument("--seam-token", default=os.environ.get("FEYNRUTA_LOADTEST_TOKEN", ""),
                    help="lab：tools/loadserver.py 的 FEYNRUTA_LOADTEST_TOKEN")
    ap.add_argument("--stats-token", default=os.environ.get("FEYNRUTA_STATS_TOKEN", ""),
                    help="lab：GET /debug/stats 的 FEYNRUTA_STATS_TOKEN")
    ap.add_argument("--disconnect-every", type=float, default=120, help="lab：每組每幾秒斷線重連一次（§11.2）")
    ap.add_argument("--kick-every", type=float, default=300, help="lab：全場每幾秒一次 REST 重新登入（§11.2）")
    ap.add_argument("--json", default="", help="lab：把指標（含每 10 秒的 Server 取樣）寫進這個 JSON 檔")
    ap.add_argument("--check-db", default="", help="lab：跑完後對這個 SQLite 檔查重複與遺漏結算（§11.3，只讀）")
    ap.add_argument("--duration", type=float, default=30, help="每個階段移動幾秒（lab：暖身之後量測幾秒，§11.1 是 600）")
    ap.add_argument("--rate", type=float, default=10, help="每人每秒送幾次移動（Client 是 10）")
    ap.add_argument("--prefix", default="loadtest")
    ap.add_argument("--password", default=os.environ.get("LOADTEST_PASSWORD", "loadtest-password"))
    ap.add_argument("--pack", default="jh-science-seasons")
    ap.add_argument("--login-concurrency", type=int, default=8)
    ap.add_argument("--faults", choices=["all", "none"], default="all",
                    help="lab：§11.2 的故障注入（none = 全部關閉；§11.4）")
    ap.add_argument("--fake-ai", choices=["off", "fast", "timeout", "saturate"], default=None,
                    help="lab：FakeAI 模式（AC-SYNC-41 用 saturate）。只對 --launch-server 啟動的 Server 生效"
                         "（FEYNRUTA_FAKE_AI）；對外部 Server 只會警告")
    ap.add_argument("--w4-traffic", action="store_true",
                    help="lab：加 W4 P1-A 動作：draft、draft_view、continue_solo、role_yield、EXP_GUIDE（模式與求助）、"
                         "實驗完成後的追問卡。Server 要開 lab_roles、lab_continue_solo、strategy_registry_enabled")
    ap.add_argument("--g08-traffic", action="store_true",
                    help="lab：每輪實驗後全房打第三區關主，講的回合各自選 compose／free／skip／不選（逾時）／選前重連，"
                         "並重送（應得 ALREADY_SUBMITTED）。Server 要開 boss_explain_modes（可再開 boss_phases）")
    ap.add_argument("--pos-batch", choices=["auto", "off"], default="auto",
                    help="lab：auto＝AUTH features 有 pos_batch_v1 時在 CREATE_ROOM／JOIN_ROOM 宣告（同 client/app.py）；"
                         "off＝照舊 Client，收逐則 EXP_PLAYERS")
    ap.add_argument("--no-room-churn", action="store_true",
                    help="lab：同一房、同一座島反覆做實驗（§11.2 的循環），不在輪與輪之間 LEAVE_ROOM／CREATE_ROOM／JOIN_ROOM；"
                         "預設照舊換島，結果才能和之前的跑次比")
    ap.add_argument("--rounds-per-island", type=int, default=0,
                    help="lab，配 --no-room-churn：同一座島做幾輪就收工換新島（0＝不換）。附加變體："
                         "實際一趟最多約 6–8 組輪（每人每活動首答＋2 變式），不是 §11.2 的正式條件")
    ap.add_argument("--sure-wrong-share", type=float, default=0.0,
                    help="lab：這個比例的玩家第一次預測送「有把握的錯」（錯的選項、信心 3），讓關主個人化選題（FR-EAI-07）會發生")
    ap.add_argument("--g08-blind", action="store_true",
                    help="lab：配合 --g08-traffic；回合狀態只從收到的 EXP_BATTLE／RESULT 推，不問 seam（量測工具本身的負擔）。"
                         "不知道正解，照題面形狀隨意作答；不重送作答")
    ap.add_argument("--launch-server", action="store_true",
                    help="lab：由本工具在另一個程序啟動 tools/loadserver.py（埠取自 --server；不限 CPU，"
                         "§11.1 的正式量測仍用 Docker --cpus 0.5 --memory 512m）")
    return ap


async def main() -> None:
    args = build_parser().parse_args()
    validate_args(args)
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
