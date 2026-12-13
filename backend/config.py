"""集中管理可調參數（specs/interfaces.md §2.1、§4.1）。"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    db_path: str = "feynruta.db"
    packs_dir: str = "content/packs"
    auth_timeout_sec: float = 5
    grace_sec: float = 60
    discuss_sec: float = 60
    ai: str = "off"                      # "off" / "fake" / "claude"
    ai_model: str = "claude-opus-5-5"
    # 防濫用（specs/deployment.md「資安」）：0 表示不限。這裡的預設是「不限」，給測試直接建 Settings 用；
    # 正式啟動走 get_settings()，套用 PRODUCTION_LIMITS，可用環境變數 FEYNRUTA_<名稱大寫> 覆寫。
    ai_per_user_hour: int = 0            # 每位玩家每小時最多觸發幾次 AI 呼叫，超過改用規則判定
    ai_global_hour: int = 0              # 整台伺服器每小時最多幾次 AI 呼叫
    login_per_min: int = 0               # 每個來源 IP 每分鐘最多登入幾次（不論成功失敗）
    login_fail_per_user: int = 0         # 每個帳號每 15 分鐘最多猜錯幾次密碼
    register_per_hour: int = 0           # 每個來源 IP 每小時最多註冊幾個帳號
    register_global_hour: int = 0        # 整台伺服器每小時最多註冊幾個帳號（IP 判斷不到時的保底）
    ws_msgs_per_sec: float = 0           # 每條連線每秒平均最多幾則訊息（短時間可到 2 倍）
    token_ttl_sec: float = 0             # 登入 token 的有效期限（秒）
    client_ip_header: str = ""           # 反向代理覆寫的來源 IP 標頭，例如 Render 用 True-Client-IP
    harbor_flush_sec: float = 0.1        # 港口合併廣播的間隔


PRODUCTION_LIMITS = {
    "ai_per_user_hour": 200,
    "ai_global_hour": 3000,
    "login_per_min": 30,
    "login_fail_per_user": 8,
    "register_per_hour": 10,
    "register_global_hour": 200,
    "ws_msgs_per_sec": 30,
    "token_ttl_sec": 7 * 24 * 3600,
}


def get_settings() -> Settings:
    s = Settings(**PRODUCTION_LIMITS)
    s.db_path = os.environ.get("FEYNRUTA_DB_PATH", s.db_path)
    s.packs_dir = os.environ.get("FEYNRUTA_PACKS_DIR", s.packs_dir)
    s.ai = os.environ.get("FEYNRUTA_AI") or ("claude" if os.environ.get("ANTHROPIC_API_KEY") else "off")
    s.ai_model = os.environ.get("FEYNRUTA_AI_MODEL", s.ai_model)
    for name in ("ai_per_user_hour", "ai_global_hour", "login_per_min", "login_fail_per_user",
                 "register_per_hour", "register_global_hour"):
        if os.environ.get("FEYNRUTA_" + name.upper()):
            setattr(s, name, int(os.environ["FEYNRUTA_" + name.upper()]))
    for name in ("ws_msgs_per_sec", "token_ttl_sec", "harbor_flush_sec"):
        if os.environ.get("FEYNRUTA_" + name.upper()):
            setattr(s, name, float(os.environ["FEYNRUTA_" + name.upper()]))
    s.client_ip_header = os.environ.get("FEYNRUTA_CLIENT_IP_HEADER", s.client_ip_header)
    return s
