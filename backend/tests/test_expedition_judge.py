"""講給村民聽的自動判定（沒有 AI 或 AI 失敗時；backend/game/expedition/judge.py）。"""
from __future__ import annotations

import pytest

from backend.game.expedition.judge import judge_talk

TILT = {"name": "地軸傾斜", "content": "地球自轉軸相對公轉軌道面傾斜約 23.5 度"}
ANGLE = {"name": "入射角與能量", "content": "陽光入射角越大（越直射），單位面積接收的能量越多，溫度越高"}
NOON = {"name": "一天中的變化", "content": "一天中正午時太陽高度角最大"}
MISCONCEPTIONS = ["夏天比較熱是因為地球離太陽比較近", "一天之中，早上的太陽高度角最大"]


@pytest.mark.parametrize("card,text,verdict", [
    (TILT, "地球的自轉軸是斜的，跟公轉的軌道面差了大約23.5度", "ok"),          # 自己的話也算
    (TILT, TILT["content"], "ok"),
    (TILT, "地軸是傾斜的，所以有季節", "partial"),                           # 講到一部分
    (TILT, "地軸傾斜約 66.5 度", "wrong"),                                  # 數字不對
    (TILT, "不知道", "wrong"),                                             # 太短
    (TILT, "我用自己的話解釋這個重點。", "wrong"),                            # 沒講到重點
    (TILT, "夏天比較熱是因為地球離太陽比較近", "wrong"),                      # 常見迷思
    (ANGLE, "入射角越小，能量越多", "wrong"),                                # 方向講反
    (ANGLE, "陽光斜射比較熱", "wrong"),
    (ANGLE, "入射角越小能量越少", "partial"),                                # 整句反過來說，仍然是對的
    (NOON, NOON["content"], "ok"),                                         # 和迷思很像，但更像重點
    (NOON, "一天之中，早上的太陽高度角最大", "wrong"),
])
def test_judge_talk(card, text, verdict):
    v, reason = judge_talk(text, card, MISCONCEPTIONS)
    assert v == verdict and reason
