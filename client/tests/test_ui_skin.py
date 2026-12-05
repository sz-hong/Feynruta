"""介面材質：木板、紙張、卡片（specs/client-ui.md §1.4）。"""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
CSS = WEB / "ui_skin.css"


def test_index_loads_skin_after_inline_styles():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    link = html.index('<link rel="stylesheet" href="ui_skin.css">')
    assert html.rindex("</style>") < link < html.index("</head>")


def test_every_skin_texture_exists():
    urls = set(re.findall(r'url\("?([^")]+\.(?:jpg|png))"?\)', CSS.read_text(encoding="utf-8")))
    assert urls, "ui_skin.css 沒有引用任何材質"
    missing = [u for u in urls if not (WEB / u).is_file()]
    assert not missing, missing
    for name in ("wood.jpg", "wood_dark.jpg", "paper.jpg", "card.jpg", "torn.png"):
        assert any(u.endswith("textures/ui/" + name) for u in urls), name


def test_skin_covers_boards_maps_and_cards():
    css = CSS.read_text(encoding="utf-8")
    for sel in (".board", ".scroll", ".seamap", ".cardx", ".ghostcard", ".mini", ".choice", ".label3d"):
        assert re.search(re.escape(sel) + r"[\s,{:.]", css), sel


def test_no_rounded_corners():
    """不要圓角：最後一條規則把所有圓角清成 0，只把圓形的東西加回 50%。"""
    css = CSS.read_text(encoding="utf-8")
    assert re.search(r"\*,\s*\*::before,\s*\*::after\s*\{\s*border-radius:\s*0\s*!important;", css)
    tail = css[css.index("border-radius: 0 !important"):]
    assert not re.search(r"border-radius:\s*(?!0\b|50%)[\d.]+px", tail)
