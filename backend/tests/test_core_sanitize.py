"""G01 W3：聊天文字與帳號在收到時刪除雙向控制字元與 C0／C1 控制字元（deployment.md 登入與註冊；
eai-p0-review S-7）。U+202A–202E、U+2066–2069、U+0000–001F、U+007F–009F；聊天保留 \\n。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from shared.protocol import ErrorCode, ProtocolError, parse_client_message, strip_unsafe

main = pytest.importorskip("backend.main")

BIDI = "".join(chr(c) for c in [*range(0x202A, 0x202F), *range(0x2066, 0x206A)])
C0 = "".join(chr(c) for c in range(0x00, 0x20) if c != 0x0A)
C1 = "".join(chr(c) for c in range(0x7F, 0xA0))


def chat(text):
    return parse_client_message({"type": "EXP_CHAT", "req_id": 1, "payload": {"text": text}}).payload.text


def test_strip_unsafe_removes_every_listed_code_point():
    assert strip_unsafe("a" + BIDI + C0 + C1 + "b\nc") == "ab\nc"
    assert strip_unsafe("a\nb", keep_newline=False) == "ab"
    assert strip_unsafe("一般的中文，emoji 🙂 與 zero-width\u200b會被刪") == "一般的中文，emoji 🙂 與 zero-width會被刪"   # W4-SEC-5


@pytest.mark.parametrize("ch", list(BIDI + C0 + C1))
def test_chat_text_strips_each_bidi_and_control_character(ch):
    assert chat(f"hi{ch}there") == "hithere"


def test_chat_keeps_newline_and_rejects_text_that_becomes_empty():
    assert chat("line1\nline2") == "line1\nline2"
    with pytest.raises(ProtocolError) as e:
        parse_client_message({"type": "EXP_CHAT", "req_id": 1, "payload": {"text": "‮⁦\x07"}})
    assert e.value.code == ErrorCode.INVALID_MESSAGE


def test_chat_spoof_reordering_is_removed():
    assert chat("amy: ‮olleh‬") == "amy: olleh"


@pytest.fixture
def client(tmp_path, packs_dir):
    with TestClient(main.create_app(Settings(db_path=str(tmp_path / "u.db"), packs_dir=str(packs_dir)))) as c:
        yield c


def test_usernames_are_stripped_on_register_and_login(client):
    r = client.post("/auth/register", json={"username": "am‮y⁦", "password": "password-123"})
    assert r.status_code == 201 and r.json()["username"] == "amy"
    dup = client.post("/auth/register", json={"username": "a\x00my", "password": "password-123"})
    assert dup.status_code == 409                       # 刪掉之後與 amy 相同
    ok = client.post("/auth/login", json={"username": "‪amy\x1b", "password": "password-123"})
    assert ok.status_code == 200 and ok.json()["user"]["username"] == "amy"


def test_username_of_only_control_characters_is_rejected(client):
    r = client.post("/auth/register", json={"username": "‮‮‮\x01", "password": "password-123"})
    assert r.status_code == 422
