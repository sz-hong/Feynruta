"""W5v (W4-SEC-8): the boss pick's tier-2 reason key has its approved text in the web client, and every boss /
director reason the server can send has the same text on both sides (assist.js REASON_TEXT ↔
backend/learning/director.py REASON_TEMPLATES)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ASSIST = Path(__file__).resolve().parents[1] / "web" / "js" / "explore" / "assist.js"
NEW_ITEM = "boss.sure_wrong_new_item"
NEW_ITEM_TEXT = "換個例子，看看上次的想法還適用嗎？"              # W6-8：PM 2026-12-26 核可的文字


def _client_texts() -> dict[str, str]:
    src = ASSIST.read_text(encoding="utf-8")
    body = src[src.index("const REASON_TEXT = {"):]
    body = body[:body.index("};")]
    return {k: json.loads(f'"{v}"') for k, v in re.findall(r'"([a-z_.]+)":\s*"([^"]*)"', body)}


def test_ac_w6_8_client_has_the_pm_approved_tier_2_text():
    t = _client_texts()
    assert t.get(NEW_ITEM) == NEW_ITEM_TEXT
    assert "新情境" not in t[NEW_ITEM]                                 # W4-SEC-8: tier 2 is not a new context


def test_ac_w5v_client_and_server_reason_texts_match():
    from backend.learning.director import REASON_TEMPLATES
    t = _client_texts()
    for k, v in REASON_TEMPLATES.items():
        assert t.get(k) == v, k


def test_ac_w5v_sanitizer_keeps_the_new_key_and_drops_anything_else():
    from client.rules.lab import sanitize_pick_reason
    assert sanitize_pick_reason({"reason_key": NEW_ITEM, "point_id": "p2"}) == {"reason_key": NEW_ITEM, "point_id": "p2"}
    got = sanitize_pick_reason({"reason_key": NEW_ITEM, "point_id": "p2", "item_id": "quiz:x:q1", "basis": ["e1"]})
    assert got in (None, {"reason_key": NEW_ITEM, "point_id": "p2"})
    assert "item_id" not in json.dumps(got)
