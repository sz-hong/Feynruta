"""G01 W4 驗收缺陷（w4-rulings §6）：W4-SEC-2 標記清理、W4-SEC-5 零寬／方向控制字元、W4-SEC-9 例外位置。"""
from __future__ import annotations

import pytest
from pydantic import BaseModel

from shared.protocol import ProtocolError, clean_draft, parse_client_message, strip_unsafe

main = pytest.importorskip("backend.main")
FORMAT = ["\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u2060", "\ufeff", "\u061c"]


def draft(text):
    return parse_client_message({"type": "EXP_LAB", "req_id": 1, "payload": {
        "lab_id": "lab_1", "action_id": "a1", "action": "draft", "text": text}}).payload.text


@pytest.mark.parametrize("raw,want", [
    ("<scr<script>ipt>alert(1)</script>", "alert(1)"),
    ("<img src=x onerror=alert(1)//", "＜img src=x onerror=alert(1)//"),
    ("a <<b>> c", "a ＜＞ c"),
    ("影子 < 竿子 > 0", "影子 ＜ 竿子 ＞ 0"),
    ("3 > 2", "3 ＞ 2"),
    ("上午<中午，中午>傍晚", "上午＜中午，中午＞傍晚"),
    ("<b>影子</b>變短", "影子變短"),
])
def test_w4_sec_2_markup_is_cleaned_until_stable_and_comparisons_keep_their_meaning(raw, want):
    assert clean_draft(raw) == want and "<" not in clean_draft(raw) and ">" not in clean_draft(raw)


@pytest.mark.parametrize("ch", FORMAT)
def test_w4_sec_5_zero_width_and_direction_marks_are_control_characters(ch):
    assert strip_unsafe(f"影{ch}子") == "影子"
    assert strip_unsafe(f"amy{ch}", keep_newline=False) == "amy"
    with pytest.raises(ProtocolError) as e:
        draft(ch * 3)                                                 # 清理後為空
    assert e.value.code.value == "INVALID_MESSAGE"
    assert draft(f"影{ch}子") == "影子"


def test_w4_sec_9_where_names_the_innermost_frame_inside_this_repository():
    class M(BaseModel):
        x: int

    def ours():
        M.model_validate({"x": "nope"})                            # 最內層在 pydantic 裡
    try:
        ours()
    except Exception as exc:                                         # noqa: BLE001
        where = main._where(exc)
    path, line = where.rsplit(":", 1)
    assert path == "backend/tests/test_core_w4_sec.py" and int(line) > 0, where


def test_w4_sec_9_where_falls_back_outside_the_repository():
    try:
        int("x")
    except ValueError as exc:
        where = main._where(exc)
    assert where.startswith("backend/tests/test_core_w4_sec.py:")
    assert main._where(ValueError("no traceback")) == "?"


# ---------------------------------------------------------------- W4-SEC-1：待審包只在明確的開發設定下載入

import logging                                                    # noqa: E402
import shutil                                                     # noqa: E402
from pathlib import Path                                          # noqa: E402

from backend.config import Settings, get_settings                 # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PACKS = REPO / "content" / "packs"


def pack_dir(tmp_path):
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(PACKS / "jh-science-seasons.json", d)
    shutil.copy(PACKS / "dev" / "harbor-history.json", d)
    return d


def test_w4_sec_1_pending_pack_is_refused_and_logged(tmp_path, caplog):
    s = Settings(packs_dir=str(pack_dir(tmp_path)), db_path=str(tmp_path / "a.db"), ai="off")
    assert s.allow_pending_packs is False
    with caplog.at_level(logging.ERROR):
        hub = main.Hub(s)
    assert "jh-science-seasons" in hub.packs and "harbor-history" not in hub.packs
    assert any(r.levelname == "ERROR" and "harbor-history" in r.getMessage() and "pending" in r.getMessage()
               for r in caplog.records)


def test_w4_sec_1_only_the_explicit_dev_setting_loads_pending_packs(tmp_path, monkeypatch):
    s = Settings(packs_dir=str(pack_dir(tmp_path)), db_path=str(tmp_path / "a.db"), ai="off",
                 allow_pending_packs=True)
    assert "harbor-history" in main.Hub(s).packs
    monkeypatch.setenv("FEYNRUTA_ALLOW_PENDING_PACKS", "1")
    assert get_settings().allow_pending_packs is True
    monkeypatch.setenv("FEYNRUTA_ALLOW_PENDING_PACKS", "0")
    assert get_settings().allow_pending_packs is False


def test_w4_sec_1_docker_image_leaves_out_dev_packs():
    lines = [x.strip() for x in (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()]
    assert "content/packs/dev" in lines


# ---------------------------------------------------------------- W4-SEC-3：事件表不存草稿文字

def test_w4_sec_3_every_client_payload_logged_by_the_hub_goes_through_event_log_payload():
    """Hub 寫 events 的地方只有 tx.log_event 與 db.submit_event；帶玩家 payload 的每一處都經 event_log_payload。
    重複（_send_duplicate）與 ERROR 路徑不寫事件。"""
    import inspect
    import re
    src = inspect.getsource(main)
    with_payload = [c for c in re.findall(r"(?:tx\.log_event|self\.db\.submit_event)\([^\n]*(?:\n[^\n]*){0,2}", src)
                    if "model_dump" in c]
    assert len(with_payload) == 2 and all("event_log_payload(" in c for c in with_payload), with_payload
    dup = inspect.getsource(main.Hub._send_duplicate)
    assert "log_event" not in dup and "submit_event" not in dup


def test_w4_sec_3_helper_drops_the_text():
    from backend.game.expedition.lab import event_log_payload
    pl = {"lab_id": "lab_1", "action_id": "a1", "action": "draft", "text": "影子變短 SECRET"}
    out = event_log_payload("EXP_LAB", pl)
    assert "text" not in out and out["text_len"] == len("影子變短 SECRET") and pl["text"]
