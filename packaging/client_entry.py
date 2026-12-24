"""PyInstaller 打包用的進入點（等同 python -m client.main）。

--voice-selftest：打包後的檢查（CD 用，不需要麥克風、模型或畫面）：語音的執行期模組都載得起來、OpenCC s2twp 可用，
印一行 JSON 後結束（0＝全部可用）。不開麥克風、不讀語音套件、不連網。"""
import sys


def voice_selftest() -> int:
    import json
    import os
    out = {}
    for name in ("PySide6.QtMultimedia", "PySide6.QtTextToSpeech", "sherpa_onnx", "opencc",
                 "client.voice.pack", "client.voice.sherpa_stt", "client.voice.pack_ctl"):
        try:
            __import__(name)
            out[name] = "ok"
        except Exception as e:  # noqa: BLE001
            out[name] = type(e).__name__
    try:
        import opencc
        out["s2twp"] = "ok" if opencc.OpenCC("s2twp").convert("软件") == "軟體" else "wrong"
    except Exception as e:  # noqa: BLE001
        out["s2twp"] = type(e).__name__
    try:
        import sherpa_onnx
        out["whisper_api"] = "ok" if hasattr(sherpa_onnx.OfflineRecognizer, "from_whisper") else "missing"
    except Exception as e:  # noqa: BLE001
        out["whisper_api"] = type(e).__name__
    line = json.dumps(out, ensure_ascii=False)
    if sys.stdout is not None:                     # 視窗程式（console=False）在 Windows 沒有 stdout
        print(line)
    dest = os.environ.get("FEYNRUTA_SELFTEST_OUT")
    if dest:
        with open(dest, "w", encoding="utf-8") as f:
            f.write(line)
    return 0 if all(v == "ok" for v in out.values()) else 1


if __name__ == "__main__":
    if "--voice-selftest" in sys.argv[1:]:
        sys.exit(voice_selftest())
    from client.main import main
    sys.exit(main())
