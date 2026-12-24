"""G11：語音功能在實機驗證（PM-16、PM-17）前由 Client 設定 FEYNRUTA_VOICE 開啟，預設關；關著時不碰系統語音。"""
import pytest

from client.voice.controller import default_speaker_factory


@pytest.mark.parametrize("value", [None, "", "0", "false", "off", "maybe"])
def test_voice_is_off_unless_the_setting_turns_it_on(monkeypatch, value):
    monkeypatch.delenv("FEYNRUTA_VOICE", raising=False)
    if value is not None:
        monkeypatch.setenv("FEYNRUTA_VOICE", value)
    assert default_speaker_factory() is None


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_the_setting_offers_the_system_voice(monkeypatch, value):
    from client.voice.qt_devices import QtSpeaker
    monkeypatch.setenv("FEYNRUTA_VOICE", value)
    assert default_speaker_factory() is QtSpeaker


def test_window_without_the_setting_never_creates_a_system_voice(qtbot, monkeypatch):
    from client.app import MainWindow
    from client.voice import qt_devices
    monkeypatch.delenv("FEYNRUTA_VOICE", raising=False)
    made = []
    monkeypatch.setattr(qt_devices, "QtSpeaker", lambda: made.append(1))
    win = MainWindow("http://localhost:1", load_page=False)
    qtbot.addWidget(win)
    win.voice.push()
    assert made == [] and win.voice.speaker_factory is None
    assert win.voice.caps() == {"stt": False, "tts": False}
