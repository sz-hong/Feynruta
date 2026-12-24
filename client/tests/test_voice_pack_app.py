"""G11 語音套件接到主視窗（PM-15）與 PM-18 四種開關組合用真的轉接介面（SherpaWhisperTranscriber＋VoicePack，
模型引擎與下載都是假的，CI 不需要網路、麥克風或模型）。

- FEYNRUTA_VOICE 關著（預設）：沒有語音套件、沒有入口、按鈕全部不做事、不建資料夾。
- 只有玩家按「安裝」才下載；安裝不開麥克風、不載模型；裝好之後語音能力才出現；移除後消失並放掉模型。
- PM-18：只開朗讀永遠不下載、不載模型、不碰麥克風。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from client.tests.test_lab_app import FakeWs, on_island
from client.tests.test_voice_pack import FILES, Server, build_archive, spec_for
from client.voice import pack as vp
from client.voice.controller import VoiceController
from client.voice.fakes import FakeMic, FakeSpeaker
from client.voice.pack_ctl import PackController
from client.voice.sherpa_stt import SherpaWhisperTranscriber

SAID_SIMPLIFIED = "影子在中午最短，因为太阳最高"


def events(w, kind):
    return [e for e in w.bridge.sent if e["kind"] == kind]


def window(qtbot):
    from client.app import MainWindow
    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    w.ws = FakeWs()
    w.state.user = "alice"
    return w


# ---------------------------------------------------------------------------- 預設關
def test_voice_setting_off_means_no_pack_no_entry_and_no_folder(qtbot, monkeypatch, tmp_path):
    monkeypatch.delenv("FEYNRUTA_VOICE", raising=False)
    monkeypatch.setattr(vp, "default_base", lambda: tmp_path / "voice")
    w = window(qtbot)
    assert w.voice_pack is None
    w.set_screen("lobby")
    for slot in ("voicePackInfo", "voicePackInstall", "voicePackCancel", "voicePackRemove"):
        getattr(w.bridge, slot)()
    assert events(w, "voicepack") == [] and not (tmp_path / "voice").exists()
    assert w.voice.caps()["stt"] is False


def test_voice_setting_on_shows_the_install_screen_info_in_the_lobby_without_downloading(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("FEYNRUTA_VOICE", "1")
    monkeypatch.setattr(vp, "default_base", lambda: tmp_path / "voice")
    monkeypatch.delenv(vp.ENV_DIR, raising=False)
    w = window(qtbot)
    assert isinstance(w.voice.stt, SherpaWhisperTranscriber) and w.voice_pack is not None
    w.set_screen("lobby")
    ev = events(w, "voicepack")[-1]
    assert ev["installed"] is False and ev["phase"] == "idle"
    assert ev["download_bytes"] == vp.WHISPER_BASE.archive_size and ev["need_bytes"] == vp.WHISPER_BASE.need_free
    assert ev["source"] == vp.WHISPER_BASE.url and ev["env"] == "FEYNRUTA_VOICE_PACK_DIR"
    assert not (tmp_path / "voice").exists() and w.voice.caps()["stt"] is False


# ---------------------------------------------------------------------------- 安裝、移除（真的 VoicePack，假的下載）
def rig(qtbot, tmp_path, blob=None):
    blob = blob or build_archive()
    w = window(qtbot)
    srv = Server(blob)
    pack = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob), opener_factory=srv, disk_free=lambda _p: 10 ** 12, school_dir="", machine_dir="")
    loads: list = []

    def engine(folder):
        loads.append(folder)
        return lambda samples: SAID_SIMPLIFIED
    stt = SherpaWhisperTranscriber(pack.folder, spec=pack.spec, engine_factory=engine,
                                   convert_factory=lambda: (lambda t: t.replace("为", "為").replace("阳", "陽")))
    mic = FakeMic(chunks=[b"\x11\x22" * 800] * 50)
    spk = FakeSpeaker(zh_tw=True)
    clk = {"t": 100.0}
    made: list = []
    w.voice = VoiceController(w, mic_factory=lambda: made.append(1) or mic, transcriber=stt, speaker_factory=lambda: spk,
                              clock=lambda: clk["t"], run=lambda job, done: done(job()))
    w.voice_pack = PackController(pack, w.bridge.emit_event, w.voice.pack_changed, stt=stt, start=lambda job: job(), parent=w)
    on_island(w)
    return SimpleNamespace(w=w, v=w.voice, pc=w.voice_pack, pack=pack, srv=srv, stt=stt, loads=loads, mic=mic, spk=spk,
                           clk=clk, made=made)


def speak(r, seconds=1.0):
    r.v.press()
    r.v.tick()
    r.clk["t"] += seconds
    r.v.tick()
    r.v.release()


def test_install_is_explicit_never_opens_the_mic_or_loads_the_model_then_voice_appears(qtbot, tmp_path):
    r = rig(qtbot, tmp_path)
    assert r.v.caps()["stt"] is False and r.srv.requests == []
    r.w.bridge.voicePackInstall()
    assert len(r.srv.requests) == 1
    assert r.made == [] and r.mic.opens == 0 and r.loads == []                   # 安裝不碰麥克風、不載模型
    last = events(r.w, "voicepack")[-1]
    assert last["phase"] == "done" and last["installed"] is True and last["error"] is None
    phases = [e["phase"] for e in events(r.w, "voicepack")]
    assert "starting" in phases and "download" in phases
    assert r.v.caps()["stt"] is True                                               # 裝好才出現語音輸入
    r.v.enable(True)
    speak(r)
    assert r.v.session.state == "preview" and r.v.session.text == "影子在中午最短，因為太陽最高"
    assert len(r.loads) == 1                                                       # 第一次轉寫才載入


def test_failed_install_shows_why_and_the_game_goes_on(qtbot, tmp_path):
    r = rig(qtbot, tmp_path)
    r.srv.kw["fail_after"] = 50
    r.w.bridge.voicePackInstall()
    last = events(r.w, "voicepack")[-1]
    assert last["phase"] == "failed" and last["error"] == "network" and "繼續下載" in last["error_text"]
    assert last["partial_bytes"] > 0 and r.v.caps()["stt"] is False
    r.v.push()
    assert [e for e in r.w.bridge.sent if e["kind"] == "voice"][-1]["caps"]["stt"] is False   # 畫面只留打字，照常可玩
    assert not any(e["kind"] == "toast" and e.get("level") == "error" for e in r.w.bridge.sent)
    r.srv.kw.pop("fail_after")
    r.w.bridge.voicePackInstall()                                                   # 繼續下載
    assert events(r.w, "voicepack")[-1]["phase"] == "done" and r.srv.requests[-1]["range"]


def test_remove_turns_voice_off_and_unloads_the_model(qtbot, tmp_path):
    r = rig(qtbot, tmp_path)
    r.w.bridge.voicePackInstall()
    r.v.enable(True)
    speak(r)
    assert r.v.session.state == "preview"
    r.w.bridge.voicePackRemove()
    assert r.v.caps()["stt"] is False and r.v.on is False and r.stt._engine is None
    assert events(r.w, "voicepack")[-1]["installed"] is False and not (tmp_path / "voice").exists()
    assert [e for e in r.w.bridge.sent if e["kind"] == "voice"][-1]["on"] is False


def test_cancel_from_the_page_stops_and_leaves_nothing(qtbot, tmp_path):
    blob = build_archive()
    r = rig(qtbot, tmp_path, blob)
    r.srv.kw["on_read"] = lambda resp: resp.sent >= 20000 and r.w.bridge.voicePackCancel()
    r.w.bridge.voicePackInstall()
    last = events(r.w, "voicepack")[-1]
    assert last["phase"] == "cancelled" and last["partial_bytes"] == 0 and not (tmp_path / "voice").exists()


# ---------------------------------------------------------------------------- PM-18：四種組合（真的轉接介面）
@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("voice_on,read_on", [(False, False), (True, False), (False, True), (True, True)])
def test_pm18_four_combinations_with_the_real_adapter(qtbot, tmp_path, installed, voice_on, read_on):
    r = rig(qtbot, tmp_path)
    if installed:
        r.w.bridge.voicePackInstall()
    requests = len(r.srv.requests)
    r.v.enable(voice_on)
    r.v.set_read_aloud(read_on)
    r.v.say("村民：為什麼呢？")
    assert r.spk.said == (["村民：為什麼呢？"] if read_on else [])
    speak(r)
    can_listen = voice_on and installed
    assert len(r.srv.requests) == requests                                        # 開關從不觸發下載
    if can_listen:
        assert r.mic.opens == 1 and len(r.loads) == 1 and r.v.session.state == "preview"
    else:
        assert r.made == [] and r.mic.opens == 0 and r.loads == []                # 只開朗讀：不碰麥克風、不載模型
    if read_on and can_listen:
        r.v.press()
        assert r.spk.stops >= 1                                                    # 收音時暫停朗讀
        r.v.cancel("user")
