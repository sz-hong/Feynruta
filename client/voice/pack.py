"""語音套件（PM-15、ADR-0002 §4 第 4 點與 §11）：多語 Whisper base（sherpa-onnx 匯出、int8）＋詞表。

- 只有玩家按「安裝」才下載；安裝前畫面先顯示下載量、所需空間與離線安裝方式（describe()）。
- 只從釘住的 HTTPS 網址下載（轉址也只能到釘住的主機、只能 HTTPS），超過釘住的大小就停；整包 SHA-256 相符才解開。
- 解壓縮只認釘住的檔案清單：路徑穿越、絕對路徑、連結、裝置檔、清單外的檔案或大小不符 → 整包拒絕。
  只寫出需要的三個檔（其他成員只讀過、不寫），每個檔寫出時同時算 SHA-256；全部相符才原子性地搬到定位。
- 先檢查可用空間；可以取消（不留任何東西）；網路中斷可以續傳；雜湊不符就清掉重來；可以移除。
- 學校預先部署：FEYNRUTA_VOICE_PACK_DIR 指向唯讀資料夾（三個檔直接放在裡面），使用前一樣比對 SHA-256。
- 這裡不碰麥克風、不載模型；缺件或安裝失敗只讓語音按鈕不出現，遊戲照常。
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import sys
import tarfile
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Callable, Optional

log = logging.getLogger("feynruta.client.voice")

ENV_DIR = "FEYNRUTA_VOICE_PACK_DIR"
MiB = 1024 * 1024


@dataclass(frozen=True)
class PackFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class PackSpec:
    """釘住的來源（k2-fsa/sherpa-onnx 官方 GitHub release「asr-models」）。雜湊是 2026-12-24 從官方檔案算的。"""
    version: str
    url: str
    hosts: tuple                       # 允許的主機（github.com 會轉址到 release-assets）
    archive_size: int
    archive_sha256: str
    root: str                          # 壓縮檔裡的資料夾
    files: tuple                       # 要留下的檔（PackFile）
    members: dict = field(default_factory=dict)   # 壓縮檔裡全部成員 → 大小（目錄為 -1）；清單外的一律拒絕

    @property
    def install_size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def need_free(self) -> int:
        """安裝時需要的可用空間：壓縮檔＋解開的檔＋一點餘裕。"""
        return self.archive_size + self.install_size + 16 * MiB


WHISPER_BASE = PackSpec(
    version="sherpa-onnx-whisper-base@asr-models-2024-10-02",
    url="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2",
    hosts=("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"),
    archive_size=207557382,
    archive_sha256="911b2083efd7c0dca2ac3b358b75222660dc09fb716d64fbfc417ba6c99ff3de",
    root="sherpa-onnx-whisper-base",
    files=(
        PackFile("base-encoder.int8.onnx", 29120534, "0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11"),
        PackFile("base-decoder.int8.onnx", 130672026, "9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d"),
        PackFile("base-tokens.txt", 816730, "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126"),
    ),
    members={
        "sherpa-onnx-whisper-base": -1,
        "sherpa-onnx-whisper-base/base-decoder.onnx": 196548998,
        "sherpa-onnx-whisper-base/base-decoder.int8.onnx": 130672026,
        "sherpa-onnx-whisper-base/base-encoder.onnx": 95087154,
        "sherpa-onnx-whisper-base/base-encoder.int8.onnx": 29120534,
        "sherpa-onnx-whisper-base/test_wavs": -1,
        "sherpa-onnx-whisper-base/base-tokens.txt": 816730,
        "sherpa-onnx-whisper-base/test_wavs/8k.wav": 77244,
        "sherpa-onnx-whisper-base/test_wavs/0.wav": 212044,
        "sherpa-onnx-whisper-base/test_wavs/1.wav": 534924,
        "sherpa-onnx-whisper-base/test_wavs/trans.txt": 449,
    },
)


class PackError(RuntimeError):
    """code：space／network／size／hash／archive／cancelled／io／url"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


ERROR_TEXT = {
    "space": "磁碟空間不夠，請清出空間後再試。",
    "network": "下載中斷了，可以按「繼續下載」接著下載。",
    "size": "下載的檔案大小不對，已清掉，請重新下載。",
    "hash": "下載的檔案驗證不符，已清掉，請重新下載。",
    "archive": "語音套件的內容不對，已清掉，請重新下載。",
    "url": "下載來源不對，已停止。",
    "io": "寫入語音套件時出錯，已清掉，請再試一次。",
    "cancelled": "已取消，沒有留下任何檔案。",
    "paused": "上次沒下載完，可以按「繼續下載」接著下載。",
    "busy": "正在安裝，請等安裝結束或先按「取消安裝」。",
    "remove": "有些檔案刪不掉（可能正在使用），請關閉遊戲後再開，再按一次「移除」。",
}


def default_base() -> Path:
    """使用者資料夾（不需要系統權限）。"""
    try:
        from PySide6.QtCore import QStandardPaths
        loc = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        if loc:
            return Path(loc) / "voice"
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / ".feynruta" / "voice"


def default_machine_dir(platform: Optional[str] = None, env: Optional[dict] = None):
    """學校預先部署的固定位置（整台電腦共用、唯讀；不需要環境變數，從 Finder／開始選單開啟也找得到）。
    Windows：%ProgramData%\\Feynruta\\voice\\sherpa-onnx-whisper-base；macOS：/Library/Application Support/Feynruta/voice/…；
    Linux：/usr/share/feynruta/voice/…。"""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    leaf = WHISPER_BASE.root
    if platform.startswith("win"):
        pd = env.get("ProgramData") or env.get("PROGRAMDATA")
        cls = Path if sys.platform.startswith("win") else PureWindowsPath      # 在其他系統上只算路徑（測試用）
        return cls(pd, "Feynruta", "voice", leaf) if pd else None
    if platform == "darwin":
        return Path("/Library/Application Support/Feynruta/voice") / leaf
    return Path("/usr/share/feynruta/voice") / leaf


def sha256_file(path: Path, cancel: Optional[threading.Event] = None) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            if cancel is not None and cancel.is_set():
                raise PackError("cancelled")
            h.update(block)
    return h.hexdigest()


def files_present(folder: Path, spec: PackSpec = WHISPER_BASE) -> bool:
    """快速檢查（不讀內容）：三個檔都在、大小正確。真正的 SHA-256 在載入前比對（transcriber）。"""
    try:
        return all((Path(folder) / f.name).is_file() and (Path(folder) / f.name).stat().st_size == f.size for f in spec.files)
    except OSError:
        return False


def verify_folder(folder: Path, spec: PackSpec = WHISPER_BASE) -> bool:
    if not files_present(folder, spec):
        return False
    try:
        return all(sha256_file(Path(folder) / f.name) == f.sha256 for f in spec.files)
    except (OSError, PackError):
        return False


# ---------------------------------------------------------------------------- 下載（只走釘住的 HTTPS）
class _PinnedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: tuple) -> None:
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or (u.hostname or "") not in self.hosts:
            raise PackError("url", "redirect outside the pinned hosts")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_opener(hosts: tuple):
    """只允許 HTTPS：自己組 OpenerDirector，不放 http、file、ftp、data 處理器（build_opener 會預設加上它們）。
    代理照系統設定（ProxyHandler）；https 經代理走 CONNECT，仍由 HTTPSHandler 驗憑證。"""
    op = urllib.request.OpenerDirector()
    for h in (urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(), _PinnedRedirect(hosts),
              urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        op.add_handler(h)
    return op


def _check_url(url: str, hosts: tuple) -> None:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or (u.hostname or "") not in hosts:
        raise PackError("url", "not a pinned https url")


Progress = Callable[[str, int, int], None]           # (階段, 已完成, 總量)


class VoicePack:
    """一台電腦上的語音套件：狀態、安裝、取消、移除。install() 在背景執行緒跑。"""

    def __init__(self, base: Optional[Path] = None, spec: PackSpec = WHISPER_BASE,
                 opener_factory: Optional[Callable[[tuple], object]] = None,
                 disk_free: Optional[Callable[[Path], int]] = None, school_dir: Optional[str] = None,
                 machine_dir: Optional[str] = None) -> None:
        self.base = Path(base) if base is not None else default_base()
        self.spec = spec
        self.opener_factory = opener_factory or https_opener
        self.disk_free = disk_free or (lambda p: shutil.disk_usage(p).free)
        self.school_dir = school_dir if school_dir is not None else os.environ.get(ENV_DIR, "")
        if machine_dir is None:
            m = default_machine_dir()
            machine_dir = str(m) if m is not None else ""
        self.machine_dir = machine_dir
        self.cancel_flag = threading.Event()
        self.pause_flag = threading.Event()            # 關程式：停下但保留下載到一半的檔（下次續傳）
        self.busy = threading.Lock()

    # ------------------------------------------------------------ 位置
    @property
    def final_dir(self) -> Path:
        return self.base / self.spec.version.split("@")[0]

    @property
    def part_path(self) -> Path:
        return self.base / ".download" / (self.spec.url.rsplit("/", 1)[-1] + ".part")

    def _staging(self) -> Path:
        return self.base / ".staging"

    def schools(self) -> list:
        """學校預先部署（唯讀、不會被移除）：環境變數優先，再來是整台電腦共用的固定位置。"""
        return [Path(d) for d in (self.school_dir, self.machine_dir) if d]

    def school(self) -> Optional[Path]:
        for s in self.schools():
            if files_present(s, self.spec):
                return s
        return None

    def folder(self) -> Optional[Path]:
        """可以使用的資料夾（學校預先部署優先）；只做快速檢查，SHA-256 在載入前比對。"""
        s = self.school()
        if s is not None:
            return s
        if files_present(self.final_dir, self.spec):
            return self.final_dir
        return None

    def partial_bytes(self) -> int:
        try:
            return self.part_path.stat().st_size
        except OSError:
            return 0

    def describe(self) -> dict:
        """安裝畫面上要給玩家看的資訊（PM-15）：下載量、所需空間、離線安裝方式、目前狀態。"""
        f = self.folder()
        return {
            "installed": f is not None,
            "school": f is not None and f == self.school(),
            "download_bytes": self.spec.archive_size,
            "install_bytes": self.spec.install_size,
            "need_bytes": self.spec.need_free,
            "partial_bytes": self.partial_bytes(),
            "source": self.spec.url,
            "version": self.spec.version,
            "env": ENV_DIR,
            "machine_dir": self.machine_dir,
            "leftover": f is None and self.leftover(),
            "files": [f.name for f in self.spec.files],
        }

    # ------------------------------------------------------------ 安裝
    def leftover(self) -> bool:
        """沒裝好卻還有自己的檔案（例如移除時有檔刪不掉）。"""
        return any(p.exists() for p in (self.final_dir, self.base / ".old", self._staging()))

    def cancel(self) -> None:
        """玩家按「取消」：停下並清掉所有東西。"""
        self.cancel_flag.set()

    def pause(self) -> None:
        """關掉程式：停下，保留下載到一半的檔（大小不超過整包；下次用 Range 接著下載，整包雜湊照樣比對）。"""
        self.pause_flag.set()

    def _stopping(self) -> None:
        if self.cancel_flag.is_set():
            raise PackError("cancelled")
        if self.pause_flag.is_set():
            raise PackError("paused")

    def _recover(self) -> None:
        """上次在換上新版時當掉：把完整的舊版放回去；暫存資料夾一律清掉。"""
        self._drop_staging()
        old = self.base / ".old"
        if not old.exists():
            return
        if not files_present(self.final_dir, self.spec) and files_present(old, self.spec):
            if self.final_dir.exists():
                _rmtree(self.final_dir)
            os.replace(old, self.final_dir)
        else:
            _rmtree(old)

    def install(self, progress: Optional[Progress] = None) -> Path:
        """下載（可續傳）→ 驗整包 → 安全解開 → 驗每個檔 → 原子搬移。失敗丟 PackError（code 見 ERROR_TEXT）。"""
        if not self.busy.acquire(blocking=False):
            raise PackError("io", "already installing")
        self.cancel_flag.clear()
        self.pause_flag.clear()
        progress = progress or (lambda *_: None)
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            self._recover()                              # 先收拾當掉留下的，再算空間
            have = self.partial_bytes()
            if self.disk_free(self.base) < self.spec.need_free - have:
                raise PackError("space")
            self._download(progress)
            progress("verify", 0, self.spec.archive_size)
            if self._hash_part() != self.spec.archive_sha256:
                self._drop_part()
                raise PackError("hash")
            self._extract(progress)
            self._drop_part()
            log.info("voice_pack_installed")
            progress("done", self.spec.install_size, self.spec.install_size)
            return self.final_dir
        except PackError as e:
            if e.code in ("cancelled", "url"):
                self._drop_part()
            self._drop_staging()
            if e.code == "cancelled":
                try:
                    self.base.rmdir()                    # 取消：不留任何東西（沒裝過時連資料夾也拿掉）
                except OSError:
                    pass
            log.info("voice_pack_failed code=%s", e.code)
            raise
        except OSError as e:
            self._drop_staging()
            log.info("voice_pack_failed code=io")
            raise PackError("io", type(e).__name__) from e
        finally:
            self.busy.release()

    def _hash_part(self) -> str:
        h = hashlib.sha256()
        with self.part_path.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                self._stopping()
                h.update(block)
        return h.hexdigest()

    def _download(self, progress: Progress) -> None:
        spec = self.spec
        _check_url(spec.url, spec.hosts)
        self.part_path.parent.mkdir(parents=True, exist_ok=True)
        have = self.partial_bytes()
        if have > spec.archive_size:
            self._drop_part()
            have = 0
        if have == spec.archive_size:
            return
        req = urllib.request.Request(spec.url, headers={"User-Agent": "Feynruta-voice-pack"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            resp = self.opener_factory(spec.hosts).open(req, timeout=30)
        except PackError:
            raise
        except Exception as e:  # noqa: BLE001
            raise PackError("network", type(e).__name__) from e
        with resp:
            final = urllib.parse.urlsplit(resp.geturl() if hasattr(resp, "geturl") else spec.url)
            if final.scheme != "https" or (final.hostname or "") not in spec.hosts:
                raise PackError("url", "ended outside the pinned hosts")
            status = getattr(resp, "status", 200)
            if have and status != 206:                  # 伺服器不支援續傳：從頭來
                have = 0
            mode = "ab" if have else "wb"
            got = have
            with self.part_path.open(mode) as out:
                while True:
                    self._stopping()
                    try:
                        chunk = resp.read(256 * 1024)
                    except Exception as e:  # noqa: BLE001
                        raise PackError("network", type(e).__name__) from e
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > spec.archive_size:         # 大小上限：超過就停、清掉
                        out.close()
                        self._drop_part()
                        raise PackError("size")
                    out.write(chunk)
                    progress("download", got, spec.archive_size)
        if got < spec.archive_size:
            raise PackError("network", "short read")     # 留著 .part，下次續傳

    def _extract(self, progress: Progress) -> None:
        spec = self.spec
        keep = {f"{spec.root}/{f.name}": f for f in spec.files}
        stage = self._staging()
        self._drop_staging()
        stage.mkdir(parents=True)
        seen: set = set()
        done = 0
        try:
            tf = tarfile.open(self.part_path, mode="r:bz2")
        except (tarfile.TarError, OSError, EOFError) as e:
            raise PackError("archive", type(e).__name__) from e
        with tf:
            while True:
                self._stopping()
                try:
                    m = tf.next()
                except (tarfile.TarError, OSError, EOFError) as e:
                    raise PackError("archive", type(e).__name__) from e
                if m is None:
                    break
                name = m.name.rstrip("/")
                if (name.startswith(("/", "\\")) or ".." in Path(name).parts or "\\" in name or ":" in name
                        or name not in spec.members or name in seen):
                    raise PackError("archive", "unexpected member")
                seen.add(name)
                want = spec.members[name]
                if m.isdir():
                    if want != -1:
                        raise PackError("archive", "type")
                    continue
                if not m.isreg() or want == -1 or m.size != want:   # 連結、裝置、FIFO、大小不符
                    raise PackError("archive", "type or size")
                pf = keep.get(name)
                if pf is None:
                    continue                                     # 清單裡但不需要的檔：不寫出
                src = tf.extractfile(m)
                if src is None:
                    raise PackError("archive", "unreadable")
                h = hashlib.sha256()
                dest = stage / pf.name
                with src, dest.open("xb") as out:
                    while True:
                        self._stopping()
                        block = src.read(1 << 20)
                        if not block:
                            break
                        h.update(block)
                        out.write(block)
                        done += len(block)
                        progress("extract", done, spec.install_size)
                if h.hexdigest() != pf.sha256:
                    raise PackError("hash", "member")
                os.chmod(dest, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)   # 唯讀
        if set(keep) - seen or set(spec.members) - seen:
            raise PackError("archive", "missing member")
        old = self.base / ".old"
        if old.exists():
            _rmtree(old)
        moved = False
        if self.final_dir.exists():
            os.replace(self.final_dir, old)
            moved = True
        try:
            os.replace(stage, self.final_dir)                     # 原子搬移：全部驗過才出現
        except OSError:
            if moved:
                os.replace(old, self.final_dir)                   # 換不上：把舊的放回去
            raise
        if old.exists():
            _rmtree(old)

    # ------------------------------------------------------------ 清除
    def _drop_part(self) -> None:
        try:
            self.part_path.unlink()
        except OSError:
            pass
        try:
            self.part_path.parent.rmdir()
        except OSError:
            pass

    def _drop_staging(self) -> None:
        if self._staging().exists():
            _rmtree(self._staging())

    def remove(self) -> None:
        """移除（含下載到一半的檔）；在背景執行緒呼叫，呼叫前先放掉模型。學校預先部署的資料夾不動。
        正在安裝：立刻丟 PackError("busy")（不等）。有檔刪不掉（Windows 上開著的檔）：丟 PackError("remove")。"""
        if not self.busy.acquire(blocking=False):
            raise PackError("busy")
        try:
            self._drop_part()
            self._drop_staging()
            for d in (self.final_dir, self.base / ".old"):
                if d.exists():
                    _rmtree(d)
            try:
                self.base.rmdir()
            except OSError:
                pass
            if self.leftover() or self.part_path.exists():
                log.info("voice_pack_failed code=remove")
                raise PackError("remove")
        finally:
            self.busy.release()


def _rmtree(p: Path) -> None:
    """刪掉自己的資料夾。先把權限打開：資料夾要能進入與修改（0700），檔案要可寫（Windows 的唯讀檔刪不掉）。
    刪不掉的留著，由呼叫端檢查並回報。"""
    def allow(path: str, mode: int) -> None:
        try:
            if not os.path.islink(path):
                os.chmod(path, mode)
        except OSError:
            pass
    allow(str(p), stat.S_IRWXU)
    for root, dirs, files in os.walk(p):
        for d in dirs:
            allow(os.path.join(root, d), stat.S_IRWXU)
        for f in files:
            allow(os.path.join(root, f), stat.S_IWUSR | stat.S_IRUSR)
    shutil.rmtree(p, ignore_errors=True)
