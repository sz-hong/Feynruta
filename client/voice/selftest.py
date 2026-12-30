"""語音執行期的自我檢查（ADR-0002 §11.4；G11 審查 5）。不需要麥克風、模型、網路；CD 在打包後的程式上執行。

probe_paths(dir)：在含中文與空白的資料夾裡，確認兩個原生程式庫真的打得開檔案：
- OpenCC：把 s2twp 的設定與詞典複製過去，用完整路徑載入並轉換。
- sherpa-onnx：放一個「不是模型」的小檔，讀得到時錯誤是解析失敗；路徑轉換錯了才會是「檔案不存在」。
用完把資料夾整個刪掉。只回報 ok／錯誤種類，不寫紀錄。
"""
from __future__ import annotations

import shutil
from pathlib import Path


def _probe_opencc(d: Path) -> str:
    import opencc
    share = Path(opencc.__file__).parent / "clib" / "share" / "opencc"
    dest = d / "opencc"
    shutil.copytree(share, dest)
    conv = opencc.OpenCC(str(dest / "s2twp.json"))
    return "ok" if conv.convert("软件和网络") == "軟體和網路" else "wrong"


def _probe_sherpa(d: Path) -> str:
    import sherpa_onnx
    for name in ("enc.onnx", "dec.onnx"):
        (d / name).write_bytes(b"\x08\x07not a model")
    (d / "tokens.txt").write_text("a 0\n", encoding="utf-8")
    try:
        sherpa_onnx.OfflineRecognizer.from_whisper(encoder=str(d / "enc.onnx"), decoder=str(d / "dec.onnx"),
                                                   tokens=str(d / "tokens.txt"), language="zh")
    except Exception as e:  # noqa: BLE001
        msg = str(e).lower()
        return "path_not_found" if ("exist" in msg or "no such file" in msg) else "ok"
    return "ok"


def probe_paths(d: Path) -> dict:
    d = Path(d)
    out = {}
    for key, fn in (("opencc_path", _probe_opencc), ("sherpa_path", _probe_sherpa)):
        sub = d / key
        try:
            sub.mkdir(parents=True, exist_ok=True)
            out[key] = fn(sub)
        except Exception as e:  # noqa: BLE001
            out[key] = type(e).__name__
    shutil.rmtree(d, ignore_errors=True)
    return out
