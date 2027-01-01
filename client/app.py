"""主視窗（課程 Client 1）：全視窗 3D 遊戲畫面 + Python 的連線、狀態與合法性檢查。

畫面在 client/web/index.html（Three.js），經 QWebChannel 物件 `game`（client/bridge.py）呼叫這裡；
這裡是唯一和 Server 溝通的地方（interfaces §3.3）。
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QLabel, QMainWindow, QStackedWidget

from client.bridge import GameBridge
from client.net.rest import DEFAULT_SERVER, RestClient
from client.net.ws import WsClient
from client.rules.lab import (sanitize_director, sanitize_draft, sanitize_effects, sanitize_guide, sanitize_idle_landmark, sanitize_lab, sanitize_pick_reason,
                              sanitize_private, sanitize_scene, sanitize_talk, sanitize_world_encounters)
from client.rules.port import (PORT_CARD, PORT_CHOICE, RECAP_AI, TEACH_CHECK, sanitize_exp_recap, sanitize_landing_goal, sanitize_port_card, sanitize_recap,
                               sanitize_teach_check, validate_port_choice, validate_teach_check)
from client.rules import boss as boss_rules
from client.rules.validate import validate, validate_expedition, validate_naval
from client.state.game_state import GameState
from client.ui.common import error_text
from shared.protocol import CLIENT_PAYLOADS

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_HTML = WEB_DIR / "index.html"
SCREENS = ("login", "lobby", "room", "game", "learning", "explore", "naval")
EXP_ACTIONS = {"EXP_INTERACT", "EXP_ANSWER", "EXP_TALK", "EXP_LEAVE_ENCOUNTER", "EXP_USE_ITEM",
               "EXP_PEER_INVITE", "EXP_PEER_REPLY", "EXP_PEER_ASK", "EXP_PEER_ANSWER", "EXP_PEER_GRADE", "EXP_PEER_CANCEL", "EXP_LOG", "EXP_CHAT",
               "EXP_RALLY_START", "EXP_JIGSAW_PLACE", "EXP_JIGSAW_AGREE",
               "EXP_LAB", "EXP_RALLY_SKIP",
               "EXP_GUIDE", "EXP_IDLE",                # W4 P1-A：學徒、閒置指路
               TEACH_CHECK,                            # W5-4：登島目標是學徒檢查時的一步（房內）
               "EXP_BOSS_MODE"}                        # W5 G08：關主「講」回合的作答方式
EXP_AI_FEATURE = "exp_ai_v1"                         # SPEC-EXP-SYNC §5
POS_BATCH_FEATURE = "pos_batch_v1"                   # SPEC-PROTO 啟用與版本協商（W5m）
LAB_STORAGE_TRIES = 3                                # SPEC-UI §7.1：STORAGE_RETRY 3 次仍失敗才顯示
UNAVAILABLE_TEXT = "這個功能還沒開放。"                         # W5：shared 尚未收錄的暫定訊息
RATE_SLOW_TEXT = "動作有點太快了，等一下再試一次。"            # RATE_LIMITED 的溫和提示（與 lab.js SLOW_TEXT 相同）
LAB_TEXT = {
    "STORAGE_RETRY": "存檔忙碌，請再試一次",
    "BUSY_GROUP": "這組已經開始或已滿，可以選「自己試」。",
    "BUSY_KNOCKED": "先離開這位村民，才能接新的委託",
    "DOWNGRADED": "這個主題包沒有實驗委託，這座島照一般探險進行。",
}
NAVAL_ACTIONS = {"SEA_HELM", "SEA_DRAW", "SEA_ANSWER", "SEA_CANCEL"}
NAVAL_ERRORS = {"BUSY": "現在不能拿題目：正在作答、裝填中，或砲彈已經裝好了。", "WRONG_STEP": "這一題已經結束了。"}

try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEBENGINE = True
except ImportError:  # pragma: no cover - 依安裝環境
    WEBENGINE = False


class MainWindow(QMainWindow):
    voice_pack = None                              # PM-15：FEYNRUTA_VOICE 開著才有（PackController）

    def __init__(self, server: str = DEFAULT_SERVER, load_page: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("拱心群島 Feynruta")
        self.resize(1280, 800)
        self.server = server
        self.state = GameState()
        self.rest = RestClient(server, self)
        self.ws = WsClient(self)
        self.packs: list[dict] = []
        self.screen = "login"
        self.conn = "disconnected"
        self.bridge = GameBridge(self)
        self.view = None
        self.page_guard = None
        self.stack = None
        self.crash_label = None
        if load_page and WEBENGINE and INDEX_HTML.exists():
            self.view = QWebEngineView(self)
            s = self.view.settings()
            s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            self.channel = QWebChannel(self.view.page())
            self.channel.registerObject("game", self.bridge)
            self.view.page().setWebChannel(self.channel)
            url = QUrl.fromLocalFile(str(INDEX_HTML))
            url.setQuery("server=" + server)
            self.view.setUrl(url)
            from client.page_guard import CRASH_TEXT, PageGuard   # ADR-0002 §5.1：拿掉 Web Speech、拒絕網頁收音、renderer 當掉時重載
            self.crash_label = QLabel(CRASH_TEXT)
            self.crash_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.crash_label.setWordWrap(True)
            self.stack = QStackedWidget(self)
            self.stack.addWidget(self.view)
            self.stack.addWidget(self.crash_label)
            self.page_guard = PageGuard(self.view, lambda: self.stack.setCurrentWidget(self.crash_label))
            self.setCentralWidget(self.stack)
        else:
            self.setCentralWidget(QLabel("此電腦無法顯示 3D 遊戲畫面（需要 QtWebEngine）。"))
        self.exp: dict = {}                     # 島嶼探險：最近一次的 EXP_WORLD／EXP_STATE（畫面重新載入時重送）
        self._recap_visit: Optional[str] = None  # W5-16：這一次登島已轉過的 AI 回顧（一趟只轉第一則）
        self.features: list[str] = []            # AUTH 回覆的 features（SPEC-EXP-SYNC §5）
        # W5q（protocol「啟用與版本協商」）：重連回島後重新宣告 pos_batch_v1，並丟掉 Server 重送的那一輪快照
        self._exp_code: Optional[str] = None    # 目前這座探險島的代號（CREATE_ROOM／JOIN_ROOM 的 RESULT）
        self._redeclare: Optional[str] = None   # None／armed（等登入後第一則 EXP_WORLD）／sent／drop_world／drop_rest／drop_battle
        self._redeclare_ok = 0
        self._battle_eid: Optional[str] = None  # 本人進行中的關主回合（最近一則沒結束的 EXP_BATTLE）
        self._session_gen = 0                   # W6-Q2：場次被 Server 收掉時加一；之前送出的動作晚到的回覆一律不處理
        self._lab_inflight: dict[str, dict] = {}  # 已送出、還沒回覆的 EXP_LAB（action_id → payload；SPEC-EXP-SYNC §1）
        self.port_card: Optional[dict] = None   # W5-1：港口裡眼前的回港卡（重新載入時重送）
        self._port_done: set[str] = set()        # 已選過（接受／先不要）的 card_id：之後的補送不再出現
        self.naval: dict = {}                   # 海上砲戰：最近一次的 SEA_START／SEA_END（畫面重新載入時重送）
        self.clock = time.monotonic
        # W5 G08：本人目前關主回合的作答方式（mode_offer／my_mode／題面／未作答）＋收到的時刻；畫面重新載入時重送，倒數只往下走
        self.boss: Optional[dict] = None
        from client.voice.controller import VoiceController, default_speaker_factory, default_voice_pack
        # G11（ADR-0002、PM-15）：預設全關（FEYNRUTA_VOICE）；開著時才有語音套件與轉寫器，沒裝套件時按鈕不出現、一切照舊
        pack, stt = default_voice_pack()
        self.voice = VoiceController(self, transcriber=stt, speaker_factory=default_speaker_factory() if self.view is not None else None)
        self.voice_pack = None
        if pack is not None:
            from client.voice.pack_ctl import PackController
            self.voice_pack = PackController(pack, self.bridge.emit_event, self.voice.pack_changed, stt=stt, parent=self)
        if self.page_guard is not None:
            self.page_guard.renderer_lost.connect(lambda: self.voice.on_renderer_lost())
        self.ws.message.connect(self._on_message)
        self.ws.status_changed.connect(self._on_status)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self.page_guard is not None:
            self.page_guard.closing = True             # 關視窗時 renderer 結束不算當掉
        self.voice.shutdown()                          # 程式結束：麥克風釋放、朗讀停止
        if self.voice_pack is not None:
            self.voice_pack.pause()                    # 安裝到一半：停下、保留已下載的部分（下次續傳）；玩家按「取消」才清掉
        super().closeEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt)
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            self.voice.cancel("blur")                  # 視窗失焦：收音中等同取消，預覽保留
        super().changeEvent(event)

    # ------------------------------------------------------------------ 推送給 3D 畫面

    def set_screen(self, name: str) -> None:
        assert name in SCREENS, name
        if name != "explore":
            self.voice.cancel("leave")                 # 離開島嶼（離房、被踢、結束）：麥克風釋放、預覽丟棄
            self._redeclare = None                      # W5q：不在島上就不補宣告、也不丟快照
        self.screen = name
        self.push_state({"screen"})
        if name == "explore":
            self.voice.push()
        if name == "lobby" and self.voice_pack is not None:
            self.voice_pack.push()

    def push_state(self, changed: set[str]) -> None:
        self.bridge.emit_event("state", screen=self.screen, changed=sorted(changed), conn=self.conn,
                               server=self.rest.base_url, state=self.state.to_dict())

    def push_all(self) -> None:
        self.push_state({"screen", "all"})
        if self.packs:
            self.bridge.emit_event("packs", packs=self.packs)
        if self.screen == "explore":
            for t in ("EXP_WORLD", "EXP_SCENE", "EXP_LAB", "EXP_STATE", "EXP_GUIDE"):   # SPEC-EXP-SYNC §6.1 順序（W4 加 GUIDE）
                if t in self.exp:
                    self.bridge.emit_event("exp", type=t, payload=self.exp[t])
            if self.boss is not None and self.boss.get("owner") and "EXP_WORLD" in self.exp:
                self.bridge.emit_event("exp", type="EXP_BATTLE", payload=self._boss_snapshot())
            self.voice.push()                          # G11：語音只在島上（講解）
        if self.voice_pack is not None and self.screen == "lobby":
            self.voice_pack.push()                     # PM-15：港口的「語音套件」入口（只有 FEYNRUTA_VOICE 開著）
        if self.screen == "lobby" and self.port_card:
            self.bridge.emit_event("port", card=self.port_card)
        if self.screen == "naval":
            for t in ("SEA_START", "SEA_END"):
                if t in self.naval:
                    self.bridge.emit_event("naval", type=t, payload=self.naval[t])

    def toast(self, text: str, level: str = "info") -> None:
        self.bridge.emit_event("toast", text=text, level=level)

    def notice(self, title: str, text: str) -> None:
        self.bridge.emit_event("notice", title=title, text=text)

    # ------------------------------------------------------------------ 帳號

    def _set_server(self, server: str) -> None:
        if server:
            self.rest.base_url = server.rstrip("/")

    def _register(self, server: str, username: str, password: str) -> None:
        self._set_server(server)

        def done(status: int, payload: Any) -> None:
            if status == 201:
                self.toast("註冊成功，請登入。")
                self.bridge.emit_event("reply", action="REGISTER", ok=True, payload={})
            else:
                self.toast(error_text(payload.get("code", "NETWORK_ERROR")), "error")
                self.bridge.emit_event("reply", action="REGISTER", ok=False, payload={})

        self.rest.register(username, password, done)

    def _login(self, server: str, username: str, password: str) -> None:
        self._set_server(server)

        def done(status: int, payload: Any) -> None:
            if status != 200:
                self.toast(error_text(payload.get("code", "NETWORK_ERROR")), "error")
                self.bridge.emit_event("reply", action="LOGIN", ok=False, payload={})
                return
            self.state.reset()
            self.state.user = username
            self.state.connected = False
            self.ws.open(self.rest.ws_url, payload["token"])
            self.rest.packs(self._on_packs)
            self.set_screen("lobby")
            self._refresh_rooms()

        self.rest.login(username, password, done)

    def _on_packs(self, status: int, payload: Any) -> None:
        self.packs = payload if status == 200 and isinstance(payload, list) else []
        self.bridge.emit_event("packs", packs=self.packs)

    def _logout(self) -> None:
        self.ws.close()
        self.rest.logout(lambda *_: None)
        self.state.reset()
        self.state.user = None
        self.port_card, self._port_done = None, set()
        self.set_screen("login")

    # ------------------------------------------------------------------ 大廳

    def _refresh_rooms(self) -> None:
        if not self.state.connected:
            return
        def done(m: dict) -> None:
            if m["type"] == "RESULT":
                self.rooms = m["payload"].get("rooms", [])
                self.bridge.emit_event("rooms", rooms=self.rooms)
        self.ws.send("LIST_ROOMS", {}, done)

    def create_room(self, payload: dict) -> None:
        """等人的多人場次：真假大考驗（fib，1–3 個概念）、海上砲戰（naval，每隊 1–3 人）。島嶼探險用 start_expedition。"""
        if payload.get("mode") == "naval":
            if not payload.get("pack_id"):
                self.toast("請先選一個主題包。", "error")
                return
            cids = [c for c in (payload.get("concept_ids") or []) if isinstance(c, str)][:3]
            size = payload.get("team_size")
            size = size if isinstance(size, int) and not isinstance(size, bool) and 1 <= size <= 3 else 3
            self.ws.send("CREATE_ROOM", {"mode": "naval", "pack_id": payload["pack_id"], "concept_ids": cids,
                                         "team_size": size}, self._lobby_reply)
            return
        payload = {k: v for k, v in payload.items() if k in ("pack_id", "concept_ids", "team_size", "ai_fill")}
        payload["mode"] = "fib"
        if not isinstance(payload.get("ai_fill", True), bool):
            payload.pop("ai_fill")                 # 預設空位由 AI 船長補上
        n = len(payload.get("concept_ids") or [])
        if not 1 <= n <= 3:
            self.toast("吹牛大會請選 1 到 3 個概念當話題。", "error")
            return
        self.ws.send("CREATE_ROOM", payload, self._lobby_reply)

    def start_single(self, payload: dict) -> None:
        """單人模式：每日一橋（daily），建立後立即開始（interfaces §6.9）。抓冒牌句已移除。"""
        mode = payload.get("mode")
        if mode != "daily":
            self.toast("沒有這個模式。", "error")
            return
        payload = {**payload, "team_size": 1, "mode": mode}

        def reply(msg: dict) -> None:
            if msg["type"] == "ERROR":
                self.toast(error_text(msg["payload"]["code"]), "error")
                self.set_screen("lobby")
        self.ws.send("CREATE_ROOM", payload, reply)

    def start_expedition(self, payload: dict) -> None:
        """島嶼探險（specs/expedition.md §2）：建立後立即登島；畫面在收到 EXP_WORLD 時切換。

        `fresh: true` 開新的一局（清除這個主題包的存檔）；有 `code` 時是登上別人的探險島。"""
        fresh = payload.get("fresh") is True
        if isinstance(payload.get("code"), str) and payload["code"]:
            self.ws.send("JOIN_ROOM", self._declare({"code": payload["code"], "team": "A", "fresh": fresh}), self._exp_reply)
            return
        try:
            size = max(1, min(4, int(payload.get("team_size", 1))))
        except (TypeError, ValueError):
            size = 1
        if not payload.get("pack_id"):
            self.toast("請先選一個主題包。", "error")
            return
        self.ws.send("CREATE_ROOM", self._declare({"mode": "expedition", "pack_id": payload["pack_id"], "team_size": size,
                                                   "fresh": fresh}), self._exp_reply)

    def _declare(self, payload: dict) -> dict:
        """SPEC-EXP-SYNC §5：只有 AUTH 回覆帶 exp_ai_v1 時，探險的 CREATE_ROOM／JOIN_ROOM 才宣告能力。"""
        self._redeclare = None                           # W5q：自己送了入房，就不再補宣告
        if EXP_AI_FEATURE in self.features:
            payload["exp_ai_v1"] = True
        if POS_BATCH_FEATURE in self.features:           # W5m：其他人的移動改收 EXP_PLAYERS_BATCH（explore.js 兩種都處理）
            payload["pos_batch_v1"] = True
        return payload

    def _exp_reply(self, msg: dict) -> None:
        if msg["type"] == "RESULT":                      # W5q：記下島的代號（重連後重新宣告用）
            p = msg.get("payload") or {}
            code = p.get("code") if isinstance(p.get("code"), str) else (p.get("room") or {}).get("code")
            if isinstance(code, str) and code:
                self._exp_code = code
        if msg["type"] == "ERROR":
            self.toast(error_text(msg["payload"]["code"]), "error")
        elif (msg.get("payload") or {}).get("exp_ai") == 0 and EXP_AI_FEATURE in self.features:
            self.toast(LAB_TEXT["DOWNGRADED"])           # SPEC-EXP-SYNC §5：降為一般房

    # ------------------------------------------------------------------ W5q：重連回島後重新宣告
    def _redeclare_send(self) -> None:
        """登入後第一則 EXP_WORLD（Server 把人放回原島）之後：對原島再送一次 JOIN_ROOM，不帶 fresh。"""
        self._redeclare = "sent"
        payload = {"code": self._exp_code, "team": "A"}
        if EXP_AI_FEATURE in self.features:
            payload["exp_ai_v1"] = True
        payload["pos_batch_v1"] = True

        def reply(msg: dict) -> None:
            if self._redeclare != "sent":
                return                                   # 之後又斷線重連了：這一則已經過時
            if msg["type"] == "RESULT":
                self._redeclare = "drop_world"           # 接著來的那一輪快照丟掉
                self._redeclare_ok += 1
            else:
                self._redeclare = None                   # 失敗：不提示，留在島上照舊收逐則位置
        self.ws.send("JOIN_ROOM", payload, reply)

    def _redeclare_drop(self, t: str, payload: dict) -> bool:
        """Server 對已在房內的 JOIN_ROOM 只對本人重送 EXP_WORLD → EXP_LAB → EXP_STATE（→ 進行中關主回合的 EXP_BATTLE）。
        登入時那一輪已經套用過、之後的回覆與推送也已到達，所以這一輪整個丟掉；中間夾著的其他訊息照常。"""
        st = self._redeclare
        if st == "drop_world" and t == "EXP_WORLD":
            self._redeclare = "drop_rest"
            return True
        if st == "drop_rest" and t == "EXP_LAB":
            return True
        if st == "drop_rest" and t == "EXP_STATE":
            self._redeclare = "drop_battle" if self._battle_eid is not None else None
            return True
        if st == "drop_battle":
            self._redeclare = None
            # 只有緊接著、同一場、帶遭遇資料（boss_on_reconnect 的副本）的那一則；回合結算的推送不帶 encounter
            return t == "EXP_BATTLE" and payload.get("encounter_id") == self._battle_eid and "encounter" in payload
        return False

    def _track_battle(self, t: str, payload: dict) -> None:
        """記下本人是否有進行中的關主回合（Server 重送快照時才會多送那一則 EXP_BATTLE）。"""
        if t == "EXP_WORLD":
            self._battle_eid = None
            return
        inner = payload.get("result") if t == "EXP_RESULT" and isinstance(payload.get("result"), dict) else payload
        battle = inner.get("battle") if isinstance(inner, dict) else None
        if not isinstance(battle, dict):
            return
        if battle.get("won") or battle.get("retreat"):
            self._battle_eid = None
        elif t == "EXP_BATTLE" and isinstance(inner.get("encounter_id"), str):
            self._battle_eid = inner["encounter_id"]

    def _join_room(self, code: str, team: str) -> None:
        room = next((r for r in getattr(self, "rooms", []) if r.get("code") == code), None)
        if room is not None and room.get("mode") == "expedition":
            self.ws.send("JOIN_ROOM", self._declare({"code": code, "team": "A"}), self._exp_reply)
            return
        if room is not None and room.get("mode") == "fib":
            self._fib_join(code, team, retried=False)
            return
        self.ws.send("JOIN_ROOM", {"code": code, "team": team}, self._lobby_reply)

    def _fib_join(self, code: str, team: str, retried: bool) -> None:
        """吹牛大會不分隊，但 Server 用 A／B 兩格記人數：猜的那格滿了就自動改坐另一格（uxredesign R9）。"""
        def reply(msg: dict) -> None:
            if msg["type"] == "ERROR" and msg["payload"].get("code") == "TEAM_FULL":
                if not retried:
                    self._fib_join(code, "B" if team == "A" else "A", retried=True)
                else:
                    self.toast("酒館已經坐滿了，換一間或自己開一桌。", "error")
                return
            self._lobby_reply(msg)
        self.ws.send("JOIN_ROOM", {"code": code, "team": team}, reply)

    def _lobby_reply(self, msg: dict) -> None:
        if msg["type"] == "ERROR":
            self.toast(error_text(msg["payload"]["code"]), "error")
        elif ((msg.get("payload") or {}).get("room") or {}).get("mode") == "expedition":
            pass                         # 以代號登上探險島：等 EXP_WORLD 再切畫面
        elif self.state.step is None and self.screen != "room":
            self.set_screen("room")

    def _leave_room(self) -> None:
        self._clear_session()
        self.ws.send("LEAVE_ROOM", {})
        self._to_harbor()

    def _clear_session(self) -> None:
        """離開場次時的本機清理（自己離開、或 Server 已經沒有這個場次，W6-Q2）。"""
        self._session_gen += 1
        self.voice.cancel("leave")
        self._exp_code, self._redeclare, self._battle_eid = None, None, None
        self.exp = {}
        self.boss = None
        self._recap_visit = None
        self._lab_inflight = {}
        self.naval = {}

    def _to_harbor(self) -> None:
        user = self.state.user
        self.state.reset()
        self.state.user = user
        self.state.left_room = True
        self.set_screen("lobby")
        self._refresh_rooms()

    SESSION_SCREENS = ("explore", "naval", "game", "room")
    GONE_TEXT = "伺服器重新啟動過，或你離線太久，已經離開原本的場次。"
    GONE_ISLE_TEXT = "進度已存檔，再出航就能繼續；如果剛才正在打關主，選「繼續上次進度」會接回那一場。"

    def _session_gone(self) -> None:
        """W6-Q2（client-ui §7.3）：重連的 AUTH 說 in_session: false，畫面卻還在場次 → 清乾淨（不送 LEAVE_ROOM）、回港口、通知一次。"""
        isle = self.screen == "explore"
        connected = self.state.connected
        self._clear_session()
        self._to_harbor()
        self.state.connected = connected
        self.harbor_enter()                      # 港口裡的船重新出現（status connected 時畫面還不在大廳）
        self.notice("已離開場次", self.GONE_TEXT + (self.GONE_ISLE_TEXT if isle else ""))

    # ------------------------------------------------------------------ 學習歷程（M3）

    def refresh_learning(self) -> None:
        def cb(key: str):
            def done(status: int, payload: Any) -> None:
                if status == 200:
                    self.bridge.emit_event("learning", **{key: payload})
            return done
        self.rest.history(cb("history"))
        self.rest.profile(cb("profile"))
        self.rest.review(cb("review"))

    def _replay(self, session_id: int) -> None:
        def done(status: int, payload: Any) -> None:
            if status == 200:
                self.bridge.emit_event("replay", data=payload)
            elif payload.get("code") == "RATE_LIMITED":     # 每人每分鐘的讀取上限：溫和提示（同島上的 RATE_LIMITED）
                self.toast(RATE_SLOW_TEXT, "info")
            else:
                self.toast(error_text(payload.get("code", "NETWORK_ERROR")), "error")
        self.rest.replay(session_id, done)

    # ------------------------------------------------------------------ 遊戲

    def send(self, action: str, payload: dict) -> Optional[str]:
        """先做合法性檢查（課程 Client 4），合法才送出；回傳 None 或白話錯誤訊息。"""
        if action == PORT_CHOICE:                       # W5-2：港口裡的回港卡（不在島上）
            return self._port_send(payload)
        if action == "EXP_LEAVE_ENCOUNTER":
            self.voice.cancel("leave")                 # 離開遭遇：麥克風釋放、預覽丟棄
            self.boss = None
        if action in EXP_ACTIONS:
            return self._exp_send(action, payload)
        if action in NAVAL_ACTIONS:
            return self._naval_send(action, payload)
        problem = validate(action, payload, self.state.to_validation_context())
        if problem:
            return error_text(problem)

        gen = self._session_gen

        def reply(msg: dict) -> None:
            if gen != self._session_gen:
                return                                   # W6-Q2：場次已經沒了，晚到的回覆不改畫面、不提示
            ok = msg["type"] == "RESULT"
            if not ok:
                self.toast(error_text(msg["payload"]["code"]), "error")
            self.bridge.emit_event("reply", action=action, ok=ok, payload=msg.get("payload") or {})

        self.ws.send(action, payload, reply)
        return None

    # ------------------------------------------------------------------ 島嶼探險（specs/expedition.md §11）

    def _exp_send(self, action: str, payload: dict, tries: int = 1) -> Optional[str]:
        problem = validate_expedition(action, payload, bool(self.exp))
        if problem:
            return problem
        if action == TEACH_CHECK:                         # W5-4：動作要是目前畫面提供的
            problem = validate_teach_check(payload, self.exp.get(TEACH_CHECK))
            if problem:
                return problem
        if action == "EXP_BOSS_MODE":                     # W5 G08：只送目前畫面提供的方式
            own = (self.boss or {}).get("owner") or {}
            problem = boss_rules.validate_boss_mode(payload, own.get("mode_offer"), (self.boss or {}).get("encounter_id"))
            if problem:
                return problem
        if action == "EXP_ANSWER":
            q = ((self.boss or {}).get("owner") or {}).get("next_question")
            if isinstance(q, dict) and q.get("mode") == "compose" and payload.get("encounter_id") == self.boss["encounter_id"]:
                problem = boss_rules.validate_compose(payload.get("answer"), q)
                if problem:
                    return problem
        if action not in CLIENT_PAYLOADS:                 # shared 沒有這個訊息就不送
            return UNAVAILABLE_TEXT
        lab_action = action == "EXP_LAB"
        if lab_action:
            self._lab_inflight[payload["action_id"]] = payload

        gen = self._session_gen

        def reply(msg: dict) -> None:
            if gen != self._session_gen:
                return                                   # W6-Q2：場次已經沒了，晚到的回覆不改畫面、不提示、不重送
            ok = msg["type"] == "RESULT"
            p = msg.get("payload") or {}
            if lab_action and self._lab_inflight.get(payload["action_id"]) is payload:
                del self._lab_inflight[payload["action_id"]]
            if not ok:
                code = p.get("code", "INVALID_MESSAGE")
                if code == "STORAGE_RETRY" and (lab_action or action == "EXP_ANSWER") and tries < LAB_STORAGE_TRIES:
                    self._exp_send(action, payload, tries + 1)      # 同一 action_id（交答：同一份答案）重送（ADR-0001 §5.4、W6-1）
                    return
                if action == "EXP_ANSWER" and code == "ALREADY_SUBMITTED":
                    # W6-1：交答已經寫入（例如重送前 Server 補寫了上一次）＝已收下；畫面由剛到的本人 EXP_BATTLE 決定，不報錯
                    self.bridge.emit_event("reply", action=action, ok=False, payload={"code": code, "accepted": True})
                    return
                text = self._exp_error_text(action, payload, code)
                if action == "EXP_BOSS_MODE" and code in ("ALREADY_SUBMITTED", "WRONG_STEP"):
                    text, code = boss_rules.SETTLED_TEXT, "RATE_LIMITED"     # 截止、已選：中性說明（G.1），不是錯誤
                    if payload.get("mode") == "ready":
                        text = ""                                  # 審查第 7 項：自動送的 ready 被拒不是玩家的動作，不提示
                if text:
                    self.toast(text, "info" if code == "RATE_LIMITED" else "error")
            else:
                self._cache_lab_reply(p)
                if action in ("EXP_BOSS_MODE", "EXP_INTERACT", "EXP_RALLY_START", "EXP_ANSWER"):
                    p = self._boss_take(action, p, payload.get("encounter_id"))
                if action == "EXP_GUIDE":                  # W4：RESULT {guide}；只有這個回覆的 guide 是學徒快照
                    p["guide"] = sanitize_guide(p.get("guide"))
                    if p["guide"] is not None:
                        self.exp["EXP_GUIDE"] = p["guide"]
                elif action == "EXP_IDLE":                 # W4：RESULT {landmark}；只留 IdleLandmark 欄位
                    p = {"landmark": sanitize_idle_landmark(p.get("landmark"))}
                elif action == TEACH_CHECK:                # W5-4：RESULT {teach_check: view | null}；null＝沒有可檢查的，不開面板
                    p = {"teach_check": sanitize_teach_check(p.get("teach_check"))}
                    if p["teach_check"] is None:
                        self.exp.pop(TEACH_CHECK, None)
                    else:
                        self.exp[TEACH_CHECK] = p["teach_check"]
                elif action == "EXP_LOG" and "recap" in p:  # AC-JNY-08：回顧只留事實文字
                    p = {**p, "recap": sanitize_recap(p["recap"])}
            event = {"action": action, "ok": ok, "payload": p}
            if lab_action:
                event["request"] = payload
            self.bridge.emit_event("reply", **event)

        self.ws.send(action, payload, reply)
        return None

    def _port_send(self, payload: dict) -> Optional[str]:
        """W5-2：港口裡對回港卡的明確選擇（接受／先不要）。回大廳不送任何東西。"""
        problem = validate_port_choice(payload, bool(self.exp), self.port_card)
        if problem:
            return problem
        if PORT_CHOICE not in CLIENT_PAYLOADS:
            return UNAVAILABLE_TEXT
        card_id = payload["card_id"]

        def reply(msg: dict) -> None:
            ok = msg["type"] == "RESULT"
            p = msg.get("payload") or {}
            if not ok:
                self.toast(error_text(p.get("code", "INVALID_MESSAGE")), "error")
            else:
                state = p.get("state") if isinstance(p.get("state"), str) else None
                p = {"card_id": card_id, "state": state}
                self._port_done.add(card_id)
                if self.port_card and self.port_card["card_id"] == card_id:
                    self.port_card = None
            self.bridge.emit_event("reply", action=PORT_CHOICE, ok=ok, payload=p)

        self.ws.send(PORT_CHOICE, payload, reply)
        return None

    def _on_port_card(self, payload: dict) -> None:
        """W5-1：回港卡只給本人；以 card_id 去重；kind none 或不合格就不顯示（不假裝有卡）。"""
        card = sanitize_port_card(payload)
        if card is None or card["kind"] == "none" or card["card_id"] in self._port_done:
            return
        if self.port_card and self.port_card["card_id"] == card["card_id"]:
            return
        self.port_card = card
        self.bridge.emit_event("port", card=card)

    def _exp_error_text(self, action: str, payload: dict, code: str) -> str:
        """SPEC-UI §7.1「錯誤訊息」：STALE_REVISION 不顯示；STORAGE_RETRY 重送後仍失敗才顯示；BUSY 依情境。"""
        if code == "STALE_REVISION":
            return ""
        if code == "RATE_LIMITED":                                    # SPEC-EXP-SYNC §4.3：每人每秒 20 則，Server 什麼都沒寫
            in_lab = bool(((self.exp.get("EXP_STATE") or {}).get("private") or {}).get("lab_id"))
            if action == "EXP_LAB" or (action == "EXP_USE_ITEM" and in_lab):
                return ""                                             # 日影盤自己處理：移動回到快照，送出類 1 秒後重送一次
            return RATE_SLOW_TEXT
        if code == "STORAGE_RETRY":
            return LAB_TEXT["STORAGE_RETRY"]
        if code == "BUSY":
            if action == "EXP_CHAT":
                return "訊息傳太快了，等一下再傳。"
            st = self.exp.get("EXP_STATE") or {}
            if action == "EXP_INTERACT" and st.get("hp") == 0 and (st.get("private") or {}).get("lab_id"):
                return LAB_TEXT["BUSY_KNOCKED"]                       # P30 體力歸零、尚未離開
            if (action == "EXP_LAB" and payload.get("action") == "join") or \
                    (action == "EXP_INTERACT" and payload.get("path") == "group_lab"):
                return LAB_TEXT["BUSY_GROUP"]                         # L02、L03
        return error_text(code)

    def _cache_lab_reply(self, p: dict) -> None:
        """RESULT {lab, private}（SPEC-PROTO EAI）也更新快取，畫面重新載入時用。"""
        if "lab" in p:
            p["lab"] = sanitize_lab(p["lab"])
            self._cache_lab({"lab": p["lab"]})
        if "private" in p:
            draft = sanitize_draft(p["private"].get("draft")) if isinstance(p["private"], dict) else None
            p["private"] = sanitize_private(p["private"])
            if "EXP_STATE" in self.exp:
                self.exp["EXP_STATE"] = {**self.exp["EXP_STATE"], "private": p["private"]}
            if draft and p["private"] is not None:   # 草稿只在這一則回覆給畫面（protocol §3 aa5a347），快取的是不含草稿的那份
                p["private"] = {**p["private"], "draft": draft}

    def _cache_lab(self, payload: dict) -> None:
        lab = payload.get("lab")
        if not lab or lab.get("phase") == "closed":
            self.exp.pop("EXP_LAB", None)
        else:
            self.exp["EXP_LAB"] = payload

    def _resend_lab_inflight(self) -> None:
        """SPEC-EXP-SYNC §1：斷線時還沒回覆的 EXP_LAB 以同一 action_id 重送（Server 去重回 duplicate: true）。"""
        pending, self._lab_inflight = list(self._lab_inflight.values()), {}
        for payload in pending:
            self._exp_send("EXP_LAB", payload)

    def exp_move(self, x: float, z: float, heading: float) -> None:
        if not self.exp:
            return
        try:
            self.ws.fire("EXP_MOVE", {"x": float(x), "z": float(z), "heading": float(heading)})
        except ValueError:
            pass

    # ------------------------------------------------------------------ W5 G08 關主作答方式

    def _boss_take(self, src: str, payload: Any, encounter_id: Any) -> Any:
        """白名單後更新本人的關主回合快取：有本人欄位才記（旗標關時沒有，照舊不還原）；作答、結束、離開就清掉。"""
        p = boss_rules.sanitize_payload(payload, reveal=src == "EXP_ANSWER")   # compose_reveal 只在作答的 RESULT
        if not isinstance(p, dict):
            return p
        inner = p.get("result") if isinstance(p.get("result"), dict) else p
        battle = inner.get("battle") if isinstance(inner.get("battle"), dict) else None
        own = {k: inner[k] for k in boss_rules.OWNER_KEYS if k in inner}
        eid = inner.get("encounter_id") or encounter_id
        if battle is not None and (battle.get("won") or battle.get("retreat")):
            self.boss = None
            return p
        if own.get("mode_offer") or own.get("my_mode") or own.get("unanswered"):
            prev = self.boss if self.boss and self.boss.get("encounter_id") == eid else {}
            old = (prev.get("owner") or {}).get("mode_offer") if prev else None
            new = own.get("mode_offer")
            if old and new and old["round"] == new["round"] and old.get("left_s") is not None and new.get("left_s") is None:
                return p                                  # 已知的倒數不被還沒起算的副本蓋掉（G.1 只往下走）
            enc = inner.get("encounter") if isinstance(inner.get("encounter"), dict) else prev.get("encounter")
            self.boss = {"encounter_id": eid, "encounter": enc, "battle": battle or prev.get("battle"),
                         "owner": own, "at": self.clock()}
        elif src == "EXP_ANSWER" or (src == "EXP_BATTLE" and "next_question" in own):
            if self.boss is not None:                     # 已作答，或回到沒有方式選擇的回合：照舊（不還原）；
                self.boss = {**self.boss, "owner": None}  # 遭遇資料留著，下一回合的 mode_offer（結算的 EXP_BATTLE 不帶 encounter）才開得了卡
        elif self.boss is not None and battle is not None and self.boss.get("encounter_id") == eid:
            self.boss["battle"] = battle
        return p

    def _boss_snapshot(self) -> dict:
        b = self.boss
        own = dict(b["owner"] or {})
        offer = own.get("mode_offer")
        if offer is not None and offer.get("left_s") is not None:   # 倒數只往下走（G.1：重新載入、重連都不重新計時）
            left = offer["left_s"] - math.floor(max(0.0, self.clock() - b["at"]))
            own["mode_offer"] = {**offer, "left_s": max(0, int(left))}
        out = {"encounter_id": b["encounter_id"], **own}
        if b.get("encounter") is not None:
            out["encounter"] = b["encounter"]
        if b.get("battle") is not None:
            out["battle"] = b["battle"]
        return out

    def _on_exp_message(self, t: str, payload: dict) -> None:
        if self._redeclare is not None and self._redeclare_drop(t, payload if isinstance(payload, dict) else {}):
            return
        if isinstance(payload, dict):
            self._track_battle(t, payload)
        if t == RECAP_AI:                                  # W5-16：AI 回顧只在島上、一趟一則；不快取（之後的 EXP_LOG 回採用後的版本）
            recap = sanitize_exp_recap(payload)
            if recap is None or self.screen != "explore" or "EXP_WORLD" not in self.exp or self._recap_visit is not None:
                return
            self._recap_visit = recap["visit_id"]
            self.bridge.emit_event("exp", type=t, payload=recap)
            return
        if t == "EXP_LAB":                                 # 縱深防禦：只留白名單（SPEC-EXP-LAB §3.1）
            payload = {"lab": sanitize_lab(payload.get("lab"))}
            self._cache_lab(payload)
        elif t == "EXP_SCENE":
            payload = sanitize_scene(payload)
            self.exp[t] = payload
        elif t == "EXP_DIRECTOR":                          # W4：只給本人的導演建議（白名單＋嚴格驗證）
            payload = sanitize_director(payload)
            if payload is None:
                return
        elif t == "EXP_GUIDE":                             # W4：學徒；重新載入畫面時在 EXP_STATE 之後重送
            payload = sanitize_guide(payload)
            if payload is None:
                return
            self.exp[t] = payload
        if t in ("EXP_BATTLE", "EXP_RESULT"):              # W5 G08：本人欄位白名單、選方式時不洩題；記下以便重新載入
            payload = self._boss_take(t, payload, payload.get("encounter_id"))
        if t == "EXP_BATTLE" and "pick_reason" in payload:   # W4：個人化原因只在本人的副本，只留白名單
            payload = {**payload, "pick_reason": sanitize_pick_reason(payload["pick_reason"])}
        elif t == "EXP_WORLD":
            self.boss = None
            self.exp.pop("EXP_LAB", None)                  # SPEC-EXP-SYNC §6.1：之後若仍在組內會再收到 EXP_LAB
            self.exp.pop("EXP_SCENE", None)
            self.exp.pop("EXP_GUIDE", None)
            if "labs" in payload:
                payload = {**payload, "labs": sanitize_scene({"labs": payload["labs"]})["labs"]}
            if "effects" in payload:
                payload = {**payload, "effects": sanitize_effects(payload["effects"])}
            if "encounters" in payload:
                payload = {**payload, "encounters": sanitize_world_encounters(payload["encounters"])}
        if t == "EXP_STATE" and "private" in payload:
            goal = sanitize_landing_goal((payload["private"] or {}).get("landing_goal")) \
                if isinstance(payload["private"], dict) else None
            payload = {**payload, "private": sanitize_private(payload["private"])}
            if goal is not None:                           # W5-3：登島目標只在本人的 EXP_STATE.private
                payload["private"]["landing_goal"] = goal
        if t == "EXP_CLEAR" and "recap" in payload:       # AC-JNY-08：回顧只留事實文字
            payload = {**payload, "recap": sanitize_recap(payload["recap"])}
        if t == "EXP_STATE" and "talk" in payload:         # I-12：追問卡只留 Followup.public() 欄位
            payload = {**payload, "talk": sanitize_talk(payload["talk"])}
        if t in ("EXP_WORLD", "EXP_STATE"):
            self.exp[t] = payload
        if t == "EXP_WORLD" and self.screen != "explore":
            self.set_screen("explore")
        self.bridge.emit_event("exp", type=t, payload=payload)
        if t == "EXP_WORLD" and self._redeclare == "armed":
            self._redeclare_send()                       # W5q：Server 已把人放回原島

    # ------------------------------------------------------------------ 海上砲戰（specs/naval.md）

    def _sailing(self) -> bool:
        return "SEA_START" in self.naval and "SEA_END" not in self.naval

    def _naval_send(self, action: str, payload: dict) -> Optional[str]:
        problem = validate_naval(action, payload, self._sailing())
        if problem:
            return problem

        gen = self._session_gen

        def reply(msg: dict) -> None:
            if gen != self._session_gen:
                return                                   # W6-Q2
            ok = msg["type"] == "RESULT"
            p = msg.get("payload") or {}
            if not ok:
                code = p.get("code", "INVALID_MESSAGE")
                self.toast(NAVAL_ERRORS.get(code) or error_text(code), "error")
            self.bridge.emit_event("reply", action=action, ok=ok, payload=p)

        self.ws.send(action, payload, reply)
        return None

    def sea_steer(self, x: float, z: float, heading: float) -> None:
        """船長開船（不回覆；Server 只接受目前掌舵的人）。"""
        if not self._sailing():
            return
        try:
            self.ws.fire("SEA_STEER", {"x": float(x), "z": float(z), "heading": float(heading)})
        except ValueError:
            pass

    def _on_naval_message(self, t: str, payload: dict) -> None:
        if t == "SEA_START":
            self.naval = {"SEA_START": payload}
        elif t == "SEA_END":
            self.naval["SEA_END"] = payload
        if t == "SEA_START" and self.screen != "naval":
            self.set_screen("naval")
        self.bridge.emit_event("naval", type=t, payload=payload)

    # ------------------------------------------------------------------ 港口裡的船（protocol §4.4）

    def harbor_enter(self) -> None:
        """在大廳時進入港口：Server 回傳所有船的位置，之後每 0.1 秒合併推送動過的船（BOAT_BATCH）。"""
        def reply(msg: dict) -> None:
            if msg["type"] == "RESULT":
                p = msg.get("payload") or {}
                self.bridge.emit_event("harbor", me=p.get("me"), boats=p.get("boats", []))
        self.ws.send("HARBOR_ENTER", {}, reply)

    def harbor_leave(self) -> None:
        self.ws.fire("HARBOR_LEAVE", {})

    def boat_move(self, x: float, z: float, heading: float) -> None:
        try:
            self.ws.fire("BOAT_MOVE", {"x": float(x), "z": float(z), "heading": float(heading)})
        except ValueError:   # 座標超出協定範圍：不送
            pass

    def _on_message(self, msg: dict) -> None:
        t = msg.get("type")
        if t == "RESULT" and msg.get("req_id") == 0:       # AUTH 回覆：記下 features（SPEC-EXP-SYNC §5）
            feats = (msg.get("payload") or {}).get("features")
            self.features = [f for f in feats if isinstance(f, str)] if isinstance(feats, list) else []
            # W5q：重連時人在島上、這次登入有 pos_batch_v1 → 等 Server 放回原島（第一則 EXP_WORLD）再重新宣告
            self._redeclare = ("armed" if POS_BATCH_FEATURE in self.features and self.screen == "explore"
                               and self._exp_code else None)
            if (msg.get("payload") or {}).get("in_session") is False and self.screen in self.SESSION_SCREENS:
                self._session_gone()                     # W6-Q2：沒有這個欄位（舊 Server、開關關）或 true 都不動
        if t in ("BOAT_UPDATE", "BOAT_BATCH", "BOAT_LEFT"):   # BOAT_BATCH：定時合併的多艘船位置
            self.bridge.emit_event("boat", type=t, **(msg.get("payload") or {}))
            return
        if t == PORT_CARD:                                # W5-1：不是房間訊息（玩家已離島）
            self._on_port_card(msg.get("payload") or {})
            return
        if isinstance(t, str) and t.startswith("EXP_"):
            self._on_exp_message(t, msg.get("payload") or {})
            return
        if isinstance(t, str) and t.startswith("SEA_"):
            self._on_naval_message(t, msg.get("payload") or {})
            return
        changed = self.state.apply(msg)
        if self.screen in ("explore", "naval") and t not in ("KICKED",):
            # 在探險島上：畫面只由 EXP_* 訊息驅動，不切到配對室或對戰畫面
            if changed:
                self.push_state(changed)
            return
        if t == "LOBBY_STATUS" and self.state.step is None:
            if self.screen != "room":
                self.screen = "room"
                changed.add("screen")
        elif self.state.step is not None and self.screen in ("room", "lobby", "learning"):
            self.screen = "game"
            changed.add("screen")
        elif t == "SESSION_END" and self.state.step is None:
            self.notice("場次結束", "建立者離開，場次已解散。")
            self.screen = "lobby"
            changed.add("screen")
        elif t == "KICKED":
            self.notice("已登出", "你的帳號在其他地方登入。")
            self.ws.close()
            self.screen = "login"
            changed.add("screen")
        if changed:
            self.push_state(changed)

    def _on_status(self, status: str) -> None:
        if status != "connected":
            self.voice.cancel("disconnect")            # 斷線：未確認的音訊與預覽丟棄，重連後不自動送（AC-EAI-09）
        self.state.connected = status == "connected"
        self.conn = status
        self.push_state({"conn"})
        if status == "connected" and self._lab_inflight:
            self._resend_lab_inflight()
        if status == "connected" and self.screen == "lobby":
            self._refresh_rooms()
            self.harbor_enter()          # 重新連線後船要重新出現
