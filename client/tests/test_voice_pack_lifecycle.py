"""G11 語音套件的生命週期（PM-15，ADR-0002 §11.3；G11 審查 1～6）：
1 移除不卡主執行緒（安裝中拒絕、刪除在背景）；2 先放掉模型再刪、刪不掉要說；3 換上失敗要還原、當掉留下的暫存先收拾；
4 玩家「取消」不留東西、關掉程式保留可續傳的部分；5 中文與空白路徑；6 學校的固定唯讀位置（不靠環境變數）。"""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from client.tests.test_voice_pack import FILES, Resp, Server, build_archive, leftovers, make, spec_for
from client.tests.test_voice_pack_app import SAID_SIMPLIFIED, events, speak, window
from client.tests.test_lab_app import on_island
from client.voice import pack as vp
from client.voice.controller import VoiceController
from client.voice.devices import TranscribeFailed
from client.voice.fakes import FakeMic, FakeSpeaker
from client.voice.pack_ctl import PackController
from client.voice.sherpa_stt import SherpaWhisperTranscriber


def installed(tmp_path, blob, **kw):
    p, srv = make(tmp_path, blob, **kw)
    p.install()
    return p, srv


def put_files(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for k, v in FILES.items():
        (folder / k).write_bytes(v)
    return folder


def live_rig(qtbot, tmp_path, blob=None, gate=None):
    """真的背景執行緒（像正式程式）；gate：下載時卡住，直到 gate.set()。"""
    blob = blob or build_archive()
    w = window(qtbot)
    srv = Server(blob)
    if gate is not None:
        srv.kw["on_read"] = lambda resp: resp.sent >= 20000 and gate.wait(10)
    pack = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob), opener_factory=srv, disk_free=lambda _p: 10 ** 12,
                        school_dir="", machine_dir="")
    stt = SherpaWhisperTranscriber(pack.folder, spec=pack.spec, engine_factory=lambda f: (lambda s: SAID_SIMPLIFIED),
                                   convert_factory=lambda: (lambda t: t))
    clk = {"t": 100.0}
    w.voice = VoiceController(w, mic_factory=lambda: FakeMic(chunks=[b"\x11\x22" * 800] * 50), transcriber=stt,
                              speaker_factory=lambda: FakeSpeaker(zh_tw=True), clock=lambda: clk["t"],
                              run=lambda job, done: done(job()))
    w.voice_pack = PackController(pack, w.bridge.emit_event, w.voice.pack_changed, stt=stt, parent=w)
    on_island(w)
    return SimpleNamespace(w=w, v=w.voice, pc=w.voice_pack, pack=pack, srv=srv, stt=stt, clk=clk)


def last(r):
    return events(r.w, "voicepack")[-1]


def timed(fn) -> float:
    t0 = time.monotonic()
    fn()
    return time.monotonic() - t0


# ---------------------------------------------------------------------------- 1. 移除不卡主執行緒
def test_remove_while_installing_is_refused_at_once_and_the_install_carries_on(qtbot, tmp_path):
    gate = threading.Event()
    r = live_rig(qtbot, tmp_path, gate=gate)
    r.w.bridge.voicePackInstall()
    qtbot.waitUntil(lambda: r.pack.partial_bytes() >= 10000, timeout=5000)
    try:
        took = timed(r.w.bridge.voicePackRemove)
        took += timed(r.w.bridge.voicePackRemove)                 # 網頁連按也一樣
        assert took < 0.5                                           # 不等安裝（下載的逾時是 30 秒）
        assert r.pack.partial_bytes() >= 10000 and r.pc.running()
    finally:
        gate.set()
    qtbot.waitUntil(lambda: last(r)["phase"] == "done", timeout=10000)
    assert last(r)["installed"] is True


def test_pack_remove_never_waits_for_a_running_install(tmp_path):
    gate = threading.Event()
    blob = build_archive()
    p, srv = make(tmp_path, blob)
    srv.kw["on_read"] = lambda resp: resp.sent >= 20000 and gate.wait(10)
    t = threading.Thread(target=lambda: _swallow(p.install), daemon=True)
    t.start()
    for _ in range(200):
        if p.partial_bytes() >= 10000:
            break
        time.sleep(0.01)
    try:
        t0 = time.monotonic()
        with pytest.raises(vp.PackError) as e:
            p.remove()
        assert time.monotonic() - t0 < 0.5 and e.value.code == "busy"
        assert p.partial_bytes() >= 10000
    finally:
        gate.set()
        t.join(10)


def _swallow(fn):
    try:
        fn()
    except vp.PackError:
        pass


def test_remove_deletes_off_the_main_thread_and_never_waits_for_a_transcription(qtbot, tmp_path):
    r = live_rig(qtbot, tmp_path)
    r.w.bridge.voicePackInstall()
    qtbot.waitUntil(lambda: last(r)["phase"] == "done", timeout=10000)
    r.v.enable(True)
    speak(r)
    assert r.stt._engine is not None
    seen = {}
    real_remove = r.pack.remove

    def remove():
        seen["thread"] = threading.current_thread() is threading.main_thread()
        seen["engine"] = r.stt._engine
        real_remove()
    r.pack.remove = remove
    r.stt._lock.acquire()                                            # 一次轉寫還沒結束
    try:
        took = timed(r.w.bridge.voicePackRemove)
        assert took < 0.5 and r.v.caps()["stt"] is False and r.v.on is False
        assert last(r)["phase"] == "removing"
        assert (tmp_path / "voice").exists()                         # 還沒刪：先等模型放掉
    finally:
        r.stt._lock.release()
    qtbot.waitUntil(lambda: last(r)["phase"] == "idle", timeout=10000)
    assert seen == {"thread": False, "engine": None}                 # 背景刪；刪之前模型已放掉
    assert not (tmp_path / "voice").exists() and last(r)["installed"] is False


def test_done_is_shown_only_after_voice_can_be_used(qtbot, tmp_path):
    """背景回報的最後一筆進度（done）先到、安裝還沒收尾：畫面不能先說裝好了（這時按語音還不會動）。"""
    r = live_rig(qtbot, tmp_path)
    r.pc.start = lambda job: None                                    # 不真的跑：自己照順序送訊號
    r.pc.install()
    r.pc._on_progress("extract", 5, 10)
    r.pc._on_progress("done", 10, 10)
    assert last(r)["phase"] != "done" and r.pc.running()
    r.pc._on_finished("")
    assert last(r)["phase"] == "done" and not r.pc.running()


# ---------------------------------------------------------------------------- 2. 刪不掉（Windows 開著的檔）要說出來
def test_a_file_that_cannot_be_deleted_is_reported_not_hidden(tmp_path, monkeypatch):
    blob = build_archive()
    p, _ = installed(tmp_path, blob)
    real_unlink = os.unlink

    def locked(path, *a, **kw):
        if str(path).endswith("dec.onnx"):
            raise PermissionError(32, "in use")
        return real_unlink(path, *a, **kw)
    monkeypatch.setattr(os, "unlink", locked)
    with pytest.raises(vp.PackError) as e:
        p.remove()
    assert e.value.code == "remove" and "關閉" in vp.ERROR_TEXT["remove"]
    assert p.describe()["leftover"] is True
    monkeypatch.setattr(os, "unlink", real_unlink)
    p.remove()
    assert not (tmp_path / "voice").exists() and p.describe()["leftover"] is False


def test_a_failed_remove_leaves_the_folder_openable_so_the_next_one_can_work(tmp_path, monkeypatch):
    """CI（一般使用者）抓到：刪不掉時把資料夾改成 0600，少了進入權限，之後怎麼按「移除」都失敗。root 看不出來，所以直接看權限。"""
    p, _ = installed(tmp_path, build_archive())
    real_unlink = os.unlink

    def locked(path, *a, **kw):
        if str(path).endswith("dec.onnx"):
            raise PermissionError(32, "in use")
        return real_unlink(path, *a, **kw)
    monkeypatch.setattr(os, "unlink", locked)
    with pytest.raises(vp.PackError):
        p.remove()
    assert p.final_dir.stat().st_mode & 0o700 == 0o700
    monkeypatch.setattr(os, "unlink", real_unlink)
    p.final_dir.chmod(0o600)                                         # 舊版留下的壞權限也救得回來
    p.remove()
    assert not (tmp_path / "voice").exists()


def test_app_shows_the_remove_error_and_keeps_offering_remove(qtbot, tmp_path, monkeypatch):
    r = live_rig(qtbot, tmp_path)
    r.w.bridge.voicePackInstall()
    qtbot.waitUntil(lambda: last(r)["phase"] == "done", timeout=10000)
    real_unlink = os.unlink
    monkeypatch.setattr(os, "unlink", lambda path, *a, **kw: (_ for _ in ()).throw(PermissionError(32, "in use"))
                        if str(path).endswith("dec.onnx") else real_unlink(path, *a, **kw))
    r.w.bridge.voicePackRemove()
    qtbot.waitUntil(lambda: last(r)["phase"] not in ("removing",), timeout=10000)
    ev = last(r)
    assert ev["phase"] == "failed" and ev["error"] == "remove" and ev["error_text"] and ev["leftover"] is True
    assert r.v.caps()["stt"] is False                                 # 刪到一半的套件不再使用


# ---------------------------------------------------------------------------- 3. 換上失敗要還原；當掉留下的先收拾
def test_failed_swap_puts_the_old_install_back(tmp_path, monkeypatch):
    blob = build_archive()
    p, _ = installed(tmp_path, blob)
    real_replace = os.replace

    def flaky(src, dst):
        if Path(src).name == ".staging":
            raise PermissionError(5, "denied")
        return real_replace(src, dst)
    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(vp.PackError):
        p.install()
    assert p.folder() == p.final_dir and vp.files_present(p.final_dir, p.spec)
    assert not (p.base / ".old").exists() and not (p.base / ".staging").exists()


def test_crash_leftovers_are_recovered_before_the_free_space_check(tmp_path):
    blob = build_archive()
    p, _ = installed(tmp_path, blob)
    os.replace(p.final_dir, p.base / ".old")                         # 當掉在兩次搬移之間
    put_files(p.base / ".staging")
    (p.base / ".staging" / "junk").write_bytes(b"x" * 1000)
    seen = {}

    def free(_p):
        seen.update(staging=(p.base / ".staging").exists(), old=(p.base / ".old").exists(),
                    final=vp.files_present(p.final_dir, p.spec))
        return 0
    p.disk_free = free
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "space"
    assert seen == {"staging": False, "old": False, "final": True}  # 先收拾、把舊的放回去，再算空間
    assert p.folder() == p.final_dir


# ---------------------------------------------------------------------------- 4. 取消不留東西；關程式保留續傳
def test_player_cancel_leaves_nothing_but_closing_keeps_the_partial_for_resume(tmp_path):
    blob = build_archive()
    p, srv = make(tmp_path, blob)
    srv.kw["on_read"] = lambda resp: resp.sent >= 20000 and p.pause()
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "paused"
    kept = p.partial_bytes()
    assert 20000 <= kept < len(blob) and not (p.base / ".staging").exists()
    srv.kw.pop("on_read")
    p.install()                                                      # 下次開程式：從斷點接著下載
    assert srv.requests[-1]["range"] == f"bytes={kept}-" and p.folder() == p.final_dir


def test_closing_the_window_pauses_instead_of_cancelling(qtbot, monkeypatch, tmp_path):
    calls = []
    w = window(qtbot)
    w.voice_pack = SimpleNamespace(cancel=lambda: calls.append("cancel"), pause=lambda: calls.append("pause"))
    w.close()
    assert calls == ["pause"]


# ---------------------------------------------------------------------------- 5. 中文與空白路徑
@pytest.mark.parametrize("sub", ["王小明 的資料/AppData/Feynruta", "Program Files/飛 路"])
def test_install_and_load_from_a_non_ascii_path_with_spaces(tmp_path, sub):
    blob = build_archive()
    base = tmp_path / sub / "voice"
    p = vp.VoicePack(base=base, spec=spec_for(blob), opener_factory=Server(blob), disk_free=lambda _p: 10 ** 12,
                     school_dir="", machine_dir="")
    p.install()
    got = []
    t = SherpaWhisperTranscriber(p.folder, spec=p.spec, engine_factory=lambda f: got.append(f) or (lambda s: "好"),
                                 convert_factory=lambda: (lambda x: x))
    assert t.transcribe(b"\0\0" * 160) == "好" and got == [p.final_dir]
    p.remove()
    assert not base.exists()


def test_runtime_libraries_open_files_under_non_ascii_paths(tmp_path):
    from client.voice.selftest import probe_paths
    out = probe_paths(tmp_path / "語音 測試")
    assert out == {"opencc_path": "ok", "sherpa_path": "ok"}, out
    assert not (tmp_path / "語音 測試").exists()                       # 自我檢查用完就清掉


# ---------------------------------------------------------------------------- 6. 學校：固定的唯讀位置（不靠環境變數）
def test_default_machine_wide_folder_per_os():
    assert vp.default_machine_dir("win32", {"ProgramData": r"C:\ProgramData"}) == \
        PureWindowsPath(r"C:\ProgramData\Feynruta\voice\sherpa-onnx-whisper-base")
    assert vp.default_machine_dir("darwin", {}) == Path("/Library/Application Support/Feynruta/voice/sherpa-onnx-whisper-base")
    assert vp.default_machine_dir("win32", {}) is None                 # 沒有 ProgramData：不猜


def test_machine_folder_is_used_without_any_variable_and_never_removed(tmp_path):
    blob = build_archive()
    machine = put_files(tmp_path / "Library" / "Application Support" / "Feynruta" / "voice" / "tiny-pack")
    p = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob), opener_factory=Server(blob), disk_free=lambda _p: 10 ** 12,
                     school_dir="", machine_dir=str(machine))
    d = p.describe()
    assert p.folder() == machine and d["installed"] and d["school"] and d["machine_dir"] == str(machine)
    p.remove()
    assert sorted(x.name for x in machine.iterdir()) == sorted(FILES)


def test_variable_wins_over_the_machine_folder_and_a_tampered_machine_folder_never_loads(tmp_path):
    blob = build_archive()
    machine = put_files(tmp_path / "machine")
    env = put_files(tmp_path / "env")
    p = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob), school_dir=str(env), machine_dir=str(machine))
    assert p.folder() == env
    p2 = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob), school_dir="", machine_dir=str(machine))
    data = bytearray((machine / "dec.onnx").read_bytes())
    data[0] ^= 1
    (machine / "dec.onnx").write_bytes(bytes(data))
    t = SherpaWhisperTranscriber(p2.folder, spec=p2.spec, engine_factory=lambda f: pytest.fail("loaded a tampered pack"))
    with pytest.raises(TranscribeFailed):
        t.transcribe(b"\0\0" * 160)
    assert t.available() is False
