"""審查追加 2：QtMic.open 在權限「未決定」（macOS 第一次使用）時要求權限、不擋視窗、准了才收音，
放開、取消或離開之後才到的「准」一律不理（ADR-0002 §5.1；真機見 PM-16）。權限與音源都用假的。"""
from __future__ import annotations

import pytest

from client.voice.devices import MicDenied
from client.voice.qt_devices import QtMic


class FakePerms:
    """假的權限 API：check() 回目前狀態；request(cb) 只記下 cb，由測試決定何時回覆（模擬系統對話框）。"""

    def __init__(self, status: str) -> None:
        self.status = status
        self.asked: list = []

    def check(self) -> str:
        return self.status

    def request(self, cb) -> None:
        self.asked.append(cb)

    def answer(self, status: str) -> None:
        self.status = status
        for cb in self.asked:
            cb(status)


class FakeSource:
    def __init__(self) -> None:
        self.starts = self.stops = 0

    def start(self, sample_rate: int):
        self.starts += 1
        return self

    def readAll(self) -> bytes:  # noqa: N802 - 同 QIODevice
        return b"\x01\x02"

    def stop(self) -> None:
        self.stops += 1


def mic_with(status: str):
    perms, src = FakePerms(status), FakeSource()
    m = QtMic(perms=perms, source=src)
    return m, perms, src


def test_undetermined_requests_permission_without_blocking_and_does_not_record():
    m, perms, src = mic_with("undetermined")
    m.open()                                            # 立即回來（不等對話框）
    assert len(perms.asked) == 1 and src.starts == 0
    assert m.read() == b""                              # 還沒准：沒有任何聲音
    assert src.starts == 0


def test_grant_while_still_open_starts_recording():
    m, perms, src = mic_with("undetermined")
    m.open()
    perms.answer("granted")
    assert src.starts == 1
    assert m.read() == b"\x01\x02"


@pytest.mark.parametrize("how", ["release", "cancel", "leave"])
def test_grant_after_close_is_ignored(how):
    """放開、取消、離開在 session 都是 close()：之後才到的「准」不開麥克風。"""
    m, perms, src = mic_with("undetermined")
    m.open()
    m.close()
    perms.answer("granted")
    assert src.starts == 0 and m.read() == b""


def test_grant_for_an_earlier_open_does_not_start_a_later_one_twice():
    m, perms, src = mic_with("undetermined")
    m.open()
    first = perms.asked[0]
    m.close()
    m.open()                                            # 再按一次：還在等
    first("granted")                                    # 第一次的回覆晚到：不算
    assert src.starts == 0
    perms.asked[1]("granted")
    assert src.starts == 1


def test_denied_answer_stops_with_mic_denied():
    m, perms, src = mic_with("undetermined")
    m.open()
    perms.answer("denied")
    assert src.starts == 0
    with pytest.raises(MicDenied):
        m.read()


def test_already_denied_raises_and_granted_starts_at_once():
    m, perms, src = mic_with("denied")
    with pytest.raises(MicDenied):
        m.open()
    assert not perms.asked and src.starts == 0
    m2, perms2, src2 = mic_with("granted")
    m2.open()
    assert not perms2.asked and src2.starts == 1


def test_start_failure_after_grant_surfaces_as_mic_unavailable_on_read():
    """審查第 8 項：准了但麥克風開不起來（MicUnavailable）→ 下一次 read() 丟 MicUnavailable，照常退回打字；
    不可以吞掉、讓玩家一直按著卻沒有結果。"""
    from client.voice.devices import MicUnavailable
    perms, src = FakePerms("undetermined"), FakeSource()
    src.start = lambda sample_rate: None                # 開不起來
    m = QtMic(perms=perms, source=src)
    m.open()
    perms.answer("granted")
    with pytest.raises(MicUnavailable):
        m.read()
    assert m.read() == b""                              # 只報一次
