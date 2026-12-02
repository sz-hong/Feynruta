"""client-ui §2.1：卡片引導器（押、講、問、拆、修、結算與三種單人／派對模式都是一張一張的卡片）。

卡片只在 Client 收集答案、最後一次送出，所以協定不變；這裡檢查網頁有載入卡片引導器、
各步驟改用卡片，而且送出的仍是原本的協定動作。實際操作在瀏覽器預覽（?mock）中走過。
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "web"
INDEX = (WEB / "index.html").read_text(encoding="utf-8")
CARDS = (WEB / "js" / "cards.js").read_text(encoding="utf-8")
GAME = (WEB / "js" / "screens" / "game.js").read_text(encoding="utf-8")


def _function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    nxt = re.search(r"\n  function \w+\(", src[start + 10:])
    return src[start: start + 10 + nxt.start()] if nxt else src[start:]


def test_cards_script_loaded_before_game_screen():
    assert INDEX.index('src="js/hud.js"') < INDEX.index('src="js/cards.js"') < INDEX.index('src="js/screens/game.js"')


def test_cards_api():
    assert "APP.deck = deck" in CARDS
    for helper in ("starters", "meter", "insertAtCursor", "flyToken", "screenOf"):
        assert helper in CARDS


@pytest.mark.parametrize("panel", ["betPanel", "explainPanel", "repairPanel", "summaryPanel", "challengePanel", "markPanel",
                                   "huntPanel", "dailyPanel", "fibWritePanel", "fibVotePanel"])
def test_steps_use_cards(panel):
    assert "APP.deck(" in _function(GAME, panel)


@pytest.mark.parametrize("panel,action", [("betPanel", '"BET"'), ("explainPanel", '"SUBMIT_STONES"'), ("repairPanel", '"REPAIR"'),
                                          ("challengePanel", '"CHALLENGE"'), ("challengePanel", '"ANSWER"'), ("markPanel", '"SELF_MARK"'),
                                          ("markPanel", '"DISPUTE"'), ("huntPanel", '"HUNT"'), ("dailyPanel", '"RECALL"'),
                                          ("dailyPanel", '"RECALL_MARK"'), ("fibWritePanel", '"FIB_WRITE"'), ("fibVotePanel", '"FIB_VOTE"')])
def test_cards_still_send_protocol_actions(panel, action):
    body = _function(GAME, panel)
    assert f"send({action}" in body


def test_explain_has_keystone_and_preview_stones():
    body = _function(GAME, "explainPanel")
    assert 'key: "chain"' in body and "showPreview(" in body and "USE_HINT" in body


def test_card_styles_present():
    for cls in (".deckpanel", ".cardx", ".dots", ".starter", ".meter", ".fan", ".flip"):
        assert cls in INDEX


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 檢查 JS 語法")
@pytest.mark.parametrize("path", [WEB / "js" / "cards.js", WEB / "js" / "screens" / "game.js"])
def test_js_syntax(path):
    code = "new Function(require('fs').readFileSync(process.argv[1], 'utf8'))"
    subprocess.run(["node", "-e", code, str(path)], check=True)


def test_deck_supports_finish_without_review():
    assert "finish" in CARDS and "noNext" in CARDS


def test_refresh_does_not_replay_card_animation():
    """點選項時卡片原地重畫，不應再播一次進場動畫（押注卡選了箱子後只動一次）。"""
    assert "host.refresh = () => { dir = null; paint(); }" in CARDS
    assert 'dir === null ? ""' in CARDS


def test_bridge_stones_are_packed_between_islands():
    """石頭從橋中央緊密排列、不壓到島（world.archSlots），遊戲與重播共用同一套排法。"""
    world = (WEB / "js" / "world.js").read_text(encoding="utf-8")
    learning = (WEB / "js" / "screens" / "learning.js").read_text(encoding="utf-8")
    assert "function archSlots" in world and "function orderStones" in world and "ARCH_IN = [0.13, 0.87]" in world
    assert "APP.world.archSlots" in GAME and "W.archSlots(" in learning
    assert "index / (total - 1)" not in GAME and "i / (list.length - 1)" not in learning
    # 兩端補一般石材，橋從岸邊接到中央（遊戲、預覽、重播）
    assert "function bridgeFill" in world and GAME.count("bridgeFill(") >= 2 and "W.bridgeFill(" in learning


def test_each_answer_drops_a_stone():
    """每完成一張講解卡（或修好一塊石頭），卡片先讓開，看石頭落到橋上，再出下一張。"""
    assert "Math.max(220, wait)" in CARDS
    explain, repair = _function(GAME, "explainPanel"), _function(GAME, "repairPanel")
    assert "stageDrop(" in explain and "paintPreview(new Set([c.key]))" in explain
    assert "stageDrop(" in repair and "repairStone(" in repair
    assert "function animateDrop" in GAME and ".deckpanel.away" in INDEX
