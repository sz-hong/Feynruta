"""下載 Poly Haven 材質貼圖（CC0），給程式建模的寫實模型用（client/web/models_hq.js）。

    python client/tools/fetch_textures.py [材質名稱 ...]      # 省略名稱＝全部

每個材質存三張 1K JPG 到 client/web/assets/textures/pbr/：
  <名稱>_diff.jpg（顏色）、<名稱>_nor.jpg（OpenGL 法線）、<名稱>_arm.jpg（R=AO、G=粗糙度、B=金屬度）。
需要：網路能連 api.polyhaven.com、dl.polyhaven.org；Pillow。
"""
import io
import json
import sys
import urllib.request
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parents[1] / "web" / "assets" / "textures" / "pbr"
SIZE = 1024
TEXTURES = {  # 名稱: 用途
    "brown_planks_03": "木牆、甲板、碼頭",
    "old_planks_02": "舊木板（屋簷、木箱、門）",
    "clay_roof_tiles_02": "村屋的陶瓦屋頂",
    "thatch_roof_angled": "茅草屋頂",
    "roof_slates_02": "石板屋頂（圖書塔、學者小屋）",
    "plastered_wall_02": "白灰泥牆",
    "castle_brick_01": "燈塔、圖書塔的石磚",
    "stone_wall_04": "石牆、石台",
    "marble_01": "大理石（石像、神殿）",
    "fabric_pattern_07": "衣服布料",
    "denim_fabric": "褲子",
    "brown_leather": "皮革（靴子、腰帶、背包）",
    "wool_boucle": "毛料（斗篷、帽子）",
    "metal_plate": "金屬板（盔甲）",
    "rusty_metal_02": "生鏽的鐵（鐵框、鎖鍊）",
    "palm_tree_bark": "椰子樹幹",
}
MAPS = {"diff": "Diffuse", "nor": "nor_gl", "arm": "arm"}
UA = {"User-Agent": "feynruta-asset-fetch/1.0"}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60)


def fetch(name):
    files = json.load(get(f"https://api.polyhaven.com/files/{name}"))
    for short, key in MAPS.items():
        if key not in files:     # 有些布料只有幾種配色（col_1、col_2…），取第一種
            key = sorted(k for k in files if k.startswith("col"))[0]
        url = files[key]["1k"]["jpg"]["url"]
        im = Image.open(io.BytesIO(get(url).read())).convert("RGB")
        if max(im.size) > SIZE:
            im = im.resize((SIZE, SIZE * im.size[1] // im.size[0]), Image.LANCZOS)
        im.save(OUT / f"{name}_{short}.jpg", quality=86, optimize=True)
    print(name, "ok")


if __name__ == "__main__":
    names = sys.argv[1:] or list(TEXTURES)
    unknown = [n for n in names if n not in TEXTURES]
    if unknown:
        sys.exit(f"不在 TEXTURES 裡：{unknown}")
    OUT.mkdir(parents=True, exist_ok=True)
    for n in names:
        fetch(n)
