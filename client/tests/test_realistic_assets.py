"""寫實畫面的設定：GPU 旗標、載入順序、模型檔都在（specs/client-ui.md §1.3）。"""
import re
from pathlib import Path

from client import GPU_FLAGS, chromium_flags

WEB = Path(__file__).resolve().parents[1] / "web"


def test_gpu_flags_added_by_default():
    flags = chromium_flags("", root=False, gpu=True).split()
    for f in GPU_FLAGS:
        assert f in flags
    assert "--no-sandbox" not in flags


def test_gpu_flags_respect_disable_gpu_and_opt_out():
    assert chromium_flags("--disable-gpu", root=False, gpu=True) == "--disable-gpu"
    assert chromium_flags("", root=False, gpu=False) == ""


def test_gpu_flags_keep_existing_and_no_duplicates():
    flags = chromium_flags("--foo --ignore-gpu-blocklist", root=True, gpu=True).split()
    assert flags[0] == "--foo"
    assert flags.count("--ignore-gpu-blocklist") == 1
    assert flags.count("--no-sandbox") == 1


def _scripts(html):
    return re.findall(r'<script src="([^"]+)"', (WEB / html).read_text(encoding="utf-8"))


def test_hq_libraries_load_after_their_dependencies():
    for html in ("index.html", "gallery.html"):
        s = _scripts(html)
        assert "models_hq.js" in s and "models_bosses.js" in s, html
        assert s.index("models.js") < s.index("env_realistic.js") < s.index("models_hq.js") < s.index("models_bosses.js"), html


def test_every_listed_model_file_exists():
    src = (WEB / "env_realistic.js").read_text(encoding="utf-8")
    block = re.search(r"const MODELS = \[(.*?)\];", src, re.S).group(1)
    names = re.findall(r'"([^"]+)"', block)
    assert len(names) >= 40
    missing = [n for n in names if not (WEB / "assets" / "models" / f"{n}.glb").is_file()]
    assert not missing, missing


def test_hq_models_only_reference_listed_models():
    """models_hq.js／models_bosses.js 用 R("名稱") 取的模型都要在清單裡（不然永遠是低多邊形的替身）。"""
    src = (WEB / "env_realistic.js").read_text(encoding="utf-8")
    listed = set(re.findall(r'"([^"]+)"', re.search(r"const MODELS = \[(.*?)\];", src, re.S).group(1)))
    used = set()
    for f in ("models_hq.js", "models_bosses.js"):
        used |= set(re.findall(r'\bR\("([^"]+)"', (WEB / f).read_text(encoding="utf-8")))
    assert used, "沒有找到任何 R(...) 呼叫"
    assert not (used - listed), sorted(used - listed)
