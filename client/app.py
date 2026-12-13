"""主視窗（課程 Client 1）：全視窗 3D 遊戲畫面 + Python 的連線、狀態與合法性檢查。

畫面在 client/web/index.html（Three.js），經 QWebChannel 物件 `game`（client/bridge.py）呼叫這裡；
這裡是唯一和 Server 溝通的地方（interfaces §3.3）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QLabel, QMainWindow

from client.bridge import GameBridge
from client.net.rest import DEFAULT_SERVER, RestClient
from client.net.ws import WsClient
from client.rules.validate import validate, validate_expedition, validate_naval
from client.state.game_state import GameState
from client.ui.common import error_text

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_HTML = WEB_DIR / "index.html"
SCREENS = ("login", "lobby", "room", "game", "learning", "explore", "naval")
EXP_ACTIONS = {"EXP_INTERACT", "EXP_ANSWER", "EXP_TALK", "EXP_LEAVE_ENCOUNTER", "EXP_USE_ITEM",
               "EXP_PEER_INVITE", "EXP_PEER_REPLY", "EXP_PEER_ASK", "EXP_PEER_ANSWER", "EXP_PEER_GRADE", "EXP_PEER_CANCEL", "EXP_LOG", "EXP_CHAT",
               "EXP_RALLY_START", "EXP_JIGSAW_PLACE", "EXP_JIGSAW_AGREE"}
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
            self.setCentralWidget(self.view)
        else:
            self.setCentralWidget(QLabel("此電腦無法顯示 3D 遊戲畫面（需要 QtWebEngine）。"))
        self.exp: dict = {}                     # 島嶼探險：最近一次的 EXP_WORLD／EXP_STATE（畫面重新載入時重送）
        self.naval: dict = {}                   # 海上砲戰：最近一次的 SEA_START／SEA_END（畫面重新載入時重送）
        self.ws.message.connect(self._on_message)
        self.ws.status_changed.connect(self._on_status)

    # ------------------------------------------------------------------ 推送給 3D 畫面

    def set_screen(self, name: str) -> None:
        assert name in SCREENS, name
        self.screen = name
        self.push_state({"screen"})

    def push_state(self, changed: set[str]) -> None:
        self.bridge.emit_event("state", screen=self.screen, changed=sorted(changed), conn=self.conn,
                               server=self.rest.base_url, state=self.state.to_dict())

    def push_all(self) -> None:
        self.push_state({"screen", "all"})
        if self.packs:
            self.bridge.emit_event("packs", packs=self.packs)
        if self.screen == "explore":
            for t in ("EXP_WORLD", "EXP_STATE"):
                if t in self.exp:
                    self.bridge.emit_event("exp", type=t, payload=self.exp[t])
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
            self.ws.send("JOIN_ROOM", {"code": payload["code"], "team": "A", "fresh": fresh}, self._exp_reply)
            return
        try:
            size = max(1, min(4, int(payload.get("team_size", 1))))
        except (TypeError, ValueError):
            size = 1
        if not payload.get("pack_id"):
            self.toast("請先選一個主題包。", "error")
            return
        self.ws.send("CREATE_ROOM", {"mode": "expedition", "pack_id": payload["pack_id"], "team_size": size, "fresh": fresh},
                     self._exp_reply)

    def _exp_reply(self, msg: dict) -> None:
        if msg["type"] == "ERROR":
            self.toast(error_text(msg["payload"]["code"]), "error")

    def _join_room(self, code: str, team: str) -> None:
        room = next((r for r in getattr(self, "rooms", []) if r.get("code") == code), None)
        if room is not None and room.get("mode") == "expedition":
            self.ws.send("JOIN_ROOM", {"code": code, "team": "A"}, self._exp_reply)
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
        self.exp = {}
        self.naval = {}
        self.ws.send("LEAVE_ROOM", {})
        user = self.state.user
        self.state.reset()
        self.state.user = user
        self.state.left_room = True
        self.set_screen("lobby")
        self._refresh_rooms()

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
            else:
                self.toast(error_text(payload.get("code", "NETWORK_ERROR")), "error")
        self.rest.replay(session_id, done)

    # ------------------------------------------------------------------ 遊戲

    def send(self, action: str, payload: dict) -> Optional[str]:
        """先做合法性檢查（課程 Client 4），合法才送出；回傳 None 或白話錯誤訊息。"""
        if action in EXP_ACTIONS:
            return self._exp_send(action, payload)
        if action in NAVAL_ACTIONS:
            return self._naval_send(action, payload)
        problem = validate(action, payload, self.state.to_validation_context())
        if problem:
            return error_text(problem)

        def reply(msg: dict) -> None:
            ok = msg["type"] == "RESULT"
            if not ok:
                self.toast(error_text(msg["payload"]["code"]), "error")
            self.bridge.emit_event("reply", action=action, ok=ok, payload=msg.get("payload") or {})

        self.ws.send(action, payload, reply)
        return None

    # ------------------------------------------------------------------ 島嶼探險（specs/expedition.md §11）

    def _exp_send(self, action: str, payload: dict) -> Optional[str]:
        problem = validate_expedition(action, payload, bool(self.exp))
        if problem:
            return problem

        def reply(msg: dict) -> None:
            ok = msg["type"] == "RESULT"
            p = msg.get("payload") or {}
            if not ok:
                code = p.get("code", "INVALID_MESSAGE")
                text = "訊息傳太快了，等一下再傳。" if action == "EXP_CHAT" and code == "BUSY" else error_text(code)
                self.toast(text, "error")
            self.bridge.emit_event("reply", action=action, ok=ok, payload=p)

        self.ws.send(action, payload, reply)
        return None

    def exp_move(self, x: float, z: float, heading: float) -> None:
        if not self.exp:
            return
        try:
            self.ws.fire("EXP_MOVE", {"x": float(x), "z": float(z), "heading": float(heading)})
        except ValueError:
            pass

    def _on_exp_message(self, t: str, payload: dict) -> None:
        if t in ("EXP_WORLD", "EXP_STATE"):
            self.exp[t] = payload
        if t == "EXP_WORLD" and self.screen != "explore":
            self.set_screen("explore")
        self.bridge.emit_event("exp", type=t, payload=payload)

    # ------------------------------------------------------------------ 海上砲戰（specs/naval.md）

    def _sailing(self) -> bool:
        return "SEA_START" in self.naval and "SEA_END" not in self.naval

    def _naval_send(self, action: str, payload: dict) -> Optional[str]:
        problem = validate_naval(action, payload, self._sailing())
        if problem:
            return problem

        def reply(msg: dict) -> None:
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
        if t in ("BOAT_UPDATE", "BOAT_BATCH", "BOAT_LEFT"):   # BOAT_BATCH：定時合併的多艘船位置
            self.bridge.emit_event("boat", type=t, **(msg.get("payload") or {}))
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
        self.state.connected = status == "connected"
        self.conn = status
        self.push_state({"conn"})
        if status == "connected" and self.screen == "lobby":
            self._refresh_rooms()
            self.harbor_enter()          # 重新連線後船要重新出現
