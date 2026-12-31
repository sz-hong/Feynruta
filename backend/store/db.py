"""SQLite 存取（specs/interfaces.md §2.4、§5.5）。所有方法為 async：寫入在寫入鎖空著時直接在事件迴圈上執行（_write），
只讀的方法在執行緒用另一條連線（_read），清除與 checkpoint 在執行緒。

EAI 基礎（G01）：
- 交易 `Database.transaction()`（ADR-0001 §5.1）：語句先緩衝，離開區塊時一次 `BEGIN IMMEDIATE … COMMIT`。
- 遷移 `PRAGMA user_version` 與 `MIGRATIONS`（SPEC-EXP-SYNC §2.4）。
- 保留與清除 `purge()`、低水位 `storage_low()`（SPEC-EXP-SYNC §2.5）。
"""
from __future__ import annotations

import asyncio
import collections
import gc
import contextlib
import contextvars
import copy as _copy
import re as _re
import json
import zlib
import logging
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

log = logging.getLogger("feynruta.db")

CHECKPOINT_EVERY = 50        # 每這麼多筆寫入在背景執行緒做一次 PASSIVE checkpoint（小步：每次寫回的頁少，W5.10）
WAL_MAX_BYTES = 64 * 1024 * 1024    # WAL 上限（設定 db_wal_max_mb）；用到 WAL_RESTART_FRACTION 就讓 WAL 從頭重用
WAL_HARD_FACTOR = 4          # WAL 檔到上限的這麼多倍：checkpoint 還在跑時新的寫入先等它；並改做真正的 TRUNCATE
WAL_RESTART_FRACTION = 0.25  # WAL 裡的頁數到上限的這個比例：鎖外寫回到剩幾頁，再短暫停寫寫回最後幾頁，下一筆寫入從頭重用
WAL_PASSES = 6               # 鎖外最多連做幾次 PASSIVE，直到剩下的頁不超過 WAL_TAIL_FRAMES
WAL_TAIL_FRAMES = 32
WRITE_DRAIN_BUDGET_S = 0.02  # 排隊的寫入一次在事件迴圈上做多久，再讓出一次迴圈（W5.16）
WAL_FINISH_MAX_FRAMES = 4 * WAL_TAIL_FRAMES   # 鎖外追不到剩這麼多頁以內：這一輪不停寫，下一輪再追（鎖內最多寫回這麼多頁＋鎖等待期間的寫入）
WAL_FRAME_BYTES = 4096 + 24  # 一個 WAL 頁框（頁 4 KB＋頁框標頭）
PURGE_CHUNK = 2000           # 清除每筆交易最多刪幾列（W5.9）
WAL_PROBE_EVERY = 8          # 兩次 checkpoint 之間，每這麼多筆寫入看一次 WAL 有沒有超過上限
WAL_LOCK_WAIT_S = 1.0        # TRUNCATE 等寫入鎖最多幾秒；等不到這一輪就放棄
WAL_RETRY_S = 5.0            # 截斷放棄後（長的讀取），這麼多秒內不再嘗試（不讓寫入每幾筆就停一次）
WAL_READER_WAIT_MS = 200     # TRUNCATE 等正在讀 WAL 的讀取交易最多幾毫秒；等不到這一輪放棄（長的讀取不能讓寫入一直停）
EVENT_QUEUE_MAX = 10_000      # SYNC §11.5：非權威 events 佇列上限；滿了丟新的、計數、記 ERROR
EVENT_RETRY_S = 1.0           # 批次寫入失敗後多久再試
EVENT_CLOSE_FLUSH_S = 5.0     # 關閉時最多等多久寫完

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_code TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT
);
CREATE TABLE IF NOT EXISTS session_members (
    session_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    team TEXT NOT NULL,
    is_ai INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    ts REAL NOT NULL,
    username TEXT,
    type TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS xp_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    session_id INTEGER,
    amount INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS session_results (
    session_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    mode TEXT NOT NULL,
    report_json TEXT NOT NULL,
    stars INTEGER NOT NULL,
    xp INTEGER NOT NULL,
    ended_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_replays (
    session_id INTEGER PRIMARY KEY,
    replay_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_results (
    username TEXT NOT NULL,
    session_id INTEGER NOT NULL,
    pack_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    assigned INTEGER NOT NULL,
    first_ok INTEGER NOT NULL,
    played_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_mastery (
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    interval_level INTEGER NOT NULL,
    next_due TEXT NOT NULL,
    PRIMARY KEY (username, pack_id, concept_id)
);
CREATE TABLE IF NOT EXISTS chapter_stage (
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    probe_passed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (username, pack_id, chapter_id)
);
CREATE TABLE IF NOT EXISTS lesson_book (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    point_id TEXT NOT NULL,
    quote TEXT,
    correction TEXT,
    bet_level INTEGER,
    created_at TEXT NOT NULL,
    due_d1 TEXT NOT NULL,
    due_d7 TEXT NOT NULL,
    d1_done INTEGER NOT NULL DEFAULT 0,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS expedition_saves (
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    state TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (username, pack_id)
);

CREATE TABLE IF NOT EXISTS session_trial (
    session_id INTEGER PRIMARY KEY,
    team_key TEXT,
    dialogue_arm TEXT NOT NULL,
    registered INTEGER NOT NULL,
    mixed INTEGER NOT NULL,
    team_size INTEGER,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_badges (
    username TEXT NOT NULL,
    badge_code TEXT NOT NULL,
    tier TEXT NOT NULL,
    earned_at TEXT NOT NULL,
    PRIMARY KEY (username, badge_code)
);
-- QA W5 延遲漂移：每位玩家的報告彙總（learning.report_agg）。與 session_results 的插入同一筆交易更新；
-- n_reports／max_rowid 是對應的 session_results 指紋，不符或 version 不同就由 learning 重建。可隨時整列刪除。
CREATE TABLE IF NOT EXISTS user_report_agg (
    username TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    n_reports INTEGER NOT NULL,
    max_rowid INTEGER NOT NULL,
    agg_json TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS tr_session_results_agg_delete AFTER DELETE ON session_results
BEGIN DELETE FROM user_report_agg WHERE username = OLD.username; END;
CREATE TRIGGER IF NOT EXISTS tr_session_results_agg_update
AFTER UPDATE OF username, mode, report_json, stars, ended_at ON session_results
BEGIN DELETE FROM user_report_agg WHERE username IN (OLD.username, NEW.username); END;
-- SYNC §11.5「索引」：每筆動作與每份報告都查；只新增索引，舊資料庫在下次啟動時補上
CREATE INDEX IF NOT EXISTS ix_events_session_seq ON events (session_id, seq);
CREATE INDEX IF NOT EXISTS ix_session_members_session ON session_members (session_id);
CREATE INDEX IF NOT EXISTS ix_xp_ledger_user ON xp_ledger (username);
-- QA W5（同類路徑）：每次場次結束都依使用者查錯題本與章節最近結果；沒有索引時是全表掃描（隨所有人的資料成長）
CREATE INDEX IF NOT EXISTS ix_lesson_book_user ON lesson_book (username, resolved_at);
CREATE INDEX IF NOT EXISTS ix_concept_results_recent ON concept_results (username, pack_id, chapter_id, played_at);
CREATE INDEX IF NOT EXISTS ix_session_results_user_session ON session_results (username, session_id);
-- SPEC-EXP-SYNC §9.6（W6-1、W6-P1）：跨重啟的關主戰，兩段。只新增表，不改版本；內容不透明，不得進日誌或廣播。
-- boss_battles：每次轉移寫的小列（標頭＋state）；boss_battle_static：static_rev 變了才寫的大段（約一回合一次）
CREATE TABLE IF NOT EXISTS boss_battles (
    battle_id     TEXT PRIMARY KEY,
    pack_id       TEXT NOT NULL,
    pack_revision TEXT NOT NULL,
    members_json  TEXT NOT NULL,
    rev           INTEGER NOT NULL,
    static_rev    INTEGER NOT NULL DEFAULT 0,
    state         TEXT NOT NULL,
    owner_session INTEGER,
    started_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS boss_battle_static (
    battle_id  TEXT PRIMARY KEY,
    static_rev INTEGER NOT NULL,
    static     TEXT NOT NULL
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS tr_boss_battles_delete AFTER DELETE ON boss_battles
BEGIN DELETE FROM boss_battle_static WHERE battle_id = OLD.battle_id; END;
"""

# ---------------------------------------------------------------------- 遷移（SPEC-EXP-SYNC §2.4）

SCHEMA_VERSION = 1
BOSS_KEEP_S = 24 * 3600          # §9.6、W6-R3：等待認領的關主戰保留 24 h
_DROP_ENDED_BOSS = ("DELETE FROM boss_battles WHERE owner_session IN "    # 安全網：擁有的場次已結束
                    "(SELECT id FROM sessions WHERE ended_at IS NOT NULL)")
BACKUP_KEEP_S = 7 * 86400        # 備份檔在下一次成功啟動且已過 7 天時刪除（§2.4 第 7 點）
D1_SPAN = timedelta(days=7)      # d1_end = created_at + 7 天（data-model §2.1）

# 遷移 1 的語句，依序在同一連線、同一交易內執行（§2.4 第 5 點）。字串是 SQL；callable 收到連線。
M1_STEPS: list = [
    # 1. §2.1 已處理動作表
    """CREATE TABLE IF NOT EXISTS exp_lab_actions (
        session_id   INTEGER NOT NULL,
        username     TEXT    NOT NULL,
        action_id    TEXT    NOT NULL,
        lab_id       TEXT    NOT NULL,
        action       TEXT    NOT NULL,
        payload_hash TEXT    NOT NULL,
        result_json  TEXT    NOT NULL,
        created_at   REAL    NOT NULL,
        PRIMARY KEY (session_id, username, action_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS ix_exp_lab_actions_session ON exp_lab_actions (session_id)",
    # 1. §2.2 證據表
    """CREATE TABLE IF NOT EXISTS expedition_evidence (
        username        TEXT    NOT NULL,
        event_id        TEXT    NOT NULL,
        schema_version  INTEGER NOT NULL DEFAULT 1,
        session_id      INTEGER NOT NULL,
        visit_id        TEXT    NOT NULL,
        verb            TEXT    NOT NULL,
        occurred_at     TEXT    NOT NULL,
        t_ms            INTEGER NOT NULL,
        settled_at      TEXT,
        pack_id         TEXT    NOT NULL,
        pack_revision   TEXT    NOT NULL,
        encounter_id    TEXT,
        lab_id          TEXT,
        group_size      INTEGER,
        path            TEXT,
        concept_id      TEXT,
        point_id        TEXT,
        item_id         TEXT,
        context_id      TEXT,
        origin          TEXT,
        attempt_id      TEXT,
        root_id         TEXT,
        qtype           TEXT,
        modality        TEXT,
        stage           TEXT,
        stage_after     TEXT,
        choice_ids      TEXT,
        confidence      INTEGER,
        assistance      TEXT,
        verdict         TEXT,
        judge           TEXT,
        repair_offered  INTEGER,
        covers_item_ids TEXT,
        model           TEXT,
        model_version   INTEGER,
        rubric_id       TEXT,
        strategy_id     TEXT,
        effect_id       TEXT,
        detail          TEXT,
        PRIMARY KEY (username, event_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS ix_evidence_visit ON expedition_evidence (username, session_id, visit_id)",
    "CREATE INDEX IF NOT EXISTS ix_evidence_point ON expedition_evidence (username, pack_id, concept_id, point_id, occurred_at)",
    "CREATE INDEX IF NOT EXISTS ix_evidence_item ON expedition_evidence (username, item_id, occurred_at) WHERE item_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_evidence_time ON expedition_evidence (occurred_at)",
    # 2. §2.3 session_results 去重
    "ALTER TABLE session_results ADD COLUMN visit_id TEXT NOT NULL DEFAULT ''",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_session_results_visit ON session_results (session_id, username, visit_id) "
    "WHERE visit_id <> ''",
    "CREATE INDEX IF NOT EXISTS ix_session_results_user ON session_results (username, ended_at)",
    # 3. data-model §2.1 複習輪次
    """CREATE TABLE IF NOT EXISTS lesson_attempts (
        lesson_id   INTEGER NOT NULL REFERENCES lesson_book(id),
        round_no    INTEGER NOT NULL,
        window      TEXT    NOT NULL CHECK (window IN ('d1', 'd7')),
        success     INTEGER NOT NULL,
        occurred_at TEXT    NOT NULL,
        source      TEXT    NOT NULL CHECK (source IN ('daily', 'expedition', 'naval', 'bluff')),
        source_key  TEXT    NOT NULL,
        xp          INTEGER NOT NULL,
        recorded_at TEXT    NOT NULL,
        PRIMARY KEY (lesson_id, round_no, window),
        UNIQUE (source, source_key)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_lesson_attempts_lesson ON lesson_attempts (lesson_id, window, success)",
    # 4–5. lesson_book.d1_end 與回填（不改寫 due_d7 或其他欄位）
    "ALTER TABLE lesson_book ADD COLUMN d1_end TEXT",
    lambda c: _backfill_d1_end(c),
]


def _backfill_d1_end(c: sqlite3.Connection) -> None:
    """逐列回填 d1_end = created_at + 7 天；用 Python 的 _dt／_iso 換算以保持 isoformat() 格式。只處理 NULL，重跑無害。"""
    rows = c.execute("SELECT id, created_at FROM lesson_book WHERE d1_end IS NULL").fetchall()
    c.executemany("UPDATE lesson_book SET d1_end = ? WHERE id = ? AND d1_end IS NULL",
                  [(_iso(_dt(r[1]) + D1_SPAN), r[0]) for r in rows])


def _migrate_1(c: sqlite3.Connection) -> None:
    for step in M1_STEPS:
        if callable(step):
            step(c)
        else:
            c.execute(step)


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {1: lambda c: _migrate_1(c)}


def _free_bytes(path: str) -> int:
    return shutil.disk_usage(os.path.dirname(os.path.abspath(path)) or ".").free


# ---------------------------------------------------------------------- 交易（ADR-0001 §5.1）

class StorageError(Exception):
    """交易沒有寫入（含磁碟滿、I/O 錯誤、注入的失敗）。呼叫端回 STORAGE_RETRY，記憶體不變。"""


class Duplicate(Exception):
    """guard 命中（影響 0 列）：這筆工作已經寫過；整筆交易沒有寫入。"""


class Conflict(Exception):
    """require 命中（影響 0 列）：別的交易先寫了同一列；整筆沒有寫入，呼叫端重讀後重做一次。"""


_in_tx: contextvars.ContextVar[bool] = contextvars.ContextVar("feynruta_in_tx", default=False)

# 證據表可寫的欄位（§2.2）；陣列與物件欄位存 JSON 文字
EVIDENCE_COLUMNS = (
    "username", "event_id", "schema_version", "session_id", "visit_id", "verb", "occurred_at", "t_ms", "settled_at",
    "pack_id", "pack_revision", "encounter_id", "lab_id", "group_size", "path", "concept_id", "point_id", "item_id",
    "context_id", "origin", "attempt_id", "root_id", "qtype", "modality", "stage", "stage_after", "choice_ids",
    "confidence", "assistance", "verdict", "judge", "repair_offered", "covers_item_ids", "model", "model_version",
    "rubric_id", "strategy_id", "effect_id", "detail")
EVIDENCE_REQUIRED = ("username", "event_id", "session_id", "visit_id", "verb", "occurred_at", "t_ms",
                     "pack_id", "pack_revision")
_EVIDENCE_JSON = ("choice_ids", "assistance", "covers_item_ids", "detail")
SETTLED_VERBS = frozenset({"predicted", "answered", "revised", "provided_evidence"})   # §1「結算」事件
PARTICIPATION_VERBS = frozenset({"manipulated", "observed"})   # 列數超限時停止寫入的動詞（§2.5）
RESULT_MAX_BYTES = 8 * 1024                                    # exp_lab_actions.result_json ≤ 8 KB（§2.1）


def _evidence_rows(c: sqlite3.Connection, username: str) -> list[dict]:
    rows = c.execute("SELECT * FROM expedition_evidence WHERE username=? ORDER BY occurred_at, event_id",
                     (username,)).fetchall()
    return [dict(r) for r in rows]


def _pack_json(obj, **kw) -> tuple[bytes, int]:
    """R-2（SYNC §2.1、§2.3）：大的 JSON 欄位存 zlib 壓縮的位元組（SQLite BLOB）。回傳 (位元組, 壓縮前 UTF-8 長度)。"""
    text = json.dumps(obj, ensure_ascii=False, **kw).encode("utf-8")
    return zlib.compress(text, 6), len(text)


def _unpack_json(value):
    """BLOB → 解壓再解析；TEXT（R-2 之前寫入的舊列）→ 直接解析。"""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return json.loads(zlib.decompress(bytes(value)).decode("utf-8"))
    return json.loads(value)


_PACKED_COLUMNS = (("exp_lab_actions", "result_json"), ("session_results", "report_json"))


def decompress_rows(path: str) -> dict[str, int]:
    """退版用（SYNC §2.3「退版（R-2）」）：停機時把兩表的 BLOB 列改寫成同內容的 JSON 文字。可重跑；回傳每表改寫的列數。"""
    c = sqlite3.connect(path, isolation_level=None)
    try:
        c.execute("BEGIN IMMEDIATE")
        out = {}
        for table, col in _PACKED_COLUMNS:
            rows = c.execute(f"SELECT rowid, {col} FROM {table} WHERE typeof({col}) = 'blob'").fetchall() \
                if table != "exp_lab_actions" else \
                c.execute(f"SELECT session_id, username, action_id, {col} FROM {table} "
                          f"WHERE typeof({col}) = 'blob'").fetchall()
            for *key, blob in rows:
                text = zlib.decompress(blob).decode("utf-8")
                if table == "exp_lab_actions":
                    c.execute(f"UPDATE {table} SET {col}=? WHERE session_id=? AND username=? AND action_id=?",
                              (text, *key))
                else:
                    c.execute(f"UPDATE {table} SET {col}=? WHERE rowid=?", (text, *key))
            out[table] = len(rows)
        c.execute("COMMIT")
        return out
    finally:
        c.close()


_ADD_LESSON = ("INSERT INTO lesson_book (username, pack_id, concept_id, point_id, quote, correction, bet_level, "
               "created_at, due_d1, due_d7, d1_end) VALUES (?,?,?,?,?,?,?,?,?,?,?)")
_LESSON_UPDATABLE = ("d1_done", "due_d7", "resolved_at", "due_d1")


def _update_lesson_sql(lesson_id: int, fields: dict) -> tuple[str, tuple]:
    items = [(k, v) for k, v in fields.items() if k in _LESSON_UPDATABLE]
    if not items:
        return "", ()
    values = [(_iso(v) if isinstance(v, datetime) else int(v) if isinstance(v, bool) else v) for _, v in items]
    return "UPDATE lesson_book SET " + ", ".join(f"{k}=?" for k, _ in items) + " WHERE id=?", (*values, lesson_id)


def npc_partition(state: dict | None, pack_id: str) -> dict | None:
    """從一份存檔取出 eai_v1.npc[pack_id]（跨包回想只讀這一塊）；state 為 None → None。"""
    if state is None:
        return None
    eai = state.get("eai_v1") if isinstance(state, dict) else None
    npc = eai.get("npc") if isinstance(eai, dict) else None
    part = npc.get(pack_id) if isinstance(npc, dict) else None
    return part if isinstance(part, dict) else {}


# ---------------------------------------------------------------- W5（G10）：eai_v1.port（SYNC §3.1「port」列）

_PORT_ID = _re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
PORT_DEFAULT: dict = {"card": None, "declined": [], "last_context": {}, "recap_used": [], "seen_variants": []}
PORT_DECLINED_MAX = 16
PORT_RECAP_MAX = 64
PORT_SEEN_MAX = 64
# offered → chosen／declined（港口，lab-engine 的 port.apply_choice）；chosen → landed／swapped／free（再登島，W5-3）
PORT_CARD_STATES = ("offered", "chosen", "declined", "landed", "swapped", "free")


def port_state(save: dict | None) -> dict:
    """讀 eai_v1.port：缺欄位或壞資料一律當預設值（舊存檔照常載入，save_version 不升）。回傳新的副本。"""
    eai = save.get("eai_v1") if isinstance(save, dict) else None
    raw = eai.get("port") if isinstance(eai, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    card = raw.get("card")
    if not (isinstance(card, dict) and isinstance(card.get("card_id"), str) and _PORT_ID.match(card["card_id"])
            and card.get("state") in PORT_CARD_STATES):
        card = None
    declined = [list(d) for d in raw.get("declined") or [] if isinstance(raw.get("declined"), list)
                and isinstance(d, (list, tuple)) and len(d) == 3 and all(isinstance(x, str) for x in d)]
    ctx = raw.get("last_context")
    ctx = {k: v for k, v in ctx.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(ctx, dict) else {}
    used = raw.get("recap_used")
    used = [u for u in used if isinstance(u, str)] if isinstance(used, list) else []
    seen = raw.get("seen_variants")
    seen = [v for v in seen if isinstance(v, str)] if isinstance(seen, list) else []
    return {"card": _copy.deepcopy(card), "declined": declined[-PORT_DECLINED_MAX:], "last_context": ctx,
            "recap_used": used[-PORT_RECAP_MAX:], "seen_variants": seen[-PORT_SEEN_MAX:]}


def with_port(save: dict | None, port: dict) -> dict:
    """寫回 eai_v1.port（不改傳入的存檔）；預設值就不留 port 鍵，沒用過的存檔與舊版相同。"""
    out = _copy.deepcopy(save) if isinstance(save, dict) else {}
    eai = out.get("eai_v1") if isinstance(out.get("eai_v1"), dict) else None
    norm = port_state({"eai_v1": {"port": port}})
    if norm == PORT_DEFAULT:
        if eai is not None:
            eai.pop("port", None)
        return out
    if eai is None:
        eai = out["eai_v1"] = {"v": 1}
    eai["port"] = norm
    return out


class UnitOfWork:
    """一筆交易的語句清單（ADR-0001 §5.1）。tx.* 只把語句記下來，不碰資料庫；區塊內不能讀。

    guard：影響 0 列 → 整筆放棄並拋 Duplicate。require：影響 0 列 → 整筆放棄並拋 Conflict。
    與公開方法同名的語句建構器簽名相同（save_expedition、add_xp、log_event…）。"""

    def __init__(self, db: "Database") -> None:
        self._db = db
        self.ops: list[tuple[str, str, tuple]] = []

    # ---- 基本語句
    def execute(self, sql: str, params: tuple | list = ()) -> None:
        self.ops.append(("execute", sql, tuple(params)))

    def guard(self, sql: str, params: tuple | list = ()) -> None:
        self.ops.append(("guard", sql, tuple(params)))

    def require(self, sql: str, params: tuple | list = ()) -> None:
        self.ops.append(("require", sql, tuple(params)))

    # ---- 與公開方法同名的建構器
    def save_expedition(self, username: str, pack_id: str, state: dict) -> None:
        self.execute(_SAVE_EXPEDITION, (username, pack_id, json.dumps(state, ensure_ascii=False),
                                        datetime.now(timezone.utc).isoformat()))

    def delete_expedition_save(self, username: str, pack_id: str) -> None:
        self.execute("DELETE FROM expedition_saves WHERE username=? AND pack_id=?", (username, pack_id))

    def put_boss_battle(self, snapshot: dict, session_id: int, write_static: bool = False) -> None:
        """§9.6：關主戰快照（不透明）。over → 刪除本場次擁有的列（觸發器一併刪 static）；否則 upsert 小列
        （快照去掉 static），只蓋本場次擁有的列；write_static 時另寫 static（同樣只在本場次擁有時）。"""
        bid = str(snapshot["battle_id"])
        if snapshot.get("over"):
            self.execute("DELETE FROM boss_battles WHERE battle_id = ? AND owner_session = ?", (bid, session_id))
            return
        now = self._db.clock()
        static = snapshot.get("static")
        head = {k: v for k, v in snapshot.items() if k != "static"}
        srev = int(snapshot.get("static_rev") or 0)
        self.execute(
            "INSERT INTO boss_battles (battle_id, pack_id, pack_revision, members_json, rev, static_rev, state, "
            "owner_session, started_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (battle_id) DO UPDATE SET "
            "pack_id = excluded.pack_id, pack_revision = excluded.pack_revision, members_json = excluded.members_json, "
            "rev = excluded.rev, static_rev = excluded.static_rev, state = excluded.state, "
            "updated_at = excluded.updated_at WHERE boss_battles.owner_session = excluded.owner_session",
            (bid, str(snapshot.get("pack_id") or ""), str(snapshot.get("pack_revision") or ""),
             json.dumps(list(snapshot.get("members") or []), ensure_ascii=False), int(snapshot.get("rev") or 0),
             srev, json.dumps(head, ensure_ascii=False, separators=(",", ":")), session_id, now, now))
        if write_static and static is not None:
            text = static if isinstance(static, str) else json.dumps(static, ensure_ascii=False, separators=(",", ":"))
            self.execute(
                "INSERT INTO boss_battle_static (battle_id, static_rev, static) SELECT ?, ?, ? "
                "WHERE EXISTS (SELECT 1 FROM boss_battles WHERE battle_id = ? AND owner_session = ?) "
                "ON CONFLICT (battle_id) DO UPDATE SET static_rev = excluded.static_rev, static = excluded.static",
                (bid, srev, text, bid, session_id))

    def add_xp(self, username: str, session_id: int | None, amount: int, reason_code: str) -> None:
        self.execute("INSERT INTO xp_ledger (username, session_id, amount, reason_code, ts) VALUES (?, ?, ?, ?, ?)",
                     (username, session_id, amount, reason_code, self._db.clock()))

    def log_event(self, session_id: int, username: str | None, type: str, payload: dict) -> None:
        self.execute(
            "INSERT INTO events (session_id, seq, ts, username, type, payload_json) "
            "SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ?, ?, ? FROM events WHERE session_id = ?",
            (session_id, self._db.clock(), username, type,
             json.dumps(payload, ensure_ascii=False, default=str), session_id))

    def save_session_result(self, session_id: int, username: str, mode: str, report: dict, stars: int, xp: int,
                            ended_at: datetime, visit_id: str = "") -> None:
        """§2.3：visit_id 非空時是 guard（同一趟第二次 → Duplicate，整筆不寫）；空字串時照舊直接寫。"""
        sql = ("INSERT INTO session_results (session_id, username, mode, report_json, stars, xp, ended_at, visit_id) "
               "VALUES (?,?,?,?,?,?,?,?)")
        params = (session_id, username, mode, _pack_json(report)[0], stars, xp, _iso(ended_at), visit_id)
        if visit_id:
            self.guard(sql + " ON CONFLICT (session_id, username, visit_id) WHERE visit_id <> '' DO NOTHING", params)
        else:
            self.execute(sql, params)

    def put_report_agg(self, username: str, version: str, n_reports: int, agg_json: str) -> None:
        """require（QA W5）：緊接在本人 session_results 的插入之後。寫入條件：插入後本人共有 n_reports 份，
        且剛插入的那一列是本人 rowid 最大的一列；不成立（並行寫入、彙總過期）→ Conflict，呼叫端重讀重做。"""
        self.require(
            "INSERT INTO user_report_agg (username, version, n_reports, max_rowid, agg_json) "
            "SELECT ?, ?, ?, last_insert_rowid(), ? "
            "WHERE (SELECT COUNT(*) FROM session_results WHERE username = ?) = ? "
            "AND (SELECT MAX(rowid) FROM session_results WHERE username = ?) = last_insert_rowid() "
            "ON CONFLICT (username) DO UPDATE SET version = excluded.version, n_reports = excluded.n_reports, "
            "max_rowid = excluded.max_rowid, agg_json = excluded.agg_json",
            (username, version, n_reports, agg_json, username, n_reports, username))

    def store_report_agg(self, username: str, version: str, n_reports: int, max_rowid: int, agg_json: str) -> None:
        """寫回重建好的報告彙總（QA W5，GET /me/profile）：只有本人 session_results 此刻仍是 (n_reports,
        max_rowid) 時才寫；否則（重建期間又有報告寫入或刪除）什麼都不做，下次需要時再重建。"""
        self.execute(
            "INSERT INTO user_report_agg (username, version, n_reports, max_rowid, agg_json) "
            "SELECT ?, ?, ?, ?, ? "
            "WHERE (SELECT COUNT(*) FROM session_results WHERE username = ?) = ? "
            "AND (SELECT COALESCE(MAX(rowid), 0) FROM session_results WHERE username = ?) = ? "
            "ON CONFLICT (username) DO UPDATE SET version = excluded.version, n_reports = excluded.n_reports, "
            "max_rowid = excluded.max_rowid, agg_json = excluded.agg_json",
            (username, version, n_reports, max_rowid, agg_json, username, n_reports, username, max_rowid))

    def record_lab_action(self, session_id: int, username: str, action_id: str, lab_id: str, action: str,
                          payload_hash: str, result: dict) -> None:
        """§2.1 已處理動作：guard（同鍵第二次 → Duplicate）。只記成功的動作；result 是原 RESULT payload，≤ 8 KB。"""
        blob, size = _pack_json(result, separators=(",", ":"), default=str)
        if size > RESULT_MAX_BYTES:                              # 上限量壓縮前的長度（§2.1）
            raise ValueError("result_json exceeds 8 KB")
        self.guard("INSERT INTO exp_lab_actions (session_id, username, action_id, lab_id, action, payload_hash, "
                   "result_json, created_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                   (session_id, username, action_id, lab_id, action, payload_hash, blob, self._db.clock()))

    def add_evidence(self, row: dict) -> None:
        """§2.2 一列證據（不可更新：同 (username, event_id) 第二次 → Duplicate）。

        只接受表上的欄位；必填欄位缺漏、group_size 不在 1–4 時拋 ValueError（列舉值由寫入端驗證，表上不加 CHECK）。
        陣列、物件欄位自動轉成 JSON 文字。列數超過上限時（purge 設 evidence_capped）參與類動詞略過不寫。"""
        unknown = set(row) - set(EVIDENCE_COLUMNS)
        if unknown:
            raise ValueError(f"unknown evidence columns: {sorted(unknown)}")
        missing = [k for k in EVIDENCE_REQUIRED if row.get(k) is None]
        if missing:
            raise ValueError(f"missing evidence columns: {missing}")
        gs = row.get("group_size")
        if gs is not None and not (isinstance(gs, int) and 1 <= gs <= 4):
            raise ValueError("group_size must be 1-4")
        if self._db.evidence_capped and row["verb"] in PARTICIPATION_VERBS:
            return
        values = dict(row)
        for k in _EVIDENCE_JSON:
            if values.get(k) is not None and not isinstance(values[k], str):
                values[k] = json.dumps(values[k], ensure_ascii=False, separators=(",", ":"))
        cols = list(values)
        self.guard(f"INSERT INTO expedition_evidence ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                   "ON CONFLICT DO NOTHING", tuple(values[k] for k in cols))

    def add_lesson_attempt(self, lesson_id: int, round_no: int, window: str, success: bool, occurred_at: datetime,
                           source: str, source_key: str, xp: int, recorded_at: datetime) -> None:
        """data-model §2.1、SPEC-EXP-SYNC §2.6：同 (source, source_key) 已存在 → Duplicate（同一事件重送）；
        同 (lesson_id, round_no, window) 已存在 → Conflict（別的來源先寫了這一輪）。"""
        params = (lesson_id, round_no, window, int(success), _iso(occurred_at), source, source_key, xp, _iso(recorded_at))
        self.guard("SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM lesson_attempts WHERE source = ? AND source_key = ?)",
                   (source, source_key))
        self.require("INSERT INTO lesson_attempts (lesson_id, round_no, window, success, occurred_at, source, "
                     "source_key, xp, recorded_at) VALUES (?,?,?,?,?,?,?,?,?) "
                     "ON CONFLICT (lesson_id, round_no, window) DO NOTHING", params)

    # ---- learning（record_report）用：與 Database 的同名公開方法同簽名、寫出同樣的列
    def add_concept_result(self, username: str, session_id: int, pack_id: str, chapter_id: str,
                           concept_id: str, assigned: int, first_ok: int, played_at: datetime) -> None:
        self.execute("INSERT INTO concept_results VALUES (?,?,?,?,?,?,?,?)",
                     (username, session_id, pack_id, chapter_id, concept_id, assigned, first_ok, _iso(played_at)))

    def set_mastery(self, username: str, pack_id: str, concept_id: str, level: int, next_due: datetime) -> None:
        self.execute("INSERT OR REPLACE INTO concept_mastery VALUES (?,?,?,?,?)",
                     (username, pack_id, concept_id, level, _iso(next_due)))

    def set_stage(self, username: str, pack_id: str, chapter_id: str, stage: str, probe_passed: bool) -> None:
        self.execute("INSERT OR REPLACE INTO chapter_stage VALUES (?,?,?,?,?)",
                     (username, pack_id, chapter_id, stage, int(probe_passed)))

    def set_badge(self, username: str, code: str, tier: str, earned_at: datetime) -> None:
        self.execute("INSERT OR REPLACE INTO user_badges VALUES (?,?,?,?)", (username, code, tier, _iso(earned_at)))

    def add_lesson(self, username: str, pack_id: str, concept_id: str, point_id: str, quote: str | None,
                   correction: str | None, bet_level: int | None, created_at: datetime,
                   due_d1: datetime, due_d7: datetime) -> None:
        """同 Database.add_lesson（d1_end = created_at + D1_SPAN），但交易內拿不到新列的 id。"""
        self.execute(_ADD_LESSON, (username, pack_id, concept_id, point_id, quote, correction, bet_level,
                                   _iso(created_at), _iso(due_d1), _iso(due_d7), _iso(created_at + D1_SPAN)))

    def update_lesson(self, lesson_id: int, fields: dict) -> None:
        sql, values = _update_lesson_sql(lesson_id, fields)
        if sql:
            self.execute(sql, values)


class _Transaction:
    def __init__(self, db: "Database") -> None:
        self._db = db
        self._token = None

    async def __aenter__(self) -> UnitOfWork:
        if _in_tx.get():
            raise RuntimeError("nested transaction")
        self._token = _in_tx.set(True)
        self._tx = UnitOfWork(self._db)
        return self._tx

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        _in_tx.reset(self._token)
        if exc_type is None:
            await self._db._commit_async(self._tx.ops)
        return False


_SAVE_EXPEDITION = ("INSERT INTO expedition_saves (username, pack_id, state, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(username, pack_id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at")


_LESSON_TIMES = ("created_at", "due_d1", "due_d7", "resolved_at", "d1_end")


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _lesson(row) -> dict:
    d = dict(row)
    for k in _LESSON_TIMES:
        if k in d:
            d[k] = _dt(d[k])
    d["d1_done"] = bool(d["d1_done"])
    return d


def lesson_d1_end(lesson: dict) -> datetime:
    """D1 窗口上界；d1_end 為 NULL（退版期間舊版新增的列）時讀作 created_at + 7 天（SPEC-EXP-SYNC §2.4 第 5.6 點）。"""
    return lesson.get("d1_end") or lesson["created_at"] + D1_SPAN


class Database:
    """clock：Unix 秒（測試注入），用於新表的時間欄位、清除期限與備份到期。
    fault：接下來幾筆 transaction() 在 COMMIT 前失敗（ADR-0001 §5.1「測試注入」）；也可呼叫 inject_fault()。
    inject_lost_notice()：接下來幾筆 COMMIT 成功，但呼叫端收到 StorageError（提交後通知遺失，AC-EXT-07b）。"""

    def __init__(self, path: str, clock: Optional[Callable[[], float]] = None, fault: int = 0) -> None:
        self.path = path
        self.clock = clock or time.time
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._rconn: sqlite3.Connection | None = None      # 只讀的第二條連線（WAL），見 _read
        self._cconn: sqlite3.Connection | None = None      # 背景 checkpoint 用的連線
        self._ckpt_lock = threading.Lock()
        self._ckpt_task: Optional[asyncio.Future] = None
        self._writes_since_ckpt = 0
        self.wal_max_bytes = WAL_MAX_BYTES
        self.wal_lock_wait_s = WAL_LOCK_WAIT_S
        self.wal_truncations = 0          # 真正截斷（TRUNCATE）的次數：啟動、關閉、超過硬上限（GET /debug/stats）
        self.wal_restarts = 0             # 全部寫回、讓下一筆寫入從頭重用 WAL 的次數（W5.10）
        self.wal_log_bytes = 0            # 上一次 checkpoint 看到的 WAL 使用量（頁數 × 頁框大小）
        self.wal_truncate_skips = 0       # 等不到鎖而放棄的次數
        self.wal_write_waits = 0          # 因 WAL 到硬上限而先等 checkpoint 的寫入筆數
        self._wal_retry_at = 0.0
        self.wal_over_hard = 0            # 截斷失敗後 WAL 仍超過硬上限的次數（此時硬上限不成立，見 deployment.md）
        self._wal_over_logged_at = -1e18
        self._closing = False
        self.wal_pause_ms: collections.deque = collections.deque(maxlen=1000)  # 每次停寫（拿著寫入鎖）的毫秒數
        self.wal_pause_at: collections.deque = collections.deque(maxlen=1000)  # 對應的時刻（self.clock()）
        self._rlock = threading.Lock()
        self._fault = fault
        self._lost = 0
        self.tx_ms: collections.deque = collections.deque(maxlen=1000)   # 最近的交易耗時（毫秒）
        self._wq: collections.deque = collections.deque()      # W5.16：等寫入鎖的寫入（_queued、_drain）
        self._drainer: Optional[asyncio.Task] = None
        # 非權威的 events 紀錄（聊天、一般房訊息、AI_RESULT…）：排進佇列，由一個背景 task 成批寫入（SYNC §11.5）
        self.event_queue_max = EVENT_QUEUE_MAX
        self.events_dropped = 0
        self.event_batches = 0
        self._ev_queue: collections.deque = collections.deque()
        self._ev_task: Optional[asyncio.Task] = None
        self._ev_idle = asyncio.Event()
        self._ev_idle.set()
        self.evidence_capped = False      # §2.5：列數超限，停止寫入參與類動詞

    def inject_fault(self, count: int = 1) -> None:
        self._fault += count

    def inject_lost_notice(self, count: int = 1) -> None:
        self._lost += count

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            fresh = self.path != ":memory:" and (not os.path.exists(self.path) or os.path.getsize(self.path) == 0)
            # isolation_level=None：由我們明確下 BEGIN／COMMIT（ADR-0001 §5.1「連線模式」）
            self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            self._conn.row_factory = sqlite3.Row
            if fresh:
                self._conn.execute("PRAGMA auto_vacuum = INCREMENTAL")      # 要在切換 WAL（寫入檔頭）之前（§2.5）
            if self.path != ":memory:":
                # deployment.md「資料庫」、ADR-0001 §10：WAL＋synchronous=NORMAL。程序當掉、重啟不丟已 COMMIT 的交易；
                # 整台機器斷電可能丟最後幾筆 COMMIT，但不會損毀資料庫
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
                self._conn.execute("PRAGMA wal_autocheckpoint=0")          # checkpoint 由 _after_write 在背景做
                # WAL 從頭重用時，檔案超過上限的部分截掉（W5.10：平時不 TRUNCATE，檔案停在用過的最高點）
                self._conn.execute(f"PRAGMA journal_size_limit={int(self.wal_max_bytes)}")
        return self._conn

    async def _run(self, fn, *args, threaded: bool = False):
        """既有公開方法的寫入：每次呼叫是一筆只含這些語句的交易（見 _write：通常直接在事件迴圈上執行）。
        threaded=True：一定在背景執行緒（清除這類可能很久的工作）。"""
        def task():
            conn = self._connect()
            conn.execute("BEGIN")
            try:
                out = fn(conn, *args)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            return out

        return await self._write(task, threaded=threaded)

    async def _write(self, task, threaded: bool = False):
        """寫入（SYNC §11.5）：寫入鎖空著就直接在事件迴圈的執行緒上做，不換執行緒。WAL＋NORMAL 的 COMMIT 不 fsync，
        小交易只要約 1 ms；丟到執行緒反而要在 0.5 CPU 下和事件迴圈搶 GIL，每條語句都可能多等一個切換間隔。
        鎖被別人拿著（例如背景的清除）才改到執行緒等，事件迴圈不會卡在鎖上。WAL 的 checkpoint 另在背景執行緒做。
        W5.9：checkpoint 進行中而 WAL 已超過上限的 WAL_HARD_FACTOR 倍（寫得比 checkpoint 快）→ 這筆先非同步等它做完
        （不卡事件迴圈），WAL 因此有硬上限。"""
        ck = self._ckpt_task
        if ck is not None and not ck.done() and self._wal_size() > WAL_HARD_FACTOR * self.wal_max_bytes:
            self.wal_write_waits += 1
            await self._await_checkpoint(ck)
        if threaded:
            def locked():
                with self._lock:
                    return task()
            out = await asyncio.to_thread(locked)
        elif not self._wq and self._lock.acquire(blocking=False):
            try:
                out = task()
            finally:
                self._lock.release()
        else:
            out = await self._queued(task)
        self._after_write()
        return out

    async def _queued(self, task):
        """W5.16：寫入鎖被拿著（checkpoint 停寫、執行緒裡的清除）或前面已有人排隊：排進 FIFO，由 _drain 在事件迴圈上做。
        以前改到執行緒等：之後每筆新寫入都看到鎖被執行緒裡的寫入拿著，也改走執行緒，0.5 CPU 下每筆都付 GIL 交接、
        執行緒池等待與回到迴圈的代價，直到寫入暫停為止（QA DG5：最長 235 筆、2.0 s）。
        取消：和以前（to_thread 裡的寫入照樣做完）一樣，排進去的寫入照樣做，呼叫端拿到 CancelledError。"""
        fut = asyncio.get_running_loop().create_future()
        self._wq.append((task, fut))
        if self._drainer is None or self._drainer.done():
            self._drainer = asyncio.get_running_loop().create_task(self._drain())
        return await fut

    async def _drain(self) -> None:
        """一次拿鎖、依序做完排隊的寫入（每段最多 WRITE_DRAIN_BUDGET_S，超過就讓出一次迴圈，鎖仍拿著，
        新到的寫入照樣排在後面）。鎖被別人拿著時由一個執行緒替整個佇列等（事件迴圈不卡在鎖上）。"""
        loop = asyncio.get_running_loop()
        while self._wq:
            if not self._lock.acquire(blocking=False):
                got = loop.run_in_executor(None, self._lock.acquire)
                try:
                    await asyncio.shield(got)
                except asyncio.CancelledError:              # 關閉時被取消：等到的鎖要放開
                    got.add_done_callback(lambda f: f.cancelled() or self._lock.release())
                    raise
            try:
                t0 = time.perf_counter()
                while self._wq and time.perf_counter() - t0 < WRITE_DRAIN_BUDGET_S:
                    task, fut = self._wq.popleft()
                    try:
                        out = task()
                    except BaseException as exc:            # noqa: BLE001  交給這一筆的呼叫端
                        if not fut.done():
                            fut.set_exception(exc)
                    else:
                        if not fut.done():
                            fut.set_result(out)
                if self._wq:
                    await asyncio.sleep(0)                  # 讓迴圈服務別人一次；鎖仍拿著，順序不變
            finally:
                self._lock.release()

    async def _await_checkpoint(self, ck: asyncio.Future) -> None:
        """等背景 checkpoint 做完；checkpoint 自己失敗或被取消不影響呼叫端，呼叫端被取消則照常往外拋（不再寫入）。"""
        try:
            await asyncio.shield(ck)
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
        except Exception:                                   # noqa: BLE001  _checkpoint 已記警告
            pass

    def _after_write(self) -> None:
        self._writes_since_ckpt += 1
        if self.path == ":memory:" or self._closing:
            return
        if self._writes_since_ckpt < CHECKPOINT_EVERY:
            # 寫得快時不等滿 CHECKPOINT_EVERY 筆：每 WAL_PROBE_EVERY 筆看一次 WAL 大小（一次 stat，約數微秒）
            if self._writes_since_ckpt % WAL_PROBE_EVERY or self._wal_size() <= self.wal_max_bytes:
                return
        if self._ckpt_task is not None and not self._ckpt_task.done():
            return
        self._writes_since_ckpt = 0
        self._ckpt_task = asyncio.get_running_loop().create_task(asyncio.to_thread(self._checkpoint))

    def _checkpoint(self) -> None:
        """背景執行緒（fsync 不在事件迴圈上）。

        只做 PASSIVE 時，持續寫入下 WAL 永遠不會在「全部寫回、沒人在讀」的時刻被下一筆寫入從頭重用，會一直長（W5.9 soak）。
        W5.9 的做法（PASSIVE 後拿寫入鎖 TRUNCATE）在 0.5 CPU 上每次停寫 110–130 ms：其中 60–100 ms 是 CFS 節流，
        16–19 ms 是鎖內寫回 PASSIVE 之後又進來的頁、以及 ftruncate 64 MB（釋放頁快取）；fsync 不到 1 ms（W5.10 實測）。
        現在（W5.10）：
        1. 小步：每 CHECKPOINT_EVERY 筆寫入就做，每次寫回的頁少。
        2. 鎖外連做 PASSIVE（不擋寫入），直到剩下的頁不超過 WAL_TAIL_FRAMES（最多 WAL_PASSES 次）。
        3. WAL 用到上限的 WAL_RESTART_FRACTION：短暫拿寫入鎖與主讀取連線的鎖，只寫回最後幾頁（_finish_wal）。
           全部寫回、沒有讀取釘住，下一筆寫入就從頭重用 WAL；不截斷檔案，檔案大小停在用過的最高點（journal_size_limit
           ＝上限，超過的部分在重用時截掉）。
        4. 真正的 TRUNCATE 只在啟動、關閉、以及 WAL 檔超過上限的 WAL_HARD_FACTOR 倍時（_truncate_wal）。
        COMMIT 的耐久性不變（checkpoint 只是把已提交的頁面搬回資料庫檔，寫回前後照常 fsync）。"""
        try:
            with self._ckpt_lock:
                if self._closing:
                    return
                if self._cconn is None:
                    self._cconn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
                    self._cconn.execute("PRAGMA busy_timeout=5000")
                conn = self._cconn
                if self._wal_size() > WAL_HARD_FACTOR * self.wal_max_bytes:   # 寫入比 checkpoint 快或曾被釘住
                    if self.clock() >= self._wal_retry_at:
                        self._truncate_wal(conn)
                    return
                # PASSIVE 只寫回它開始時 WAL 裡有的頁，回傳的頁數也是那一刻的：寫回期間進來的頁要下一次才看得到。
                # 所以用「這一次寫回了幾頁」估計鎖內要寫回多少（寫回期間進來的頁與寫回的量成正比）。
                frames = done = -1
                for _ in range(WAL_PASSES):
                    prev_frames, prev_done = frames, done
                    busy, frames, done = self._passive(conn)
                    copied = done - prev_done if 0 <= prev_done and prev_frames <= frames else done
                    tail = (frames - done) + copied
                    if tail <= WAL_TAIL_FRAMES:
                        break
                if frames * WAL_FRAME_BYTES > WAL_RESTART_FRACTION * self.wal_max_bytes \
                        and tail <= WAL_FINISH_MAX_FRAMES and self.clock() >= self._wal_retry_at:
                    self._finish_wal(conn)
        except sqlite3.Error as exc:
            log.warning("WAL checkpoint failed: %r", exc)

    def _passive(self, conn) -> tuple[int, int, int]:
        """一次 PASSIVE：(busy, WAL 裡的頁數, 已寫回的頁數)。"""
        busy, frames, done = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        self.wal_log_bytes = max(0, frames) * WAL_FRAME_BYTES
        return busy, frames, done

    def _stop_writes(self) -> bool:
        """呼叫端持有 _ckpt_lock。先拿主讀取連線的鎖、再拿寫入鎖（等待都有上限）；拿到回 True，呼叫端做完要 _resume_writes。
        先拿讀取鎖：等讀取結束的這段時間寫入照常（W5.10 實測，0.5 CPU 下先拿寫入鎖再等讀取鎖，停寫的大半是在等讀取鎖，
        最長 70 ms）。這段期間 _read 改到執行緒等、_read_sync 改用臨時連線讀。沒有程式碼拿著寫入鎖再拿讀取鎖
        （主讀取連線第一次開時會拿寫入鎖，但那時主連線已經開過，不會走到；而且兩邊的等待都有上限）。"""
        if not self._rlock.acquire(timeout=self.wal_lock_wait_s):
            self._wal_skip("read lock busy")
            return False
        if not self._lock.acquire(timeout=self.wal_lock_wait_s):
            self._rlock.release()
            self._wal_skip("write lock busy")
            return False
        self._stopped_at = time.perf_counter()             # 停寫從拿到寫入鎖算起
        self._gc_was_on = gc.isenabled()                   # W5.16：停寫期間不開始 GC（全量回收曾在停寫中停 678 ms）
        gc.disable()
        return True

    def _resume_writes(self) -> None:
        if self._gc_was_on:
            gc.enable()
        self._lock.release()
        self._rlock.release()
        self._record_pause(self._stopped_at)

    def _finish_wal(self, conn) -> None:
        """呼叫端持有 _ckpt_lock。停寫（_stop_writes），寫回最後幾頁：全部寫回就算成功，下一筆寫入（沒有讀取用到 WAL：
        之後開始的讀取直接讀資料庫檔）從頭重用 WAL。停寫期間只做這一次 PASSIVE（寫回尾巴、兩次 fsync），不 ftruncate。
        寫回不完（別的連線的讀取交易還用著舊的頁）：這一輪放棄、WAL_RETRY_S 內不再試，寫入不會一直停。"""
        if not self._stop_writes():
            return
        try:
            busy, frames, done = self._passive(conn)
            if busy or done < frames:
                self._wal_skip("a reader holds the WAL")
            else:
                self.wal_restarts += 1
        finally:
            self._resume_writes()

    def _record_pause(self, t0: float) -> None:
        self.wal_pause_ms.append((time.perf_counter() - t0) * 1000)
        self.wal_pause_at.append(self.clock())

    def _truncate_quiet(self, conn) -> None:
        """啟動與關閉（沒有別的寫入）：寫回全部並把 WAL 截成 0；別的程序還在讀就算了（不等）。"""
        try:
            conn.execute(f"PRAGMA busy_timeout={WAL_READER_WAIT_MS}")
            if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
                self.wal_truncations += 1
        except sqlite3.Error as exc:
            log.warning("WAL truncate failed: %r", exc)
        finally:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("PRAGMA busy_timeout=5000")

    def _wal_size(self) -> int:
        try:
            return os.path.getsize(self.path + "-wal")
        except OSError:
            return 0

    def _truncate_wal(self, conn: sqlite3.Connection) -> None:
        """呼叫端持有 _ckpt_lock。只在 WAL 檔超過上限的 WAL_HARD_FACTOR 倍時（W5.10）。停寫（_stop_writes）後
        本程序就沒有寫入，也沒有主讀取連線的讀取交易；TRUNCATE 寫回剩下的頁面、把 WAL 截成 0。
        只拿寫入鎖時，連續不斷的讀取會讓 TRUNCATE 一直等不到（實測 30 MB/s 時 WAL 到 546 MB）。這段期間：
        事件迴圈上的寫入與 _read 改到執行緒等（不卡迴圈）；_read_sync 改用臨時連線讀（不等）。
        其他連線（臨時讀取、別的程序）的讀取交易最多等 WAL_READER_WAIT_MS；等不到這一輪放棄、WAL_RETRY_S 內不再試，
        所以長的讀取只會延後截斷，不會讓寫入一直停住。"""
        if not self._stop_writes():
            return
        try:
            conn.execute(f"PRAGMA busy_timeout={WAL_READER_WAIT_MS}")
            try:
                busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            finally:
                conn.execute("PRAGMA busy_timeout=5000")
            if busy:
                self._wal_skip("a reader holds the WAL")
            else:
                self.wal_truncations += 1
        finally:
            self._resume_writes()

    def _wal_skip(self, why: str) -> None:
        self.wal_truncate_skips += 1
        now = self.clock()
        self._wal_retry_at = now + WAL_RETRY_S
        size = self._wal_size()
        if size > WAL_HARD_FACTOR * self.wal_max_bytes:     # 硬上限此刻不成立：計數並記警告（每分鐘最多一則）
            self.wal_over_hard += 1
            if now - self._wal_over_logged_at >= 60:
                self._wal_over_logged_at = now
                log.warning("WAL is %.0f MB, over %s x db_wal_max_mb, and could not be truncated (%s); "
                            "retrying in %.0f s", size / 2**20, WAL_HARD_FACTOR, why, WAL_RETRY_S)

    async def _read(self, fn, *args):
        """只讀的公開方法：WAL 下用另一條連線讀，不排在寫入（交易、批次 events）後面等同一把鎖。
        讀到的是呼叫當下已 COMMIT 的資料（BEGIN … COMMIT 內一致）。和 _write 一樣，讀取鎖空著就直接在事件迴圈上讀
        （索引查詢多半不到 1 ms；換執行緒要在 0.5 CPU 下搶 GIL，學習報告一份要讀十幾次）。:memory: 資料庫只有一條連線，走 _run。"""
        if self.path == ":memory:":
            return await self._run(fn, *args)
        if self._rlock.acquire(blocking=False):
            try:
                return self._read_on_rconn(fn, *args)
            finally:
                self._rlock.release()

        def locked():
            with self._rlock:
                return self._read_on_rconn(fn, *args)
        return await asyncio.to_thread(locked)

    def _read_on_rconn(self, fn, *args):
        """在 query_only 讀取連線上的一筆唯讀交易；呼叫端持有 _rlock。"""
        if self._rconn is None:
            self._connect_lock_free_check()
            self._rconn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            self._rconn.row_factory = sqlite3.Row
            self._rconn.execute("PRAGMA query_only=1")
            self._rconn.execute("PRAGMA busy_timeout=5000")
        c = self._rconn
        c.execute("BEGIN")
        try:
            return fn(c, *args)
        finally:
            c.execute("COMMIT")

    def _read_sync(self, fn, *args):
        """同步呼叫端（UserHistory.analysis 的重建，R-1）用的唯讀查詢：與 _read 同一條連線、同一把鎖，只是鎖被拿著時
        在原執行緒等（讀取很短）。:memory: 只有一條連線：在寫入鎖下讀。"""
        if self.path == ":memory:":
            with self._lock:
                conn = self._connect()
                conn.execute("BEGIN")
                try:
                    return fn(conn, *args)
                finally:
                    conn.execute("COMMIT")
        if self._rlock.acquire(blocking=False):
            try:
                return self._read_on_rconn(fn, *args)
            finally:
                self._rlock.release()
        # 讀取鎖被拿著（另一筆讀取，或 WAL 截斷，見 _truncate_wal）：同步呼叫端常在事件迴圈上，不等，用臨時連線讀
        self._connect_lock_free_check()
        c = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        try:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA query_only=1")
            c.execute("PRAGMA busy_timeout=5000")
            c.execute("BEGIN")
            try:
                return fn(c, *args)
            finally:
                c.execute("COMMIT")
        finally:
            c.close()

    def _connect_lock_free_check(self) -> None:
        """讀取連線第一次開之前，主連線要先開過（建立檔案、設 WAL）。"""
        if self._conn is None:
            with self._lock:
                self._connect()

    # ------------------------------------------------------------------ 交易（ADR-0001 §5.1）

    def transaction(self) -> "_Transaction":
        """`async with db.transaction() as tx:` — 區塊正常結束時一次 BEGIN IMMEDIATE → 依序執行 → COMMIT。

        失敗：sqlite3.Error → StorageError；guard 命中 → Duplicate；require 命中 → Conflict（都已 ROLLBACK）。
        區塊內拋例外：一條語句都不執行，原例外照拋。同一個 task 內巢狀 → RuntimeError。"""
        return _Transaction(self)

    async def _commit_async(self, ops: list[tuple[str, str, tuple]]) -> None:
        t0 = time.perf_counter()                  # 含等寫入鎖的時間（GET /debug/stats，SYNC §11.4）
        try:
            await self._write(lambda: self._commit_ops(ops))
        finally:
            self.tx_ms.append((time.perf_counter() - t0) * 1000)

    def _commit(self, ops: list[tuple[str, str, tuple]]) -> None:
        """同步版（執行緒內呼叫）：拿寫入鎖再提交。"""
        t0 = time.perf_counter()
        try:
            with self._lock:
                self._commit_ops(ops)
        finally:
            self.tx_ms.append((time.perf_counter() - t0) * 1000)

    def _commit_locked(self, ops: list[tuple[str, str, tuple]]) -> None:
        with self._lock:
            self._commit_ops(ops)

    def _commit_ops(self, ops: list[tuple[str, str, tuple]]) -> None:
        """呼叫端持有寫入鎖。"""
        c = self._connect()
        try:
            c.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            raise StorageError(str(exc)) from exc
        try:
            for kind, sql, params in ops:
                cur = c.execute(sql, params)
                if kind == "guard" and not _affected(cur):
                    raise Duplicate(sql.split("(")[0].strip())
                if kind == "require" and not _affected(cur):
                    raise Conflict(sql.split("(")[0].strip())
            if self._fault > 0:
                self._fault -= 1
                raise sqlite3.OperationalError("injected storage fault")
            c.execute("COMMIT")
        except (Duplicate, Conflict):
            c.execute("ROLLBACK")
            raise
        except sqlite3.Error as exc:
            with _suppress():
                c.execute("ROLLBACK")
            raise StorageError(str(exc)) from exc
        except BaseException:
            with _suppress():
                c.execute("ROLLBACK")
            raise
        if self._lost > 0:                       # 已 COMMIT；只是呼叫端以為失敗（測試注入）
            self._lost -= 1
            raise StorageError("injected: commit notice lost")

    # ------------------------------------------------------------------ 啟動與遷移（SPEC-EXP-SYNC §2.4）

    async def init(self) -> None:
        await asyncio.to_thread(self._init_sync)

    def _init_sync(self) -> None:
        with self._lock:
            fresh = not os.path.exists(self.path) or os.path.getsize(self.path) == 0 if self.path != ":memory:" else True
            c = self._connect()
            if self.path != ":memory:" and self._wal_size() > 0:
                self._truncate_quiet(c)                            # 上次當掉留下的 WAL：還沒有寫入，截成 0（W5.10）
            if fresh:
                c.execute("PRAGMA auto_vacuum = INCREMENTAL")      # 新建資料庫才設（§2.5）
            cols = [r[1] for r in c.execute("PRAGMA table_info(boss_battles)")]
            if "snapshot" in cols:                                 # W6-P1：未發布的單段表 → 換成兩段（列不保留）
                c.execute("DROP TABLE boss_battles")
            c.executescript(_SCHEMA)                               # 版本 0 的表
            current = c.execute("PRAGMA user_version").fetchone()[0]
            if current > SCHEMA_VERSION:
                log.warning("database user_version %s is newer than this server (%s); starting anyway",
                            current, SCHEMA_VERSION)
            elif current < SCHEMA_VERSION:
                if not fresh:
                    self._backup(c, SCHEMA_VERSION)
                c.execute("BEGIN IMMEDIATE")
                try:
                    for v in range(current + 1, SCHEMA_VERSION + 1):
                        MIGRATIONS[v](c)
                    c.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
                    c.execute("COMMIT")
                except BaseException:
                    c.execute("ROLLBACK")
                    raise
            c.execute(_DROP_ENDED_BOSS)                                    # §9.6：已結束場次的列不復活
            c.execute("UPDATE boss_battles SET owner_session = NULL WHERE owner_session IS NOT NULL")   # §9.6 啟動
            self._expire_backups()

    def _backup(self, c: sqlite3.Connection, target: int) -> None:
        """遷移前 VACUUM INTO '<db>.pre-v{目標}'；可用空間不足（< 檔案大小 × 2 + 50 MB）就記警告並略過。"""
        if self.path == ":memory:":
            return
        dest = f"{self.path}.pre-v{target}"
        need = os.path.getsize(self.path) * 2 + 50 * 1024 * 1024
        if _free_bytes(self.path) < need:
            log.warning("skipping pre-migration backup %s: not enough free disk", dest)
            return
        if os.path.exists(dest):
            os.remove(dest)
        c.execute("VACUUM INTO ?", (dest,))

    def _expire_backups(self) -> None:
        if self.path == ":memory:":
            return
        folder = os.path.dirname(os.path.abspath(self.path))
        prefix = os.path.basename(self.path) + ".pre-v"
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            if name.startswith(prefix) and self.clock() - os.path.getmtime(full) > BACKUP_KEEP_S:
                with _suppress():
                    os.remove(full)

    # ------------------------------------------------------------------ 保留與清除（SPEC-EXP-SYNC §2.5）

    def storage_low(self, min_free_mb: float) -> bool:
        """資料庫所在磁碟可用空間低於 min_free_mb → True（Hub 據此拒絕建立新組並記警告）。"""
        if self.path == ":memory:":
            return False
        return _free_bytes(self.path) < min_free_mb * 1024 * 1024

    async def _delete_chunked(self, table: str, key: str, where: str, args: tuple) -> int:
        """DELETE FROM table WHERE where，每筆交易最多 PURGE_CHUNK 列（依主鍵 key 選列）；回傳刪除的列數。"""
        total = 0
        while True:
            def fn(c):
                return c.execute(f"DELETE FROM {table} WHERE ({key}) IN "
                                 f"(SELECT {key} FROM {table} WHERE {where} LIMIT {PURGE_CHUNK})", args).rowcount
            n = await self._run(fn, threaded=True)
            total += n
            if n < PURGE_CHUNK:
                return total
            await self._wal_relief()

    async def _wal_relief(self) -> None:
        """WAL 超過上限：等進行中的 checkpoint，或在執行緒做一次（含截斷），再繼續大批寫入。"""
        if self.path == ":memory:" or self._closing or self._wal_size() <= self.wal_max_bytes:
            return
        ck = self._ckpt_task
        if ck is None or ck.done():
            ck = self._ckpt_task = asyncio.get_running_loop().create_task(asyncio.to_thread(self._checkpoint))
            self._writes_since_ckpt = 0
        await self._await_checkpoint(ck)

    async def purge(self, now: Optional[float] = None, *, action_keep_h: float = 24, evidence_keep_days: float = 365,
                    event_keep_days: float = 30, evidence_max_rows: int = 250_000,
                    unended_after_h: float = 48) -> dict:
        """§2.5 的清除；啟動時與每小時由 Hub 呼叫一次。回傳統計。

        - exp_lab_actions：場次結束 action_keep_h 後刪除；未結束但開始超過 unended_after_h 的場次，
          以「開始 + unended_after_h」為結束時刻（重啟遺留）。
        - expedition_evidence：結算動詞保留 evidence_keep_days，其他動詞 event_keep_days。
        - 列數超過 evidence_max_rows：先刪 180 天以前；仍超過則設 evidence_capped（停止寫入參與類動詞）並記警告。
        - 新建資料庫（auto_vacuum = INCREMENTAL）清除後執行 incremental_vacuum(1000)；不做完整 VACUUM。"""
        now = self.clock() if now is None else now

        def iso(ts: float) -> str:
            return datetime.fromtimestamp(ts, timezone.utc).isoformat()

        settled = tuple(sorted(SETTLED_VERBS))
        marks = ",".join("?" * len(settled))

        # W5.9：分批刪（每批 PURGE_CHUNK 列一筆交易，在執行緒，不卡事件迴圈）。一筆交易的 WAL 截不掉，一次刪完
        # 會讓 WAL 長到整批的大小（伺服器映像檔的 SQLite 預設 secure_delete=1，soak 的啟動清除寫了 350 MB）；
        # 批與批之間 WAL 超過上限就先 checkpoint＋截斷。清除可重跑：中途當掉，下一次接著刪。
        stats = {"actions_deleted": await self._delete_chunked(
            "exp_lab_actions", "session_id, username, action_id",
            "session_id IN (SELECT id FROM sessions WHERE "
            "COALESCE(ended_at, CASE WHEN started_at < ? THEN started_at + ? END) < ?)",
            (now - unended_after_h * 3600, unended_after_h * 3600, now - action_keep_h * 3600))}
        n = await self._delete_chunked("expedition_evidence", "username, event_id",
                                       f"verb IN ({marks}) AND julianday(occurred_at) < julianday(?)",
                                       (*settled, iso(now - evidence_keep_days * 86400)))
        n += await self._delete_chunked("expedition_evidence", "username, event_id",
                                        f"verb NOT IN ({marks}) AND julianday(occurred_at) < julianday(?)",
                                        (*settled, iso(now - event_keep_days * 86400)))

        def count(c):
            return c.execute("SELECT COUNT(*) FROM expedition_evidence").fetchone()[0]
        rows = await self._run(count, threaded=True)
        if rows > evidence_max_rows:
            n += await self._delete_chunked("expedition_evidence", "username, event_id",
                                            "julianday(occurred_at) < julianday(?)", (iso(now - 180 * 86400),))
            rows = await self._run(count, threaded=True)
        stats["evidence_deleted"] = n
        stats["boss_battles_deleted"] = await self._run(lambda c: c.execute(     # §9.6：等待認領超過 24 h
            "DELETE FROM boss_battles WHERE owner_session IS NULL AND started_at < ?",
            (now - BOSS_KEEP_S,)).rowcount + c.execute(_DROP_ENDED_BOSS).rowcount)
        stats["evidence_rows"] = rows
        self.evidence_capped = stats["evidence_rows"] > evidence_max_rows
        if self.evidence_capped:
            log.warning("expedition evidence has %s rows (limit %s); participation verbs are no longer written",
                        stats["evidence_rows"], evidence_max_rows)

        def vacuum():
            with self._lock:
                c = self._connect()
                if c.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                    return False
                c.execute("PRAGMA incremental_vacuum(1000)").fetchall()
                return True

        stats["incremental_vacuum"] = await asyncio.to_thread(vacuum)
        return stats

    # ------------------------------------------------------------------ EAI 讀取

    async def get_lab_action(self, session_id: int, username: str, action_id: str) -> Optional[dict]:
        """已處理動作（§2.1）；Hub 在 guard 命中但記憶體帳本沒有時讀回原結果。"""
        row = await self._read(lambda c: c.execute(
            "SELECT lab_id, action, payload_hash, result_json, created_at FROM exp_lab_actions "
            "WHERE session_id=? AND username=? AND action_id=?", (session_id, username, action_id)).fetchone())
        if row is None:
            return None
        return {"lab_id": row["lab_id"], "action": row["action"], "payload_hash": row["payload_hash"],
                "result": _unpack_json(row["result_json"]), "created_at": row["created_at"]}

    async def existing_evidence_ids(self, username: str, event_ids: list[str]) -> set[str]:
        """這些 event_id 裡本人已在證據表的（交易撞 guard 時，Hub 用來找出已結算的 attempt）。"""
        ids = list(dict.fromkeys(event_ids))[:200]
        if not ids:
            return set()
        marks = ",".join("?" * len(ids))
        rows = await self._read(lambda c: c.execute(
            f"SELECT event_id FROM expedition_evidence WHERE username=? AND event_id IN ({marks})",
            (username, *ids)).fetchall())
        return {r["event_id"] for r in rows}

    async def session_evidence(self, session_id: int) -> list[dict]:
        """一個場次所有人的證據列（教材報告的彙總用，例如 boss_round_report；不回傳給玩家）。"""
        return await self._read(lambda c: [dict(r) for r in c.execute(
            "SELECT * FROM expedition_evidence WHERE session_id=? ORDER BY occurred_at, event_id",
            (session_id,)).fetchall()])

    async def session_start(self, session_id: int) -> Optional[dict]:
        """場次的開局紀錄：{pack_id, settings_json（原文字）}；沒有這個場次 → None。"""
        row = await self._read(lambda c: c.execute(
            "SELECT pack_id, settings_json FROM sessions WHERE id=?", (session_id,)).fetchone())
        return None if row is None else {"pack_id": row["pack_id"], "settings_json": row["settings_json"]}

    async def evidence(self, username: str) -> list[dict]:
        return await self._read(_evidence_rows, username)

    def evidence_sync(self, username: str) -> list[dict]:
        """與 evidence() 相同，同步版（UserHistory.analysis 需要較舊原始列重建時用，R-1）。"""
        return self._read_sync(_evidence_rows, username)

    async def lesson_attempts(self, lesson_id: int) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT * FROM lesson_attempts WHERE lesson_id=? ORDER BY round_no, window", (lesson_id,)).fetchall())
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ 非權威 events 的批次寫入（SYNC §11.5）

    def submit_event(self, session_id: int, username: str | None, type: str, payload: dict) -> bool:
        """排進批次寫入佇列，立即返回（不 await、不等資料庫）。佇列滿了就丟掉這一筆、計數並記 ERROR，回 False。
        同一個場次的 seq 依送進佇列的順序遞增；和交易內寫的 events（tx.log_event）依實際寫入的先後編號。"""
        if len(self._ev_queue) >= self.event_queue_max:
            self.events_dropped += 1
            if self.events_dropped == 1 or self.events_dropped % 1000 == 0:
                log.error("event log queue full (%s): dropped %s events so far (session=%s type=%s)",
                          self.event_queue_max, self.events_dropped, session_id, type)
            return False
        self._ev_queue.append((session_id, username, type, payload, self.clock()))
        self._ev_idle.clear()
        if self._ev_task is None or self._ev_task.done():
            self._ev_task = asyncio.get_running_loop().create_task(self._event_writer())
        return True

    @property
    def events_queued(self) -> int:
        return len(self._ev_queue)

    async def _event_writer(self) -> None:
        """一次取走佇列裡所有的紀錄，寫成一筆交易；寫的期間進來的下一輪再寫。寫入失敗：放回佇列前端、稍後再試。"""
        try:
            while self._ev_queue:
                batch = list(self._ev_queue)
                self._ev_queue.clear()
                try:
                    await self._run(self._write_events, batch)
                    self.event_batches += 1
                except sqlite3.Error as exc:
                    log.warning("event log batch of %s not written, retrying: %r", len(batch), exc)
                    keep = max(0, self.event_queue_max - len(self._ev_queue))
                    lost = len(batch) - keep
                    if lost > 0:
                        self.events_dropped += lost
                        log.error("event log queue full (%s): dropped %s events", self.event_queue_max, lost)
                    self._ev_queue.extendleft(reversed(batch[:keep]))
                    await asyncio.sleep(EVENT_RETRY_S)
        finally:
            if not self._ev_queue:
                self._ev_idle.set()

    @staticmethod
    def _write_events(c: sqlite3.Connection, batch: list) -> None:
        seq: dict[int, int] = {}
        rows = []
        for session_id, username, type, payload, ts in batch:
            if session_id not in seq:
                seq[session_id] = c.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE session_id = ?",
                                            (session_id,)).fetchone()[0]
            seq[session_id] += 1
            rows.append((session_id, seq[session_id], ts, username, type,
                         json.dumps(payload, ensure_ascii=False, default=str)))
        c.executemany("INSERT INTO events (session_id, seq, ts, username, type, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
                      rows)

    async def flush_events(self, timeout: Optional[float] = None) -> bool:
        """等佇列寫完（測試、讀取 events、關閉時用）。逾時回 False。"""
        if not self._ev_queue and (self._ev_task is None or self._ev_task.done()):
            return True
        try:
            await asyncio.wait_for(self._ev_idle.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def close(self) -> None:
        await self.flush_events(EVENT_CLOSE_FLUSH_S)
        self._closing = True              # W5.9：不再排新的 checkpoint；進行中的（含截斷）在下面等它做完再關連線
        if self._ev_task is not None and not self._ev_task.done():
            self._ev_task.cancel()
        if self._ev_queue:
            log.error("closing: %s event log rows not written", len(self._ev_queue))

        if self._ckpt_task is not None:
            await self._await_checkpoint(self._ckpt_task)
        while self._drainer is not None and not self._drainer.done():   # W5.16：排隊的寫入（含呼叫端已取消的）先做完再關連線
            await asyncio.shield(self._drainer)

        def task():
            with self._ckpt_lock:
                if self._cconn is not None:
                    self._cconn.close()
                    self._cconn = None
            with self._rlock:
                if self._rconn is not None:
                    self._rconn.close()
                    self._rconn = None
            with self._lock:
                if self._conn is not None:
                    self._conn.close()
                    self._conn = None

        await asyncio.to_thread(task)

    async def create_user(self, username: str, password_hash: str) -> bool:
        def fn(c: sqlite3.Connection) -> bool:
            try:
                c.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (username, password_hash, time.time()),
                )
                return True
            except sqlite3.IntegrityError:
                return False

        return await self._run(fn)

    async def get_password_hash(self, username: str) -> str | None:
        def fn(c):
            row = c.execute("SELECT password_hash FROM users WHERE username = ?", (username,)).fetchone()
            return row["password_hash"] if row else None

        return await self._read(fn)

    async def create_session(
        self, room_code: str, pack_id: str, settings: dict, members: list[tuple[str, str]]
    ) -> int:
        def fn(c):
            cur = c.execute(
                "INSERT INTO sessions (room_code, pack_id, settings_json, started_at) VALUES (?, ?, ?, ?)",
                (room_code, pack_id, json.dumps(settings, ensure_ascii=False), time.time()),
            )
            sid = cur.lastrowid
            c.executemany(
                "INSERT INTO session_members (session_id, username, team, is_ai) VALUES (?, ?, ?, 0)",
                [(sid, u, t) for u, t in members],
            )
            return sid

        return await self._run(fn)

    async def log_event(self, session_id: int, username: str | None, type: str, payload: dict) -> None:
        def fn(c):
            row = c.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events WHERE session_id = ?", (session_id,)).fetchone()
            c.execute(
                "INSERT INTO events (session_id, seq, ts, username, type, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, row["m"] + 1, time.time(), username, type, json.dumps(payload, ensure_ascii=False, default=str)),
            )

        await self._run(fn)

    async def events(self, session_id: int) -> list[dict[str, Any]]:
        await self.flush_events()                 # 先寫完排隊中的紀錄，讀到的才完整
        def fn(c):
            rows = c.execute(
                "SELECT seq, username, type, payload_json FROM events WHERE session_id = ? ORDER BY seq", (session_id,)
            ).fetchall()
            return [
                {"seq": r["seq"], "username": r["username"], "type": r["type"], "payload": json.loads(r["payload_json"])}
                for r in rows
            ]

        return await self._read(fn)

    async def end_session(self, session_id: int, reason: str) -> None:
        await self._run(
            lambda c: c.execute(
                "UPDATE sessions SET ended_at = ?, end_reason = ? WHERE id = ?", (time.time(), reason, session_id)
            )
        )

    async def add_xp(self, username: str, session_id: int | None, amount: int, reason_code: str) -> None:
        await self._run(
            lambda c: c.execute(
                "INSERT INTO xp_ledger (username, session_id, amount, reason_code, ts) VALUES (?, ?, ?, ?, ?)",
                (username, session_id, amount, reason_code, time.time()),
            )
        )

    async def total_xp(self, username: str) -> int:
        def fn(c):
            row = c.execute("SELECT COALESCE(SUM(amount), 0) AS s FROM xp_ledger WHERE username = ?", (username,)).fetchone()
            return int(row["s"])

        return await self._read(fn)

    # ------------------------------------------------------------------ M3（interfaces §5.5）

    async def session_members(self, session_id: int) -> dict[str, str]:
        rows = await self._read(lambda c: c.execute(
            "SELECT username, team FROM session_members WHERE session_id=?", (session_id,)).fetchall())
        return {r["username"]: r["team"] for r in rows}

    async def save_session_result(self, session_id: int, username: str, mode: str, report: dict,
                                  stars: int, xp: int, ended_at: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT INTO session_results (session_id, username, mode, report_json, stars, xp, ended_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (session_id, username, mode, _pack_json(report)[0], stars, xp, _iso(ended_at))))

    async def history(self, username: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT r.session_id, s.pack_id, r.mode, r.stars, r.xp, r.ended_at FROM session_results r "
            "JOIN sessions s ON s.id = r.session_id WHERE r.username=? ORDER BY r.ended_at DESC, r.session_id DESC",
            (username,)).fetchall())
        return [dict(r) for r in rows]

    async def reports(self, username: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT session_id, report_json, ended_at FROM session_results WHERE username=? "
            "ORDER BY ended_at, session_id, rowid", (username,)).fetchall())
        return [{**_unpack_json(r["report_json"]), "session_id": r["session_id"], "ended_at": r["ended_at"]}
                for r in rows]

    async def report_agg_state(self, username: str) -> dict:
        """QA W5：本人的報告彙總列與 session_results 指紋（不解壓任何報告）。
        回傳 {"row": {version, n_reports, max_rowid, agg_json} | None, "count", "max_rowid"}。"""
        def fn(c):
            row = c.execute("SELECT version, n_reports, max_rowid, agg_json FROM user_report_agg WHERE username=?",
                            (username,)).fetchone()
            n, mx = c.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM session_results WHERE username=?",
                              (username,)).fetchone()
            return {"row": dict(row) if row else None, "count": n, "max_rowid": mx}
        return await self._read(fn)

    def report_page_sync(self, username: str, after: Optional[tuple], limit: int) -> list[dict]:
        """彙總重建用（在執行緒呼叫）：依 (ended_at, session_id, rowid) 排序的一頁報告，已解壓。
        after：上一頁最後一列的 (ended_at, session_id, rowid)。每列多帶 _key。"""
        def fn(c):
            if after is None:
                rows = c.execute("SELECT rowid, session_id, report_json, ended_at FROM session_results "
                                 "WHERE username=? ORDER BY ended_at, session_id, rowid LIMIT ?",
                                 (username, limit)).fetchall()
            else:
                rows = c.execute("SELECT rowid, session_id, report_json, ended_at FROM session_results "
                                 "WHERE username=? AND (ended_at, session_id, rowid) > (?, ?, ?) "
                                 "ORDER BY ended_at, session_id, rowid LIMIT ?",
                                 (username, *after, limit)).fetchall()
            return [{**_unpack_json(r["report_json"]), "session_id": r["session_id"], "ended_at": r["ended_at"],
                     "_key": (r["ended_at"], r["session_id"], r["rowid"])} for r in rows]
        return self._read_sync(fn)

    async def reports_for_session(self, username: str, session_id: int) -> list[dict]:
        """本人在一場的報告（探險重播）：只讀、只解壓那一場的列；順序同 reports()。"""
        rows = await self._read(lambda c: c.execute(
            "SELECT session_id, report_json, ended_at FROM session_results WHERE username=? AND session_id=? "
            "ORDER BY ended_at, session_id, rowid", (username, session_id)).fetchall())
        return [{**_unpack_json(r["report_json"]), "session_id": r["session_id"], "ended_at": r["ended_at"]}
                for r in rows]

    def evidence_page_sync(self, username: str, after: Optional[tuple], limit: int) -> list[dict]:
        """GET /me/profile 用（在執行緒呼叫）：本人證據的一頁，順序同 evidence()（occurred_at, event_id）。
        after：上一頁最後一列的 (occurred_at, event_id)。"""
        def fn(c):
            if after is None:
                rows = c.execute("SELECT * FROM expedition_evidence WHERE username=? "
                                 "ORDER BY occurred_at, event_id LIMIT ?", (username, limit)).fetchall()
            else:
                rows = c.execute("SELECT * FROM expedition_evidence WHERE username=? AND (occurred_at, event_id) > (?, ?) "
                                 "ORDER BY occurred_at, event_id LIMIT ?", (username, *after, limit)).fetchall()
            return [dict(r) for r in rows]
        return self._read_sync(fn)

    def history_sync(self, username: str) -> list[dict]:
        """同 history()，同步版（在執行緒呼叫；GET /me/profile）。"""
        return self._read_sync(lambda c: [dict(r) for r in c.execute(
            "SELECT r.session_id, s.pack_id, r.mode, r.stars, r.xp, r.ended_at FROM session_results r "
            "JOIN sessions s ON s.id = r.session_id WHERE r.username=? ORDER BY r.ended_at DESC, r.session_id DESC",
            (username,)).fetchall()])

    async def save_replay(self, session_id: int, replay: dict) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO session_replays (session_id, replay_json) VALUES (?,?)",
            (session_id, json.dumps(replay, ensure_ascii=False))))

    async def replay(self, session_id: int) -> dict | None:
        row = await self._read(lambda c: c.execute(
            "SELECT replay_json FROM session_replays WHERE session_id=?", (session_id,)).fetchone())
        return json.loads(row["replay_json"]) if row else None

    async def add_concept_result(self, username: str, session_id: int, pack_id: str, chapter_id: str,
                                 concept_id: str, assigned: int, first_ok: int, played_at: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT INTO concept_results VALUES (?,?,?,?,?,?,?,?)",
            (username, session_id, pack_id, chapter_id, concept_id, assigned, first_ok, _iso(played_at))))

    async def recent_concept_results(self, username: str, pack_id: str, chapter_id: str,
                                     n: int = 3) -> list[tuple[int, int]]:
        rows = await self._read(lambda c: c.execute(
            "SELECT assigned, first_ok FROM concept_results WHERE username=? AND pack_id=? AND chapter_id=? "
            "ORDER BY played_at DESC, rowid DESC LIMIT ?", (username, pack_id, chapter_id, n)).fetchall())
        return [(r["assigned"], r["first_ok"]) for r in rows]

    async def get_mastery(self, username: str, pack_id: str, concept_id: str) -> tuple[int, datetime] | None:
        row = await self._read(lambda c: c.execute(
            "SELECT interval_level, next_due FROM concept_mastery WHERE username=? AND pack_id=? AND concept_id=?",
            (username, pack_id, concept_id)).fetchone())
        return (row["interval_level"], _dt(row["next_due"])) if row else None

    async def set_mastery(self, username: str, pack_id: str, concept_id: str, level: int, next_due: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO concept_mastery VALUES (?,?,?,?,?)",
            (username, pack_id, concept_id, level, _iso(next_due))))

    async def mastery_list(self, username: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT pack_id, concept_id, interval_level, next_due FROM concept_mastery WHERE username=? "
            "ORDER BY next_due", (username,)).fetchall())
        return [{**dict(r), "next_due": _dt(r["next_due"])} for r in rows]

    async def get_stage(self, username: str, pack_id: str, chapter_id: str) -> tuple[str, bool]:
        row = await self._read(lambda c: c.execute(
            "SELECT stage, probe_passed FROM chapter_stage WHERE username=? AND pack_id=? AND chapter_id=?",
            (username, pack_id, chapter_id)).fetchone())
        return (row["stage"], bool(row["probe_passed"])) if row else ("novice", False)

    async def set_stage(self, username: str, pack_id: str, chapter_id: str, stage: str, probe_passed: bool) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO chapter_stage VALUES (?,?,?,?,?)",
            (username, pack_id, chapter_id, stage, int(probe_passed))))

    async def stages(self, username: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT pack_id, chapter_id, stage, probe_passed FROM chapter_stage WHERE username=?",
            (username,)).fetchall())
        return [{**dict(r), "probe_passed": bool(r["probe_passed"])} for r in rows]

    async def add_lesson(self, username: str, pack_id: str, concept_id: str, point_id: str, quote: str | None,
                         correction: str | None, bet_level: int | None, created_at: datetime,
                         due_d1: datetime, due_d7: datetime) -> int:
        def task(c):
            cur = c.execute(
                _ADD_LESSON,
                (username, pack_id, concept_id, point_id, quote, correction, bet_level,
                 _iso(created_at), _iso(due_d1), _iso(due_d7), _iso(created_at + D1_SPAN)))
            return cur.lastrowid
        return await self._run(task)

    async def open_lessons(self, username: str, pack_id: str, concept_id: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT * FROM lesson_book WHERE username=? AND pack_id=? AND concept_id=? AND resolved_at IS NULL "
            "ORDER BY id", (username, pack_id, concept_id)).fetchall())
        return [_lesson(r) for r in rows]

    async def update_lesson(self, lesson_id: int, fields: dict) -> None:
        sql, values = _update_lesson_sql(lesson_id, fields)
        if sql:
            await self._run(lambda c: c.execute(sql, values))

    async def lessons(self, username: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT * FROM lesson_book WHERE username=? ORDER BY id", (username,)).fetchall())
        return [_lesson(r) for r in rows]

    async def unresolved_lessons(self, username: str) -> list[dict]:
        """本人全部未結案的錯題（record_report 只需要這些；已結案的只計數，見 resolved_lesson_count）。"""
        rows = await self._read(lambda c: c.execute(
            "SELECT * FROM lesson_book WHERE username=? AND resolved_at IS NULL ORDER BY id", (username,)).fetchall())
        return [_lesson(r) for r in rows]

    async def resolved_lesson_count(self, username: str) -> int:
        return (await self._read(lambda c: c.execute(
            "SELECT COUNT(*) FROM lesson_book WHERE username=? AND resolved_at IS NOT NULL", (username,)).fetchone()))[0]

    async def badges(self, username: str) -> dict[str, str]:
        rows = await self._read(lambda c: c.execute(
            "SELECT badge_code, tier FROM user_badges WHERE username=?", (username,)).fetchall())
        return {r["badge_code"]: r["tier"] for r in rows}

    async def set_badge(self, username: str, code: str, tier: str, earned_at: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO user_badges VALUES (?,?,?,?)", (username, code, tier, _iso(earned_at))))

    async def xp_by_reason(self, username: str) -> dict[str, int]:
        rows = await self._read(lambda c: c.execute(
            "SELECT reason_code, SUM(amount) AS total FROM xp_ledger WHERE username=? GROUP BY reason_code",
            (username,)).fetchall())
        return {r["reason_code"]: r["total"] for r in rows}

    # ------------------------------------------------------------------ 跨重啟的關主戰（SPEC-EXP-SYNC §9.6）

    async def find_boss_battle(self, username: str, pack_id: str) -> Optional[dict]:
        """等待認領（owner_session IS NULL）、本人是成員、同主題包的那一場（最新的一列）。"""
        row = await self._read(lambda c: c.execute(
            "SELECT b.battle_id, b.pack_revision, b.state, b.started_at, s.static FROM boss_battles b "
            "LEFT JOIN boss_battle_static s ON s.battle_id = b.battle_id AND s.static_rev = b.static_rev "
            "WHERE b.owner_session IS NULL AND b.pack_id = ? "
            "AND EXISTS (SELECT 1 FROM json_each(b.members_json) WHERE value = ?) "
            "ORDER BY b.updated_at DESC LIMIT 1", (pack_id, username)).fetchone())
        if row is None:
            return None
        snap = json.loads(row["state"])
        if row["static"] is not None:
            snap["static"] = row["static"]                 # static_rev 不符的 static 不給（狀態機會拒絕、Hub 關閉）
        return {"battle_id": row["battle_id"], "pack_revision": row["pack_revision"],
                "snapshot": snap, "started_at": row["started_at"]}

    async def claim_boss_battle(self, battle_id: str, session_id: int) -> bool:
        """條件式 UPDATE：只有一個場次會影響到 1 列（寫入是序列的）。"""
        return bool(await self._run(lambda c: c.execute(
            "UPDATE boss_battles SET owner_session = ? WHERE battle_id = ? AND owner_session IS NULL",
            (session_id, battle_id)).rowcount))

    async def release_boss_battle(self, battle_id: str, session_id: int) -> None:
        await self._run(lambda c: c.execute(
            "UPDATE boss_battles SET owner_session = NULL WHERE battle_id = ? AND owner_session = ?",
            (battle_id, session_id)))

    async def drop_boss_battle(self, battle_id: str) -> None:
        """關閉、不扣不給（過期、版本不同、還原被拒）。"""
        await self._run(lambda c: c.execute("DELETE FROM boss_battles WHERE battle_id = ?", (battle_id,)))

    # ------------------------------------------------------------------ 島嶼探險存檔（specs/expedition.md §10）

    async def get_expedition_save(self, username: str, pack_id: str) -> dict | None:
        row = await self._read(lambda c: c.execute(
            "SELECT state FROM expedition_saves WHERE username=? AND pack_id=?", (username, pack_id)).fetchone())
        return json.loads(row["state"]) if row else None

    async def save_expedition(self, username: str, pack_id: str, state: dict) -> None:
        text = json.dumps(state, ensure_ascii=False)
        now = datetime.now(timezone.utc).isoformat()
        await self._run(lambda c: c.execute(_SAVE_EXPEDITION, (username, pack_id, text, now)))

    async def npc_memory(self, username: str, source_pack_id: str) -> dict | None:
        """跨包回想（SYNC §12）：本人來源包存檔裡**來源包自己的** eai_v1.npc[source_pack_id]。
        存檔不存在（fresh 清除過）→ None（來源已消失）；有存檔但沒有這個分區或格式不對 → {}。"""
        state = await self.get_expedition_save(username, source_pack_id)
        return npc_partition(state, source_pack_id)

    async def list_expedition_saves(self, username: str) -> list[dict]:
        rows = await self._read(lambda c: c.execute(
            "SELECT pack_id, state, updated_at FROM expedition_saves WHERE username=? ORDER BY updated_at DESC",
            (username,)).fetchall())
        return [{"pack_id": r["pack_id"], "state": json.loads(r["state"]), "updated_at": r["updated_at"]} for r in rows]

    async def delete_expedition_save(self, username: str, pack_id: str) -> None:
        await self._run(lambda c: c.execute(
            "DELETE FROM expedition_saves WHERE username=? AND pack_id=?", (username, pack_id)))

    async def reset_expedition_save(self, username: str, pack_id: str, keep: dict | None) -> None:
        """開新的一局（fresh）：整份存檔換成 keep（本人的已見歷程），沒有就刪除。單一語句：中途失敗舊存檔原樣保留，
        不會有「刪了、還沒寫回」的空窗。"""
        if keep is None:
            await self.delete_expedition_save(username, pack_id)
            return
        text = json.dumps(keep, ensure_ascii=False)
        now = datetime.now(timezone.utc).isoformat()
        await self._run(lambda c: c.execute(_SAVE_EXPEDITION, (username, pack_id, text, now)))

    async def set_session_trial(self, session_id: int, trial: dict) -> None:
        """W5-7：本場次的固定分組（每場次一列，重算時覆寫）。"""
        now = datetime.now(timezone.utc).isoformat()
        await self._run(lambda c: c.execute(
            "INSERT INTO session_trial (session_id, team_key, dialogue_arm, registered, mixed, team_size, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET team_key=excluded.team_key, "
            "dialogue_arm=excluded.dialogue_arm, registered=excluded.registered, mixed=excluded.mixed, "
            "team_size=excluded.team_size, updated_at=excluded.updated_at",
            (session_id, trial["team_key"], trial["dialogue_arm"], int(trial["registered"]), int(trial["mixed"]),
             trial["team_size"], now)))

    async def get_session_trial(self, session_id: int) -> dict | None:
        row = await self._read(lambda c: c.execute(
            "SELECT team_key, dialogue_arm, registered, mixed, team_size FROM session_trial WHERE session_id=?",
            (session_id,)).fetchone())
        if row is None:
            return None
        return {"team_key": row["team_key"], "dialogue_arm": row["dialogue_arm"], "registered": bool(row["registered"]),
                "mixed": bool(row["mixed"]), "team_size": row["team_size"]}

    async def add_session_member(self, session_id: int, username: str, team: str = "A") -> None:
        """探險可以中途加入：把新成員記到場次裡（歷史與重播用）。"""
        await self._run(lambda c: c.execute(
            "INSERT OR IGNORE INTO session_members (session_id, username, team) VALUES (?, ?, ?)",
            (session_id, username, team)))


def _affected(cur: sqlite3.Cursor) -> bool:
    """寫入語句：影響 ≥ 1 列。guard／require 也可以是 SELECT：有一列結果才算成立（rowcount 對 SELECT 恆為 -1）。"""
    if cur.description is not None:
        return cur.fetchone() is not None
    return cur.rowcount > 0


class _suppress:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return exc[0] is not None and issubclass(exc[0], Exception)


if __name__ == "__main__":                                       # python -m backend.store.db --decompress <db>
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--decompress":
        print(decompress_rows(sys.argv[2]))
    else:
        sys.exit("usage: python -m backend.store.db --decompress <db>")
