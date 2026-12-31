# ADR-0002：裝置端選用語音（G11，FR-EAI-09）

> ADR-0002 · 0.1 草案 · 2026-12-23 · 狀態：**接受**（PM 決定見 `docs/plans/w4-rulings.md` §8，與本文不同時以其為準）· §11 引擎 2026-12-26 PM 核准（W6-8）· 對應 G11、EAI-09
>
> 相關：[需求 FR-EAI-09](../../specs/requirements.md)・[SPEC-EXP-AI §5、AC-EAI-09](../../specs/expedition-ai.md)・[Client 契約 §7「語音選用」](../../specs/client-ui.md)・[遊戲規則 §13.3、§13.4](../../specs/game-rules.md)・[SPEC-AI §7.2 語音列、§10](../../specs/ai.md)・[交付 G11、AC-FLOW-03](../../specs/game-delivery.md)・[任務表 EAI-09](../../specs/tasks.md)

本文只做決定與介面，不含產品程式。標 **〔未驗證〕** 的項目在本機（Linux 容器、無麥克風、無 Windows／macOS、無法連 huggingface.co、alphacephei.com、k2-fsa.github.io）無法確認，列在 §10，啟用前須補驗。

## 1. 固定限制（不在本 ADR 討論範圍）

1. 預設關閉；課堂與未成年帳號也預設關閉（遊戲規則 §13.3）。
2. 按住說話（push-to-talk）；放開即停止收音。
3. 轉寫只在本機；音訊不離開裝置、不寫入磁碟。
4. 本人預覽、修改、取消；只有確認後的文字送出一次，送出後與鍵入文字相同（SPEC-AI §7.2：走 `verify_repair` 的 `text`，長度與遮蔽照舊）。
5. NPC 朗讀可單獨關閉，字幕永遠保留。
6. 沒有麥克風、權限被拒、轉寫失敗或語音套件缺少，整趟仍可用文字與操作完成。

## 2. 我們的 Client 實際提供什麼（本機實測）

Client 是 **PySide6**（不是 PyQt；`requirements.txt` 只寫 `PySide6>=6.6`，未鎖版本），打包用 PyInstaller（`packaging/feynruta-client.spec`，CD 打 `windows-latest` 與 `macos-latest`）。本機安裝的是 PySide6 6.12.1，QtWebEngine 回報 Chromium 140.0.7339.264。探針程式放在 scratchpad（取 `suite.lock` 執行），跑完已刪除；結果如下。`getUserMedia` 在本機只測到「沒有裝置 → `NotFoundError`、不發權限請求」，有真實麥克風時的權限流程〔未驗證〕。

| 能力 | 實測結果（PySide6 6.12.1，Linux offscreen） | 判讀 |
| --- | --- | --- |
| `window.webkitSpeechRecognition` | `undefined` | 前綴版不存在 |
| `window.SpeechRecognition` | `function`（存在建構子） | 見下一列 |
| `SpeechRecognition` 實際辨識 | `new SpeechRecognition().start()`：瀏覽器程序以「No binder found for interface media.mojom.SpeechRecognizer」**終止整個 renderer**（`KilledTerminationStatus`）；`SpeechRecognition.available({processLocally})` 同樣以 `media.mojom.OnDeviceSpeechRecognition` 終止 renderer。沒有看到任何對外連線 | QtWebEngine 沒有實作 Chromium 的辨識服務（雲端或裝置端都沒有）；呼叫就讓 3D 畫面當掉。Chromium 原生的 Web Speech 辨識送雲端，本來就**違反限制 3**；兩者都**不採用**，並須防止頁面誤呼叫（§5.1） |
| `speechSynthesis` | 物件存在；`getVoices()` 回空陣列 | 依平台語音而定，本機沒有任何語音 |
| `navigator.mediaDevices.getUserMedia` | 存在；無裝置時回 `NotFoundError`，未觸發權限請求 | 網頁端不應自己開麥克風（§5.2） |
| 權限 API | `QWebEnginePermission`（`MediaAudioCapture` 等）、`QWebEnginePage.permissionRequested`、`QWebEngineProfile.setPersistentPermissionsPolicy` 都在 | 可在 Python 端一律拒絕網頁的麥克風請求 |
| `PySide6.QtMultimedia` | 可匯入；Linux 外掛只有 `libffmpegmediaplugin.so` | 用 `QAudioSource` 在 Python 收 PCM 到記憶體 |
| `PySide6.QtTextToSpeech` | 可匯入；Linux 引擎只有 `mock`、`speechd` | Windows（SAPI／WinRT）、macOS（AVSpeechSynthesizer）引擎 〔未驗證〕 |
| `PySide6.QtSpeech`（辨識） | 不存在 | Qt 沒有語音辨識模組，需外部引擎 |

## 3. 離線 zh-TW 辨識引擎候選

授權、大小與輪子都查自官方頁面與 PyPI JSON（2026-12-23）。

| 候選 | 程式授權 | 模型授權 | 模型大小（記憶體） | Py 3.13 輪子 | zh-TW 品質證據 | 判讀 |
| --- | --- | --- | --- | --- | --- | --- |
| **whisper.cpp**（`pywhispercpp` 1.5.1 綁定）＋ Whisper 多語模型 | MIT（whisper.cpp、pywhispercpp） | MIT（OpenAI：「code and model weights are released under the MIT License」） | tiny 75 MiB（~273 MB）、base 142 MiB（~388 MB）、small 466 MiB（~852 MB）；README 附每個檔案的 SHA-1 | `cp313-win_amd64` 1.4 MB、`cp313-macosx_11_0_arm64` 4.2 MB | 小模型的 zh-TW CER 沒有可引用數字〔未驗證〕；常輸出簡體，需 OpenCC 轉換 | **採用（候選 A）** |
| **sherpa-onnx** 2.0.4 ＋ 中文 Zipformer／Paraformer／SenseVoice | Apache-2.0 | 依模型：Paraformer、SenseVoice 用 FunASR 模型授權；SenseVoice README 自承商用條款「仍待確認」（issue #334） | 〔未驗證〕（模型頁被擋） | win32／win_amd64／win_arm64／macOS universal2／arm64 全有 | 〔未驗證〕 | 備選：runtime 可行，模型授權待逐一確認 |
| Breeze-ASR-25（MediaTek，Whisper-large-v2 微調） | MIT（repo） | 第三方報導與鏡像寫 Apache-2.0，官方 repo 未另述〔未驗證〕 | ~1.55B 參數；GGML fp16 約 2.9 GB、5-bit 約 1.1 GB | 經 whisper.cpp | CommonVoice16-zh-TW WER 7.97（large-v2：9.84）；Formosa 系列接近 | 拒絕：大小與 CPU 不適合學校筆電；可作離線評測的上限參考 |
| Vosk 0.3.45 | Apache-2.0 | 中文小模型授權〔未驗證〕（模型頁被擋） | 約 50 MB 級 | **只有 win_amd64，沒有 macOS**；最後一版 2022-12 | 〔未驗證〕；輸出簡體 | 拒絕：無 macOS 輪子、停止更新 |
| faster-whisper 1.2.1 | MIT | MIT（Whisper） | 同 Whisper | 純 Python，需 CTranslate2 | 同 Whisper | 拒絕：多一套大型原生相依，打包體積大 |
| Chromium Web Speech（QtWebEngine） | — | — | — | 內建 | — | **拒絕：音訊送雲端** |
| 學校核准的雲端服務（§13.3 允許） | — | — | — | — | — | 本 ADR 不採用（固定限制 3）；若 PM 要另開，需新 ADR |

繁體輸出：OpenCC 1.4.2（Apache-2.0，有 `win_amd64`、`macosx_11_0_arm64` 輪子）以 `s2twp` 轉成台灣用字，放在轉寫之後、預覽之前。

CPU 成本：whisper.cpp 在 x86 用 AVX、在 Apple Silicon 可用 Metal／Core ML；學校筆電（4 核、8 GB）上 base／small 的即時率與尖峰記憶體〔未驗證〕，在 §8 列為啟用前必測。

## 4. 決定

> **變更待 PM 確認（2026-12-24，見 §11）**：執行期改為 **sherpa-onnx＋Whisper `base`（int8）**，取代下面第 1 點的 whisper.cpp；其他各點不變。

1. **辨識**：Python 端以 `QAudioSource` 收 16 kHz 單聲道 PCM 到記憶體，交給 **whisper.cpp（pywhispercpp）＋ Whisper `base` 多語模型**在背景執行緒轉寫，`language="zh"`，再經 OpenCC `s2twp`。`small` 為品質升級選項，由 §8 的試玩評測與 PM 決定（§9）。執行期接口抽象成 `Transcriber`，sherpa-onnx 可在不改其他程式的情況下替換。
2. **朗讀**：`QtTextToSpeech` 用作業系統內建語音；只在有 `zh-TW`（或 `zh_TW`）語音時顯示「朗讀」開關，否則隱藏並保留字幕。不使用網頁 `speechSynthesis`，避免兩套行為。
3. **網頁端不碰麥克風**：`QWebEnginePage.permissionRequested` 對 `MediaAudioCapture`、`MediaAudioVideoCapture` 一律 `deny()`；設定檔的權限政策設為只存記憶體或每次詢問，不落地。網頁只透過 `GameBridge` 送「按下／放開／取消／修改／確認」與接收預覽文字。
4. **模型交付**：不放進主程式壓縮檔；以選用「語音套件」下載到使用者資料夾（唯讀），Client 內建固定的 **SHA-256**（不用 README 的 SHA-1 當唯一依據），載入前比對。缺少或不符 → 語音按鈕顯示「語音套件未安裝」並停用，其餘不變。
5. **送出**：確認後的文字走現有文字欄位與上限（同鍵入），只送一次；另附 `input_mode: "voice"`（協定與事件欄位由 G01、G03 定，見 §7）。不新增 Server AI 呼叫，不扣 AI 額度（SPEC-AI §7.2）。轉寫文字不得進入任何 `exp_*` 請求（SPEC-AI §10 第 1 條）。

## 5. 安全與隱私

### 5.1 威脅與對策

| 威脅 | 對策 | 測試 |
| --- | --- | --- |
| 麥克風一直開著 | 只在按住期間開 `QAudioSource`；放開、取消、視窗失焦、離開遭遇、離房、斷線、程式結束都呼叫 `release()`；另設最長 30 秒硬上限（試玩值）自動停止 | T2、T5–T8 |
| 權限 | Windows／macOS 系統權限被拒 → `open()` 失敗即回文字輸入；macOS 需在 `BUNDLE` 的 `info_plist` 加 `NSMicrophoneUsageDescription`，否則系統會拒絕或終止程式〔未驗證〕 | T1 |
| 網頁自行開麥克風 | 權限請求一律拒絕（§4 第 3 點）；網頁不能取得音訊 | T13 |
| 網頁誤呼叫 Web Speech 辨識 | 實測會讓 renderer 被終止（§2）。頁面載入時以 `QWebEngineScript`（DocumentCreation）移除 `window.SpeechRecognition`、`webkitSpeechRecognition`；`renderProcessTerminated` 時重載畫面並回到文字輸入 | T13 |
| 當機時音訊殘留 | 音訊只在 Python 程序記憶體（`bytearray`），不寫暫存檔、不用 `QMediaRecorder`；程序結束即消失。每次結束清零並丟棄緩衝 | T9 |
| 暫存檔 | 禁止任何音訊路徑寫檔；測試掃描執行期間的暫存目錄與使用者資料夾 | T9 |
| 日誌 | 不記音訊、不記轉寫原文；只記類別（`voice_started`、`voice_cancelled`、`voice_confirmed`、錯誤代碼與毫秒數），且只在本機 | T10 |
| 模型被竄改 | 載入前比對內建 SHA-256；不符拒載。模型資料夾唯讀；不從網路以外的使用者路徑載入任意模型 | T11 |
| 轉寫中的提示詞或標記 | 轉寫結果當純文字：預覽用 `textContent` 顯示，不當 HTML；送出前套用與鍵入相同的長度與遮蔽；`verify_repair` 端原有的注入防護照舊 | T12 |
| 他人聽到朗讀 | 朗讀可單獨關閉，字幕永遠顯示；預設跟隨語音總開關（關閉） | T14 |

### 5.2 麥克風釋放時機

| 事件 | 行為 |
| --- | --- |
| 放開按鍵 | 停止收音 → 轉寫 → 預覽（仍可修改或取消） |
| 取消 | 停止收音、丟棄音訊與轉寫，不送出 |
| 視窗失焦 | 等同取消（收音中）；已在預覽時保留預覽文字，不送出 |
| 離開遭遇、離房 | 等同取消，預覽一併丟棄 |
| 斷線 | 等同取消；未確認音訊與預覽丟棄（AC-EAI-09）；重連後不自動送出 |
| 轉寫失敗、逾時 | 丟棄音訊，顯示「沒聽清楚，請改用打字或再試一次」 |

## 6. 介面（給 G11 實作）

Python 端，放在 `client/voice/`（新目錄，G11 負責）：

```python
class MicDevice(Protocol):
    def open(self, sample_rate: int = 16000) -> None: ...   # 失敗丟 MicUnavailable / MicDenied
    def read(self) -> bytes: ...                              # PCM16 單聲道，非阻塞，可回空
    def close(self) -> None: ...                              # 冪等

class Transcriber(Protocol):
    def available(self) -> bool: ...                          # 模型存在且 SHA-256 相符
    def transcribe(self, pcm: bytes, lang: str = "zh-TW") -> str: ...   # 純記憶體，不寫檔

class Speaker(Protocol):
    def voices(self, lang: str = "zh-TW") -> list[str]: ...
    def say(self, text: str) -> None: ...
    def stop(self) -> None: ...

class VoiceSession:
    """idle → listening → transcribing → preview → (sent | cancelled)。注入時鐘。"""
    def __init__(self, mic: MicDevice, stt: Transcriber, send: Callable[[str], None],
                 clock: Callable[[], float], max_s: float = 30.0) -> None: ...
    def press(self) -> None: ...
    def release(self) -> None: ...
    def edit(self, text: str) -> None: ...
    def confirm(self) -> bool: ...            # 只在 preview 狀態送一次；之後回 False
    def cancel(self, reason: str = "user") -> None: ...   # blur / leave / disconnect 都走這裡
```

測試用假裝置：`FakeMic`（可設定 `denied`、`missing`、回傳固定 PCM、記錄 open/close 次數）、`FakeTranscriber`（固定文字、可設定失敗或延遲）、`FakeSpeaker`（可設定有無 zh-TW 語音）。CI 不需要麥克風或模型。

## 7. 語音講解與操作證據分列

- 語音只產生「講解文字」，走現有文字講解（`verify_repair`）。操作證據（`provided_evidence`、`manipulated`、`observed`）只來自操作，語音永遠不能產生或改寫它們。
- 學習事件的講解作答加 `input_mode ∈ {text, voice}`（G03 擴 SPEC-EVENT，G01 擴協定欄位）；報表分列「語音講解」與「鍵入講解」，兩者都和操作證據分開（交付 G11）。
- 遊戲規則 §13.4：語音屬逐字輸入，不觸發貼上偵測。

## 8. 測試清單（對應 AC-EAI-09，`client/tests/test_expedition_voice.py`）

| # | 案例 | 對應 |
| --- | --- | --- |
| T1 | 權限被拒、沒有裝置 → 不送件，顯示文字替代，整題可用文字完成 | AC-EAI-09「拒絕權限」 |
| T2 | 按住後取消 → 不送件，`close()` 已呼叫，緩衝清空 | 「取消」 |
| T3 | 修改預覽後確認 → 只送修改後文字，且只送一次（重複確認、重送都不再送） | 「修訂後確認」 |
| T4 | 確認後送出的訊息與同字鍵入的訊息逐欄相同（除 `input_mode`） | SPEC-AI §7.2 |
| T5 | 收音中斷線 → 丟棄音訊與預覽，不送件；重連後不自動送 | 「斷線」 |
| T6 | 失焦、離開遭遇、離房 → 麥克風釋放 | client-ui §7 |
| T7 | 30 秒硬上限（假時鐘）→ 自動停止並進入預覽 | §5.1 |
| T8 | 放開 → 停止收音（`close()` 在轉寫開始前） | 固定限制 2 |
| T9 | 全程沒有寫入任何檔案（監看暫存與資料夾） | 固定限制 3 |
| T10 | 日誌不含轉寫原文或音訊 | §5.1 |
| T11 | 模型缺少或 SHA-256 不符 → 語音停用，其餘可玩 | §4 第 4 點 |
| T12 | 轉寫含 `<script>`、`{}`、提示詞 → 預覽與送出都當純文字 | §5.1 |
| T13 | 網頁 `getUserMedia` 請求一律被拒；頁面上沒有 `SpeechRecognition` 可呼叫 | §4 第 3 點、§5.1 |
| T14 | 朗讀關閉時字幕仍在；沒有 zh-TW 語音時不顯示朗讀開關 | client-ui §7 |
| T15 | 總開關關閉（預設）時 0 次 `open()`、0 次模型載入 | 固定限制 1 |
| T16 | 語音講解事件帶 `input_mode: voice`，操作證據事件不受影響 | §7 |

AC-FLOW-03 的「語音拒絕」路徑用 T1 的假裝置串進整趟流程。真機項目（真實麥克風、Windows／macOS 權限畫面、CPU）列在 §10，手動驗收，不以 CI 代替。

## 9. 分工與 PM 決定

| 項目 | 負責 |
| --- | --- |
| `client/voice/`（Session、Qt 裝置、whisper.cpp 轉寫、OpenCC、朗讀）、網頁按鈕與預覽、T1–T15 | G11（client） |
| `input_mode` 協定欄位 | G01 |
| `input_mode` 事件欄位與報表分列（T16） | G03 |
| 語音套件下載、SHA-256、`NSMicrophoneUsageDescription`、打包驗證 | backend-core／發佈（CD） |
| 本 ADR、介面審查 | companion（G05） |

**需要 PM 決定：**

1. 額外下載大小：`base`（142 MiB，記憶體約 388 MB）或 `small`（466 MiB，約 852 MB）；或兩者並列讓學校選。
2. 交付方式：獨立「語音套件」下載，或另出含模型的完整安裝包。
3. 支援平台：首版只支援 Windows x64 與 macOS arm64（與 CD 相同），或另需 Windows arm64、macOS Intel、Linux。
4. 試玩前的 zh-TW 品質門檻：以取得同意的少量台灣國語錄音（不保存於專案）量 CER，門檻值由 PM 定（建議比對 `base` 與 `small`）。
5. 朗讀是否預設跟隨語音總開關，或可單獨開啟。

## 10. 未驗證項目（啟用前必補）

- Windows、macOS 上的 QtTextToSpeech 引擎與是否有 zh-TW 語音；macOS 麥克風權限與 `info_plist` 行為。
- 學校筆電上 whisper.cpp `base`／`small` 的延遲、CPU 與記憶體。
- Whisper 小模型的 zh-TW CER；OpenCC `s2twp` 後的用字品質。
- PyInstaller 收進 `pywhispercpp`、`OpenCC` 原生檔是否需要 hook。
- sherpa-onnx 中文模型的大小與逐一授權；Vosk 中文模型授權；Breeze-ASR-25 權重的正式授權。
- 真實麥克風下 `QAudioSource` 的開關延遲與 Windows 隱私設定關閉時的錯誤碼；有裝置時 QtWebEngine 的 `getUserMedia` 權限請求流程。
- Windows／macOS 版 QtWebEngine 呼叫 `SpeechRecognition` 是否同樣終止 renderer（本機為 Linux）。

## 11. 變更：改用 sherpa-onnx 執行 Whisper `base`（已接受，PM 2026-12-26）

依 w4-rulings §8（PM-14～PM-18）：PM 已核准多語 Whisper `base`；§4 允許在同一個 `Transcriber` 介面後改用 sherpa-onnx。**PM 於 2026-12-26 核准本節**（[PR #82 PM 決策](https://github.com/sz-hong/Feynruta/pull/82#issuecomment-8097935350)；`docs/plans/w6-pm-decisions.md` W6-8）：sherpa-onnx＋多語 Whisper `base` 是定案的引擎。這不改變 §11.6：PM-17 的品質與延遲門檻仍未量測，不宣稱達標。

### 11.1 比較（2026-12-24 查 PyPI 與官方 release；CD 用 Python 3.13）

| 項目 | sherpa-onnx 2.0.4 ＋ sherpa-onnx-core 2.0.4 | pywhispercpp 1.5.1（whisper.cpp） |
|---|---|---|
| Windows x64 wheel（cp313） | 有：2.8 MB＋core 18.3 MB | 有：1.4 MB |
| macOS arm64 wheel（cp313） | 有：2.9 MB＋core 10.6 MB | 有：4.2 MB |
| 授權 | Apache-2.0（Whisper 權重 MIT） | MIT（Whisper 權重 MIT） |
| 依賴 | 只有 `sherpa-onnx-core`；**不需要 numpy**（本機擋掉 numpy 匯入仍可轉寫） | **必須 numpy**、requests、tqdm、platformdirs（打包規格排除 numpy） |
| 模型來源 | 官方 GitHub release `asr-models/sherpa-onnx-whisper-base.tar.bz2`（198 MB，內含 int8 檔與授權允許的測試音檔） | 慣用來源是 huggingface.co（本環境網路政策拒絕，無法驗證） |
| 在本環境端到端驗證 | 可以：下載、比對雜湊、解壓、載入、轉寫官方測試音檔 | 不行（取不到模型；numpy 依賴與規格衝突） |
| 安裝後大小（Client 增加） | 約 50 MB（onnxruntime 26 MB 為主） | 較小，但多出 numpy（約 30～40 MB） |

**決定（已接受，PM 2026-12-26）**：用 **sherpa-onnx＋Whisper `base` int8**，`language="zh"`、`task="transcribe"`、2 執行緒，輸出經 OpenCC 1.4.2 `s2twp`。理由：兩個目標平台都有 3.13 wheel、不需要 numpy、模型可從官方 GitHub release 取得並在此端到端驗證；pywhispercpp 需要 numpy 且模型來源在本環境無法取得。

授權說明（隨發行保留）：sherpa-onnx、sherpa-onnx-core 為 Apache-2.0；Whisper 程式與權重為 MIT（OpenAI）；OpenCC 1.4.2 為 Apache-2.0。模型由玩家或學校自行下載，不隨 Client 散布。

### 11.2 固定的來源與雜湊（`client/voice/pack.py` 的 `WHISPER_BASE`）

- 來源：`https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2`（版本代號 `sherpa-onnx-whisper-base@asr-models-2024-10-02`；轉址只接受 https 且主機為 `github.com`、`release-assets.githubusercontent.com`、`objects.githubusercontent.com`）。
- 整包：207,557,382 bytes（語音套件畫面下載前顯示「下載量 198 MB」，即 `describe()` 的 `download_bytes`），SHA-256 `911b2083efd7c0dca2ac3b358b75222660dc09fb716d64fbfc417ba6c99ff3de`。
- 只保留三個檔（其餘官方成員：fp32 模型、測試音檔，解壓時略過；清單外的成員一律拒絕）：
  - `base-encoder.int8.onnx` 29,120,534 bytes，`0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11`
  - `base-decoder.int8.onnx` 130,672,026 bytes，`9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d`
  - `base-tokens.txt` 816,730 bytes，`b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126`
- 安裝後約 153 MiB；安裝時需要空間約 367 MiB（整包＋解出＋16 MiB 餘裕），開始前先檢查。

### 11.3 語音套件（PM-15）

- 只在 `FEYNRUTA_VOICE` 開啟時出現（港口選單「🎤 語音套件（選用）」）；預設關。
- 先顯示下載量、安裝時需要的空間、裝好後佔用、可用空間（1 GB 以上用 GB）與離線安裝方法；只有按「安裝」才下載。玩家按「取消」不留下檔案；**關掉程式只是暫停**，保留下載到一半的檔（大小不超過整包），下次用 `Range` 繼續、整包雜湊照樣比對；雜湊不符或損壞時清掉重來。
- **移除**：安裝中一律拒絕（不等安裝的鎖；網頁怎麼按都一樣）。先在主執行緒停用轉寫器、關掉語音輸入（不等轉寫的鎖），再在背景執行緒放掉模型（等進行中的轉寫結束）、刪檔，最後確認真的刪掉；有檔刪不掉（例如 Windows 上仍被開著）就顯示原因、保留「移除」按鈕，刪到一半的套件不再使用。
- **換上新版**：舊版先搬到 `.old`；新版搬不上就把舊版放回去。上次當掉留下的 `.staging`、`.old`，在下次安裝的空間檢查之前收拾（`.old` 完整而正式資料夾不完整時放回去）。
- 只用上面的 https 網址（不接受 http、file、ftp、data 與其他主機）、大小上限＝整包大小、整包雜湊通過才解壓；解壓拒絕絕對路徑、`..`、反斜線、磁碟代號、連結、裝置檔、清單外或重複的成員；邊寫邊算每個檔的雜湊；寫在暫存資料夾，最後以 `os.replace` 一次換上，檔案設為唯讀。
- **學校預先部署**：（1）整台電腦共用的固定唯讀位置，不需要環境變數（macOS 從 Finder 開啟的程式不會帶到終端機的變數）：Windows `%ProgramData%\Feynruta\voice\sherpa-onnx-whisper-base`、macOS `/Library/Application Support/Feynruta/voice/sherpa-onnx-whisper-base`；（2）`FEYNRUTA_VOICE_PACK_DIR` 指向任意資料夾（優先）。兩者載入前一樣比對 SHA-256，不符就不用；「移除」不碰這些資料夾。各系統設定環境變數的方法寫在 `specs/deployment.md`。
- 缺少或失敗都不擋遊戲（語音按鈕不出現，打字照常）。安裝不開麥克風；麥克風只在第一次按住說話時由系統詢問。
- `available()` 只檢查檔案大小（快）；完整 SHA-256 在背景執行緒、第一次轉寫載入模型前執行，模型只載入一次。換題後才回來的結果一律丟棄（`VoiceSession` 的代次）。音訊與轉寫文字只在記憶體，不寫檔、不進紀錄。

### 11.3a 中文與空白路徑（Windows 使用者名稱常是中文）

查 sherpa-onnx 2.0.4 與 OpenCC 1.4.2 的原始碼（PyPI sdist）：Python 字串經 pybind11 以 UTF-8 傳入；Windows 上
sherpa-onnx 以 `ToWideString`（UTF-8 → UTF-16）開模型（`SHERPA_ONNX_TO_ORT_PATH` 給 onnxruntime 的寬字元路徑）與 tokens（`OpenInputFile` 寬字元 `ifstream`）；
OpenCC 以 `MultiByteToWideChar(CP_UTF8)`＋`_wfopen` 開設定檔與詞典。兩者都不經系統 ANSI 字碼頁，所以中文路徑在原始碼上是安全的，不需要另外的退路
（若實機證明不行，退路是把三個檔以相對路徑從其所在資料夾載入，雜湊比對不變）。本機（Linux）測過中文＋空白路徑的安裝、雜湊、載入；
CD 的 `--voice-selftest` 在 Windows 與 macOS 上實際用含中文與空白的暫存資料夾開 OpenCC 設定與一個假的 onnx 檔（讀得到時是解析失敗，路徑錯才是「檔案不存在」），不需要模型。

### 11.4 打包（PM-16）

- `packaging/feynruta-client.spec`：hidden imports 加入 `PySide6.QtMultimedia`、`PySide6.QtTextToSpeech`、`sherpa_onnx`、`opencc`；以 `collect_dynamic_libs("sherpa_onnx")` 收 onnxruntime 等原生檔、`collect_data_files("opencc", subdir="clib/share")` 收 s2twp 詞典；macOS `Info.plist` 加 zh-TW 的 `NSMicrophoneUsageDescription`。**模型不打包**。
- Client 壓縮檔預估增加：Windows 約 25 MB、macOS 約 15 MB（依 wheel 壓縮大小估算；解壓後約 50～55 MB）。實際數字以 CD 產物為準。
- CD 在打包後執行 `Feynruta --voice-selftest`（不需要麥克風、模型、網路），確認執行期模組都載得起來、`s2twp` 可用；macOS 另外印出 `NSMicrophoneUsageDescription`。

### 11.5 PM-18 兩個開關

語音輸入與朗讀各自獨立、預設關。只開朗讀：不下載模型、不載入模型、不開麥克風（`client/tests/test_voice_pack_app.py` 以真實的轉寫器介面測四種組合）。

### 11.6 這次沒有驗證、也不宣稱的事

- **PM-17 的 CER 與延遲門檻**：需要取得同意的台灣國語錄音與學校實機，這次沒有量，也不宣稱任何結果。本機只用官方附的英文測試音檔（LibriSpeech）做冒煙測試（`client/tests/test_voice_engine_smoke.py`，需設定 `FEYNRUTA_VOICE_SMOKE_DIR`）。
- Windows x64／macOS arm64 上 PyInstaller 實際收進 sherpa-onnx、OpenCC 原生檔是否完整，與中文路徑在實機上的行為（等 CD 的 `--voice-selftest` 結果；真模型放在中文路徑的載入只在 Linux 測過）；macOS 麥克風權限的實際彈窗。
- Windows 上被開著的模型檔刪不掉時的實際錯誤（本機以模擬的 `PermissionError` 測）；`setx`／`launchctl setenv` 與固定位置的權限設定在實機上的效果。
- 實機上的記憶體、CPU、首次載入時間。

