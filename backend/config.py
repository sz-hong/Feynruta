"""集中管理可調參數（specs/interfaces.md §2.1、§4.1）。"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field


@dataclass
class Settings:
    db_path: str = "feynruta.db"
    db_wal_max_mb: int = 64             # WAL 超過幾 MB 就在背景 checkpoint 後短暫停寫截斷（deployment.md「資料庫的耐久性」）
    packs_dir: str = "content/packs"
    auth_timeout_sec: float = 5
    grace_sec: float = 60
    discuss_sec: float = 60
    ai: str = "off"                      # "off" / "fake" / "claude"
    allow_pending_packs: bool = False    # W4-SEC-1：只有開發／測試島才載入 status: pending 的包（PM-3）
    ai_model: str = "claude-opus-5-5"
    # 防濫用（specs/deployment.md「資安」）：0 表示不限。這裡的預設是「不限」，給測試直接建 Settings 用；
    # 正式啟動走 get_settings()，套用 PRODUCTION_LIMITS，可用環境變數 FEYNRUTA_<名稱大寫> 覆寫。
    exp_private_calls_per_visit: int = 6   # SPEC-AI §8.6：每人每趟私人 AI 呼叫（含重試；目前只有 exp_recap）
    ai_per_user_hour: int = 0            # 每位玩家每小時最多觸發幾次 AI 呼叫，超過改用規則判定
    ai_global_hour: int = 0              # 整台伺服器每小時最多幾次 AI 呼叫
    login_per_min: int = 0               # 每個來源 IP 每分鐘最多登入幾次（不論成功失敗）
    login_fail_per_user: int = 0         # 每個帳號每 15 分鐘最多猜錯幾次密碼
    register_per_hour: int = 0           # 每個來源 IP 每小時最多註冊幾個帳號
    register_global_hour: int = 0        # 整台伺服器每小時最多註冊幾個帳號（IP 判斷不到時的保底）
    ws_msgs_per_sec: float = 0           # 每條連線每秒平均最多幾則訊息（短時間可到 2 倍）
    history_reads_per_min: int = 0       # 讀個人歷程的 GET（/me/*、replay）每位玩家每個路由每分鐘最多幾次；0 = 不限
    token_ttl_sec: float = 0             # 登入 token 的有效期限（秒）
    client_ip_header: str = ""           # 反向代理覆寫的來源 IP 標頭，例如 Render 用 True-Client-IP
    harbor_flush_sec: float = 0.1        # 港口合併廣播的間隔
    # ---- EAI（specs/expedition-sync.md §12）
    exp_ai_enabled: bool = False         # §5：開啟時 AUTH 的 RESULT 帶 features: ["exp_ai_v1"]
    # W4 P1-A 開關（§12），預設全關
    cross_pack_recall: bool = False      # 跨包回想：只讀來源包自己的 eai_v1.npc
    lab_roles: bool = False              # 實驗角色與 role_yield
    lab_continue_solo: bool = False      # 一人續做 continue_solo
    strategy_registry_enabled: bool = False   # 導演／學徒走策略登錄器
    port_cards: bool = False             # W5 G10：回港卡、登島目標與回顧（SYNC §12）
    boss_explain_modes: bool = False     # W5 G08：關主「講」回合的作答方式（SYNC §12）
    boss_phases: bool = False            # W5 G08：關主選題階段
    fog_followups: bool = False          # W5 G08：迷霧怪證據追問
    trial_teams_path: str = ""           # W5-7：試玩隊伍登錄表（protocol「固定分組」）；空字串＝沒有登錄表
    # §11.4：有設定才提供 GET /debug/stats（Bearer）。直接讀環境變數，測試與正式啟動都一樣
    report_queue_max: int = 1000         # SYNC §2.3：報告重試佇列上限，滿了丟最舊的
    session_actions_per_sec: int = 20    # SYNC §4.3：每位玩家每場次每秒的探險動作（最多累積同數）；0 表示不限
    lab_move_coalesce_ms: float = 100    # SYNC §4.3：同一位組員的 move 推送合併間隔；0 表示不合併
    stats_token: str = field(default_factory=lambda: os.environ.get("FEYNRUTA_STATS_TOKEN", ""))
    lab_predict_window_s: float = 30     # 多人組共用預測窗口（SPEC-EXP-LAB）
    lab_control_idle_s: float = 15       # 控制閒置多久可被接手
    lab_start_open_s: float = 15         # 第二位組員加入後多久任一在線組員可開始
    lab_departed_hold_s: float = 120     # 個人提前揭曉後全島貢獻的最長保留
    lab_noon_any_s: float = 45           # 進入 operate 多久後任一組員可直接轉到正午
    lab_group_max: int = 4               # 一組人數上限
    lab_evidence_tries: int = 2          # 挑證據次數
    lab_variant_max_per_island: int = 2  # 每島變式上限
    boss_invite_timeout_s: float = 30    # §9.3 關主邀請逾時
    boss_mode_timeout_s: float = 30      # W5 G08：多人房選擇作答方式的時限（每人各自；單人不限時）
    boss_mode_ready_grace_s: float = 5   # W5 G08：送出 mode_offer 後沒收到 ready 多久由 Server 起算
    boss_offline_wait_s: float = 10      # W6-2（SYNC §9.4.1）：每回合隊友合計最多再等離線者幾秒（>= 0）
    storage_retry_s: float = 1           # ADR-0001 §5.4：伺服器端轉移交易失敗後多久重試
    storage_retry_max: int = 30          # 最多重試次數；超過記 CRITICAL
    storage_min_free_mb: float = 100     # §2.5：低於此可用空間拒絕建立新組
    action_ledger_keep_h: float = 24     # §2.5：exp_lab_actions 在場次結束後保留
    evidence_keep_days: float = 365      # §2.5：結算證據保留（PM Q10 暫定上限）
    session_event_keep_days: float = 30  # §2.5：一般場次事件保留（PM Q10 暫定上限）
    evidence_max_rows: int = 250_000     # §2.5：證據列數上限
    maintenance_interval_s: float = 3600  # §2.5：清除與磁碟檢查的週期（每小時）
    ai_concurrency: int = 8              # §10：同時進行的 AI 呼叫
    ai_queue_max: int = 32               # §10：全站「進行中＋排隊」上限
    ai_room_pending_max: int = 8         # §10：每房「進行中＋排隊」上限
    ai_queue_wait_s: float = 3           # §10：玩家在等的請求排隊超過即走備案

    @property
    def lab_reconnect_grace_s(self) -> float:
        """斷線寬限，沿用 grace_sec（§12）。"""
        return self.grace_sec


PRODUCTION_LIMITS = {
    "ai_per_user_hour": 200,
    "ai_global_hour": 3000,
    "login_per_min": 30,
    "login_fail_per_user": 8,
    "register_per_hour": 10,
    "register_global_hour": 200,
    "ws_msgs_per_sec": 30,
    "token_ttl_sec": 7 * 24 * 3600,
    "history_reads_per_min": 30,        # Client 每次回港口、進圖書塔各讀一次；正常使用遠低於此
}


def get_settings() -> Settings:
    s = Settings(**PRODUCTION_LIMITS)
    s.db_path = os.environ.get("FEYNRUTA_DB_PATH", s.db_path)
    s.db_wal_max_mb = max(1, int(os.environ.get("FEYNRUTA_DB_WAL_MAX_MB", s.db_wal_max_mb)))
    s.packs_dir = os.environ.get("FEYNRUTA_PACKS_DIR", s.packs_dir)
    s.ai = os.environ.get("FEYNRUTA_AI") or ("claude" if os.environ.get("ANTHROPIC_API_KEY") else "off")
    s.ai_model = os.environ.get("FEYNRUTA_AI_MODEL", s.ai_model)
    for name in ("exp_private_calls_per_visit", "history_reads_per_min", "ai_per_user_hour", "ai_global_hour", "login_per_min", "login_fail_per_user",
                 "register_per_hour", "register_global_hour"):
        if os.environ.get("FEYNRUTA_" + name.upper()):
            setattr(s, name, int(os.environ["FEYNRUTA_" + name.upper()]))
    for name in ("ws_msgs_per_sec", "token_ttl_sec", "harbor_flush_sec"):
        if os.environ.get("FEYNRUTA_" + name.upper()):
            setattr(s, name, float(os.environ["FEYNRUTA_" + name.upper()]))
    s.client_ip_header = os.environ.get("FEYNRUTA_CLIENT_IP_HEADER", s.client_ip_header)
    for name in ("lab_group_max", "lab_evidence_tries", "lab_variant_max_per_island", "storage_retry_max",
                 "report_queue_max", "session_actions_per_sec",
                 "evidence_max_rows", "ai_concurrency", "ai_queue_max", "ai_room_pending_max"):
        if os.environ.get("FEYNRUTA_" + name.upper()):
            setattr(s, name, int(os.environ["FEYNRUTA_" + name.upper()]))
    for name in ("grace_sec", "lab_predict_window_s", "lab_control_idle_s", "lab_start_open_s", "lab_departed_hold_s",
                 "lab_noon_any_s", "boss_invite_timeout_s", "boss_mode_timeout_s", "boss_mode_ready_grace_s", "boss_offline_wait_s", "storage_retry_s", "storage_min_free_mb",
                 "action_ledger_keep_h", "evidence_keep_days", "session_event_keep_days", "maintenance_interval_s",
                 "ai_queue_wait_s", "lab_move_coalesce_ms"):
        if os.environ.get("FEYNRUTA_" + name.upper()):
            setattr(s, name, float(os.environ["FEYNRUTA_" + name.upper()]))
    if not s.boss_offline_wait_s >= 0:                   # W6-2：負數或 NaN 不接受
        raise ValueError("FEYNRUTA_BOSS_OFFLINE_WAIT_S must be >= 0")
    if os.environ.get("FEYNRUTA_TRIAL_TEAMS_PATH"):
        s.trial_teams_path = os.environ["FEYNRUTA_TRIAL_TEAMS_PATH"]
    for name in ("exp_ai_enabled", "cross_pack_recall", "lab_roles", "lab_continue_solo", "strategy_registry_enabled",
                 "port_cards", "allow_pending_packs", "boss_explain_modes", "boss_phases", "fog_followups"):
        setattr(s, name, os.environ.get("FEYNRUTA_" + name.upper(), "").strip().lower() in ("1", "true", "yes", "on"))
    return s


# ---------------------------------------------------------------- W5-7：試玩隊伍登錄表（protocol「固定分組」）

_TEAM_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
TRIAL_TEAM_MAX = 4


@dataclass(frozen=True)
class TrialTeam:
    team_key: str
    dialogue_arm: str                    # "ai" | "template"
    team_size: int


def load_trial_teams(path: str) -> dict[str, TrialTeam]:
    """讀登錄表 → {username: TrialTeam}。空字串 → {}（沒有登錄表）。格式不對一律 ValueError（Hub 不啟動）。"""
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"trial teams file unreadable: {type(exc).__name__}") from None
    if not isinstance(data, dict) or set(data) != {"teams"} or not isinstance(data["teams"], list):
        raise ValueError("trial teams file must be {\"teams\": [...]}")
    out: dict[str, TrialTeam] = {}
    keys: set[str] = set()
    for t in data["teams"]:
        if not isinstance(t, dict) or set(t) != {"team_key", "members", "dialogue_arm"}:
            raise ValueError("each team is exactly {team_key, members, dialogue_arm}")
        key, members, arm = t["team_key"], t["members"], t["dialogue_arm"]
        if not isinstance(key, str) or not _TEAM_KEY.match(key) or key in keys:
            raise ValueError(f"bad or repeated team_key {key!r}")
        if arm not in ("ai", "template"):
            raise ValueError(f"team {key}: dialogue_arm must be 'ai' or 'template'")
        if not isinstance(members, list) or not 1 <= len(members) <= TRIAL_TEAM_MAX or \
                not all(isinstance(m, str) and m for m in members) or len(set(members)) != len(members):
            raise ValueError(f"team {key}: members must be 1-{TRIAL_TEAM_MAX} distinct usernames")
        keys.add(key)
        team = TrialTeam(key, arm, len(members))
        for m in members:
            if m in out:
                raise ValueError(f"{m!r} is registered in two teams")
            out[m] = team
    return out
