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


@pytest.mark.parametrize("panel", ["huntPanel", "dailyPanel", "fibWritePanel", "fibVotePanel"])
def test_steps_use_cards(panel):
    assert "APP.deck(" in _function(GAME, panel)


@pytest.mark.parametrize("panel,action", [("huntPanel", '"HUNT"'), ("dailyPanel", '"RECALL"'),
                                          ("dailyPanel", '"RECALL_MARK"'), ("fibWritePanel", '"FIB_WRITE"'), ("fibVotePanel", '"FIB_VOTE"')])
def test_cards_still_send_protocol_actions(panel, action):
    body = _function(GAME, panel)
    assert f"send({action}" in body


@pytest.mark.parametrize("name", ["betPanel", "explainPanel", "challengePanel", "markPanel", "repairPanel",
                                  "placeStone", "animateDrop", "playReveal"])
def test_bridge_panels_removed(name):
    """v9：築橋對戰與速橋移除（specs/expedition.md §15）。"""
    assert f"function {name}(" not in GAME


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
    assert 'dir === null ? ".still"' in CARDS
    # 卡片裡的進場動畫（發牌、小卡、得分）在原地重畫時也不重播
    assert ".cardx.still .choice.dealt" in INDEX and ".cardx.still .mini" in INDEX


def test_explore_panels_animate_only_when_the_view_changes():
    """探險的遭遇與互問視窗：點選項、選信心、拖卡片時不重播進場動畫，換階段或換題才播。"""
    explore = (WEB / "js" / "screens" / "explore.js").read_text(encoding="utf-8")
    assert 'return ui.el(same ? "div.cardx.still" : "div.cardx.in")' in explore
    assert explore.count("const card = cardFor(panel,") == 2 and 'el("div.cardx.in")' not in explore


def test_bridge_geometry_removed_from_world():
    world = (WEB / "js" / "world.js").read_text(encoding="utf-8")
    for name in ("archSlots", "orderStones", "bridgeFill", "archPoint", "setBridgeVisible"):
        assert name not in world, name
