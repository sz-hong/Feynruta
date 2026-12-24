"""G11 語音套件（PM-15、ADR-0002 §11）與轉寫轉接（ADR-0002 §4 第 1 點）。不連網、不載真模型：
小的假套件（同樣的格式：tar.bz2、一個資料夾、要留下的檔＋清單內但用不到的檔），由假的 HTTPS 開啟器送出。

安全（PM-15）：只走釘住的 HTTPS、大小上限、整包與每檔 SHA-256、解壓縮不穿越路徑、不接受連結／裝置／清單外的檔、
原子搬移；取消不留東西、失敗可續傳或清掉重來、先查空間、可移除、學校唯讀資料夾同樣驗雜湊；安裝不碰麥克風。
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import stat
import tarfile
import threading
from pathlib import Path

import pytest

from client.voice import pack as vp
from client.voice.devices import TranscribeFailed
from client.voice.sherpa_stt import SherpaWhisperTranscriber, pcm16_to_floats

ROOT = "tiny-pack"
import random
_R = random.Random(11)
FILES = {"enc.onnx": _R.randbytes(30000), "dec.onnx": _R.randbytes(50000), "tokens.txt": "影子 最短\n".encode() * 50}   # 壓不小（續傳要有東西可接）
EXTRA = {"test_wavs/0.wav": b"RIFF" + b"\0" * 400}


def build_archive(members=None, extra_tar=None) -> bytes:
    """members：name → bytes（None＝目錄）；extra_tar(tf)：額外加入惡意成員。"""
    if members is None:
        members = {ROOT: None, **{f"{ROOT}/{k}": v for k, v in FILES.items()}, f"{ROOT}/test_wavs": None,
                   **{f"{ROOT}/{k}": v for k, v in EXTRA.items()}}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
        for name, data in members.items():
            ti = tarfile.TarInfo(name)
            if data is None:
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tf.addfile(ti)
            else:
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        if extra_tar:
            extra_tar(tf)
    return buf.getvalue()


def spec_for(blob: bytes, url="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/tiny-pack.tar.bz2"):
    members = {ROOT: -1, f"{ROOT}/test_wavs": -1, **{f"{ROOT}/{k}": len(v) for k, v in FILES.items()},
               **{f"{ROOT}/{k}": len(v) for k, v in EXTRA.items()}}
    return vp.PackSpec(version="tiny-pack@test", url=url, hosts=("github.com", "release-assets.githubusercontent.com"),
                       archive_size=len(blob), archive_sha256=hashlib.sha256(blob).hexdigest(), root=ROOT,
                       files=tuple(vp.PackFile(k, len(v), hashlib.sha256(v).hexdigest()) for k, v in FILES.items()),
                       members=members)


class Resp(io.BytesIO):
    def __init__(self, data: bytes, status=200, url="https://release-assets.githubusercontent.com/x", fail_after=None,
                 on_read=None):
        super().__init__(data)
        self.status, self._url, self.fail_after, self.on_read, self.sent = status, url, fail_after, on_read, 0

    def geturl(self):
        return self._url

    def read(self, n=-1):
        if self.on_read:
            self.on_read(self)
        if self.fail_after is not None and self.sent >= self.fail_after:
            raise ConnectionResetError("cut")
        chunk = super().read(min(n, 1000) if n and n > 0 else n)
        self.sent += len(chunk)
        return chunk


class Server:
    """假的 HTTPS 開啟器：記錄每個請求（含 Range）。"""

    def __init__(self, blob: bytes, **kw) -> None:
        self.blob, self.kw, self.requests = blob, kw, []
        self.range_ok = kw.pop("range_ok", True)
        self.body = kw.pop("body", None)

    def __call__(self, hosts):
        server = self

        class Opener:
            def open(self, req, timeout=None):
                rng = req.get_header("Range")
                server.requests.append({"url": req.full_url, "range": rng})
                data = server.body if server.body is not None else server.blob
                if rng and server.range_ok:
                    start = int(rng.split("=")[1].rstrip("-"))
                    return Resp(data[start:], status=206, **server.kw)
                return Resp(data, status=200, **server.kw)
        return Opener()


def leftovers(base: Path) -> list:
    return sorted(str(p.relative_to(base)) for p in base.rglob("*")) if base.exists() else []


@pytest.fixture
def blob():
    return build_archive()


def make(tmp_path, blob, server=None, free=10 ** 12, school=""):
    srv = server or Server(blob)
    p = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob), opener_factory=srv, disk_free=lambda _p: free, school_dir=school, machine_dir="")
    return p, srv


# ---------------------------------------------------------------------------- 安裝前說明、只有按下才下載
def test_describe_shows_download_size_space_and_offline_install_without_downloading(tmp_path, blob):
    p, srv = make(tmp_path, blob)
    d = p.describe()
    assert d["installed"] is False and d["download_bytes"] == len(blob)
    assert d["need_bytes"] >= len(blob) + sum(len(v) for v in FILES.values())
    assert d["install_bytes"] == sum(len(v) for v in FILES.values())
    assert d["source"].startswith("https://github.com/") and d["env"] == "FEYNRUTA_VOICE_PACK_DIR"
    assert srv.requests == [] and not (tmp_path / "voice").exists()


def test_install_verifies_then_moves_into_place_read_only_with_nothing_left_over(tmp_path, blob):
    p, srv = make(tmp_path, blob)
    seen = []
    final = p.install(lambda phase, done, total: seen.append(phase))
    assert final == p.final_dir and p.folder() == final
    assert sorted(x.name for x in final.iterdir()) == sorted(FILES)                 # 只留需要的檔（清單內的測試音檔沒寫出）
    for name, data in FILES.items():
        f = final / name
        assert f.read_bytes() == data and not (f.stat().st_mode & stat.S_IWUSR)    # 唯讀
    assert leftovers(tmp_path / "voice") == sorted(["tiny-pack", *(f"tiny-pack/{k}" for k in FILES)])
    assert {"download", "verify", "extract", "done"} <= set(seen)
    assert len(srv.requests) == 1 and srv.requests[0]["url"] == p.spec.url


def test_free_space_is_checked_before_any_request(tmp_path, blob):
    p, srv = make(tmp_path, blob, free=len(blob))
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "space" and srv.requests == []


# ---------------------------------------------------------------------------- 取消、續傳、清掉重來、移除
def test_cancel_during_download_leaves_nothing_behind(tmp_path, blob):
    holder = {}
    srv = Server(blob, on_read=lambda r: r.sent >= 20000 and holder["p"].cancel())
    p, _ = make(tmp_path, blob, server=srv)
    holder["p"] = p
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "cancelled"
    assert not (tmp_path / "voice").exists()


def test_network_failure_keeps_the_partial_file_and_resumes_with_range(tmp_path, blob):
    srv = Server(blob, fail_after=len(blob) // 2)
    p, _ = make(tmp_path, blob, server=srv)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "network" and 0 < p.partial_bytes() < len(blob)
    have = p.partial_bytes()
    srv.kw.pop("fail_after")
    p.install()
    assert srv.requests[-1]["range"] == f"bytes={have}-" and p.folder() is not None
    assert p.partial_bytes() == 0


def test_resume_restarts_cleanly_when_the_server_ignores_range(tmp_path, blob):
    srv = Server(blob, fail_after=len(blob) // 3)
    p, _ = make(tmp_path, blob, server=srv)
    with pytest.raises(vp.PackError):
        p.install()
    srv.kw.pop("fail_after")
    srv.range_ok = False
    p.install()
    assert (p.final_dir / "enc.onnx").read_bytes() == FILES["enc.onnx"]


def test_hash_mismatch_drops_the_download_then_a_clean_restart_works(tmp_path, blob):
    bad = bytearray(blob)
    bad[len(bad) // 2] ^= 0xFF
    srv = Server(blob, body=bytes(bad))
    p, _ = make(tmp_path, blob, server=srv)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "hash" and p.partial_bytes() == 0 and p.folder() is None
    assert not p.final_dir.exists()
    srv.body = None
    p.install()
    assert p.folder() == p.final_dir


def test_size_limit_stops_a_download_that_is_too_large(tmp_path, blob):
    srv = Server(blob, body=blob + b"x" * 5000)
    p, _ = make(tmp_path, blob, server=srv)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "size" and p.partial_bytes() == 0 and p.folder() is None


def test_remove_deletes_installed_and_partial_files(tmp_path, blob):
    p, srv = make(tmp_path, blob)
    p.install()
    p.remove()
    assert p.folder() is None and not (tmp_path / "voice").exists()
    srv.kw["fail_after"] = 100
    with pytest.raises(vp.PackError):
        p.install()
    p.remove()
    assert not (tmp_path / "voice").exists()


# ---------------------------------------------------------------------------- 只走釘住的 HTTPS
@pytest.mark.parametrize("url", ["http://github.com/k2-fsa/x.tar.bz2", "https://evil.example/x.tar.bz2",
                                 "file:///etc/passwd", "ftp://github.com/x"])
def test_only_the_pinned_https_url_is_used(tmp_path, blob, url):
    srv = Server(blob)
    p = vp.VoicePack(base=tmp_path / "voice", spec=spec_for(blob, url=url), opener_factory=srv, disk_free=lambda _p: 10 ** 12)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "url" and srv.requests == []


def test_a_response_that_ends_on_another_host_is_refused(tmp_path, blob):
    srv = Server(blob, url="https://evil.example/x")
    p, _ = make(tmp_path, blob, server=srv)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "url" and p.partial_bytes() == 0 and p.folder() is None


@pytest.mark.parametrize("newurl", ["http://release-assets.githubusercontent.com/x", "https://evil.example/x"])
def test_redirects_may_only_go_to_pinned_https_hosts(newurl):
    import urllib.request
    h = vp._PinnedRedirect(("github.com", "release-assets.githubusercontent.com"))
    req = urllib.request.Request("https://github.com/k2-fsa/x")
    with pytest.raises(vp.PackError) as e:
        h.redirect_request(req, None, 302, "Found", {}, newurl)
    assert e.value.code == "url"
    ok = h.redirect_request(req, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/x")
    assert ok is not None and ok.full_url.startswith("https://release-assets.githubusercontent.com/")


def test_real_opener_has_no_plain_http_file_or_ftp_handler():
    import urllib.request
    op = vp.https_opener(("github.com",))
    kinds = {type(h) for h in op.handlers}
    assert urllib.request.FileHandler not in kinds and urllib.request.FTPHandler not in kinds
    assert urllib.request.DataHandler not in kinds


# ---------------------------------------------------------------------------- 安全解壓縮
def _add(tf, name, data=b"x", kind=tarfile.REGTYPE, link=""):
    ti = tarfile.TarInfo(name)
    ti.type, ti.linkname = kind, link
    ti.size = len(data) if kind == tarfile.REGTYPE else 0
    tf.addfile(ti, io.BytesIO(data) if kind == tarfile.REGTYPE else None)


@pytest.mark.parametrize("evil", [
    lambda tf: _add(tf, "../escaped.txt"),
    lambda tf: _add(tf, f"{ROOT}/../../escaped.txt"),
    lambda tf: _add(tf, "/tmp/escaped-abs.txt"),
    lambda tf: _add(tf, f"{ROOT}/link", kind=tarfile.SYMTYPE, link="/etc/passwd"),
    lambda tf: _add(tf, f"{ROOT}/hard", kind=tarfile.LNKTYPE, link=f"{ROOT}/enc.onnx"),
    lambda tf: _add(tf, f"{ROOT}/fifo", kind=tarfile.FIFOTYPE),
    lambda tf: _add(tf, f"{ROOT}/dev", kind=tarfile.CHRTYPE),
    lambda tf: _add(tf, f"{ROOT}/surprise.py", b"print('x')"),
], ids=["dotdot", "dotdot-inside", "absolute", "symlink", "hardlink", "fifo", "device", "unexpected"])
def test_unsafe_or_unexpected_archive_members_are_refused(tmp_path, evil):
    good = build_archive()
    bad = build_archive(extra_tar=evil)
    spec = spec_for(good)
    spec = vp.PackSpec(**{**spec.__dict__, "archive_size": len(bad), "archive_sha256": hashlib.sha256(bad).hexdigest()})
    p = vp.VoicePack(base=tmp_path / "voice", spec=spec, opener_factory=Server(bad), disk_free=lambda _p: 10 ** 12)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "archive"
    assert p.folder() is None and not p.final_dir.exists() and not (tmp_path / "voice" / ".staging").exists()
    assert not (tmp_path / "escaped.txt").exists() and not Path("/tmp/escaped-abs.txt").exists()


def test_a_member_with_the_wrong_size_or_content_is_refused(tmp_path):
    members = {ROOT: None, **{f"{ROOT}/{k}": v for k, v in FILES.items()}, f"{ROOT}/test_wavs": None,
               **{f"{ROOT}/{k}": v for k, v in EXTRA.items()}}
    members[f"{ROOT}/enc.onnx"] = b"F" * len(FILES["enc.onnx"])               # 同大小、內容不同
    bad = build_archive(members)
    spec = spec_for(build_archive())
    spec = vp.PackSpec(**{**spec.__dict__, "archive_size": len(bad), "archive_sha256": hashlib.sha256(bad).hexdigest()})
    p = vp.VoicePack(base=tmp_path / "voice", spec=spec, opener_factory=Server(bad), disk_free=lambda _p: 10 ** 12)
    with pytest.raises(vp.PackError) as e:
        p.install()
    assert e.value.code == "hash" and p.folder() is None and not p.final_dir.exists()


def test_the_pinned_spec_matches_the_official_asset_listing():
    s = vp.WHISPER_BASE
    assert s.url == "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2"
    assert all(len(f.sha256) == 64 and int(f.sha256, 16) for f in s.files) and len(s.archive_sha256) == 64
    assert {f"{s.root}/{f.name}" for f in s.files} <= set(s.members)
    assert all(s.members[f"{s.root}/{f.name}"] == f.size for f in s.files)
    assert s.install_size < 170 * vp.MiB and s.archive_size < 210 * vp.MiB


# ---------------------------------------------------------------------------- 學校預先部署（唯讀資料夾）與轉寫轉接
def school_folder(tmp_path, tamper=False) -> Path:
    d = tmp_path / "school"
    d.mkdir()
    for k, v in FILES.items():
        (d / k).write_bytes(v if not (tamper and k == "dec.onnx") else b"X" * len(v))
        os.chmod(d / k, 0o444)
    os.chmod(d, 0o555)
    return d


def transcriber(p, loads):
    def engine(folder):
        loads.append(folder)
        return lambda samples: "影子在中午最短，因为太阳最高"
    return SherpaWhisperTranscriber(p.folder, spec=p.spec, engine_factory=engine,
                                    convert_factory=lambda: (lambda t: t.replace("为", "為").replace("阳", "陽")))


def test_school_folder_is_used_read_only_and_verified_before_the_model_loads(tmp_path, blob):
    d = school_folder(tmp_path)
    p, srv = make(tmp_path, blob, school=str(d))
    loads: list = []
    t = transcriber(p, loads)
    assert p.describe()["installed"] and p.describe()["school"] and p.folder() == d
    assert t.available() and loads == []                                       # available() 不載模型
    assert t.transcribe(b"\x00\x01" * 1600) == "影子在中午最短，因為太陽最高"        # s2twp 轉換
    t.transcribe(b"\x00\x01" * 1600)
    assert loads == [d] and srv.requests == []                                 # 只載一次、不下載
    p.remove()
    assert d.exists() and sorted(x.name for x in d.iterdir()) == sorted(FILES)   # 學校的資料夾不動


def test_a_tampered_folder_never_loads_and_stays_unavailable(tmp_path, blob):
    d = school_folder(tmp_path, tamper=True)
    p, _ = make(tmp_path, blob, school=str(d))
    loads: list = []
    t = transcriber(p, loads)
    assert t.available()                                                      # 大小對（快速檢查）
    with pytest.raises(TranscribeFailed):
        t.transcribe(b"\x00\x01" * 1600)
    assert loads == [] and not t.available()


def test_missing_pack_is_unavailable_and_never_loads(tmp_path, blob):
    p, _ = make(tmp_path, blob)
    loads: list = []
    t = transcriber(p, loads)
    assert not t.available()
    with pytest.raises(TranscribeFailed):
        t.transcribe(b"\x00\x01" * 1600)
    assert loads == []


def test_transcriber_logs_no_audio_or_text(tmp_path, blob, caplog):
    d = school_folder(tmp_path)
    p, _ = make(tmp_path, blob, school=str(d))
    t = transcriber(p, [])
    with caplog.at_level(logging.DEBUG):
        out = t.transcribe(b"\x10\x20" * 1600)
    text = " ".join(r.getMessage() for r in caplog.records)
    assert out and out not in text and "影子" not in text and "\\x10" not in text


def test_pcm16_to_floats_without_numpy():
    f = pcm16_to_floats(b"\x00\x80\xff\x7f\x00\x00")
    assert list(f) == pytest.approx([-1.0, 32767 / 32768, 0.0])
