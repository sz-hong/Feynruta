"""島嶼探險（RPG 爬塔，specs/expedition.md）。

- world.py：由主題包產生固定的島（區域、遭遇點、關卡、關主）。
- questions.py：每種遭遇的題目與判定（不含答案的公開版本＋Server 端的答案）。
- game.py：探險狀態機（移動、遭遇、信心計分、體力與道具、關主戰、存檔資料）。
"""
from .game import ExpeditionGame  # noqa: F401
from .world import build_world  # noqa: F401
