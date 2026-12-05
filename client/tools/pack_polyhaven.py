"""下載 Poly Haven 模型（CC0），簡化成遊戲用的 .glb，放到 client/web/assets/models/。

    python client/tools/pack_polyhaven.py [模型名稱 ...]      # 省略名稱＝全部重做

需要：網路能連 api.polyhaven.com、dl.polyhaven.org；Pillow；Node.js（用 npx 執行 gltfpack 1.3）。

做法：
1. 從 Poly Haven API 取 1K 的 glTF（幾何 + diff、nor_gl、arm 貼圖），另外下載葉片的 alpha 圖。
2. 貼圖縮到 512；有 alpha 的 diff 合成 RGBA PNG，材質改成 MASK（Poly Haven 的 JPG 沒有透明度）。
3. gltfpack 簡化到 TARGETS 指定的三角形數，保留子節點（-kn：每個子節點是一個款式，例如 4 叢不同的蕨）。

樹（TREES）另外處理：原檔 40 萬～380 萬面，直接簡化葉子會掉光，所以先用 reduce_tree.py 把每片葉子
換成一張葉片卡、只留一部分並放大，樹幹樹枝另外簡化，再交給 gltfpack（不再簡化）。
樹需要另外安裝 numpy、scipy、fast-simplification。
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parents[1] / "web" / "assets" / "models"
TEX_SIZE = 512
TARGETS = {  # 名稱: 目標三角形數（整個檔案）
    "boulder_01": 2000, "namaqualand_boulder_02": 2000, "rock_moss_set_01": 3600, "rock_07": 1500,
    "fern_02": 3000, "shrub_02": 4000, "shrub_03": 3000, "flower_gazania": 3000, "nettle_plant": 3000,
    "tree_stump_01": 2500, "dead_tree_trunk": 3000, "quiver_tree_02": 5000,
    "treasure_chest": 3000, "wooden_barrels_01": 4000, "wooden_crate_01": 6576,
    # v12：把剩下的低多邊形換成寫實模型（船、碼頭、燈籠、酒館家具、雕像、城門、武器、港口雜物）
    "dutch_ship_medium": 40000, "dutch_ship_large_01": 60000, "cannon_01": 9000, "wooden_lantern_01": 4000, "Lantern_01": 6000, "lantern_chandelier_01": 5971,
    "bar_chair_round_01": 5000, "wooden_stool_01": 4000, "wine_barrel_01": 6000,
    "wine_bottles_01": 6000, "brass_goblets": 4000, "jug_01": 3000, "wooden_bookshelf_worn": 6000,
    "wooden_bucket_01": 3000, "lion_head": 10000, "ornate_war_hammer": 5192, "kite_shield": 6000, "antique_estoc": 5000,
    "fishermans_hat": 4000, "wicker_basket_01": 5000, "spinning_wheel_01": 10000, "book_encyclopedia_set_01": 8000,
}
BIG_TEX = {"dutch_ship_medium", "dutch_ship_large_01", "kite_shield", "ornate_war_hammer"}   # 近看的主角：貼圖留 1024
TREES = {  # 名稱: (保留葉片數, 樹幹樹枝三角形數, 放大係數, 是否針葉樹)；每棵約 3.4 萬面
    "island_tree_01": (12000, 10000, 1.0, False), "island_tree_02": (12000, 10000, 1.0, False),
    "tree_small_02": (12000, 10000, 1.0, False), "jacaranda_tree": (12000, 10000, 0.9, False),
    "fir_sapling_medium": (8000, 4000, 3.0, True),  # 3 個款式共約 5.2 萬面
}
UA = {"User-Agent": "feynruta-asset-fetch/1.0"}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA))


def download(name, dst):
    files = json.load(get(f"https://api.polyhaven.com/files/{name}"))
    g = files["gltf"]["1k"]["gltf"]
    (dst / os.path.basename(g["url"])).write_bytes(get(g["url"]).read())
    for rel, v in g["include"].items():
        p = dst / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(get(v["url"]).read())
    alphas = set()

    def walk(x):
        if isinstance(x, dict):
            u = x.get("url", "")
            if "/1k/" in u and u.endswith(".jpg") and "alpha" in os.path.basename(u).lower():
                alphas.add(u)
            for v in x.values():
                walk(v)
    walk(files)
    for u in alphas:
        (dst / "alpha").mkdir(exist_ok=True)
        (dst / "alpha" / os.path.basename(u)).write_bytes(get(u).read())


def prepare(dst, size=TEX_SIZE):
    """縮貼圖、合併 alpha，回傳 .gltf 路徑與原始三角形數。"""
    for p in glob.glob(str(dst / "textures" / "*")):
        im = Image.open(p)
        if max(im.size) > size:
            im = im.resize((size, size * im.size[1] // im.size[0]), Image.LANCZOS)
        im.convert("RGB").save(p, quality=85, optimize=True)
    gltf = glob.glob(str(dst / "*.gltf"))[0]
    j = json.load(open(gltf))
    for a in glob.glob(str(dst / "alpha" / "*_alpha_1k.jpg")):
        diff = os.path.basename(a).replace("_alpha_1k.jpg", "_diff_1k.jpg")
        for ii, im in enumerate(j["images"]):
            if os.path.basename(im["uri"]) != diff:
                continue
            p = dst / im["uri"]
            c = Image.open(p).convert("RGB")
            c.putalpha(Image.open(a).convert("L").resize(c.size, Image.LANCZOS))
            c.save(str(p)[:-4] + ".png", optimize=True)
            im["uri"] = im["uri"][:-4] + ".png"
            im["mimeType"] = "image/png"
            for m in j["materials"]:
                bt = m.get("pbrMetallicRoughness", {}).get("baseColorTexture")
                if bt and j["textures"][bt["index"]]["source"] == ii:
                    m.update(alphaMode="MASK", alphaCutoff=0.5, doubleSided=True)
    json.dump(j, open(gltf, "w"))
    tris = sum(j["accessors"][p["indices"]]["count"] // 3 for m in j["meshes"] for p in m["primitives"])
    return gltf, tris


def main(names):
    OUT.mkdir(parents=True, exist_ok=True)
    for name in names:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / name
            dst.mkdir()
            download(name, dst)
            if name in TREES:
                keep, bark, factor, conifer = TREES[name]
                red = Path(tmp) / "reduced"
                shutil.copytree(dst, red, ignore=shutil.ignore_patterns("*.gltf", "*.bin"))
                src = glob.glob(str(dst / "*.gltf"))[0]
                subprocess.run([sys.executable, str(Path(__file__).with_name("reduce_tree.py")), src,
                                str(red / f"{name}.gltf"), str(keep), str(bark), str(factor)]
                               + (["--sprites"] if conifer else []), check=True)
                gltf, tris = prepare(red)
                args, target = ["-si", "1"], tris
            else:
                gltf, tris = prepare(dst, 1024 if name in BIG_TEX else TEX_SIZE)
                target = TARGETS[name]
                args = ["-sa", "-si", f"{min(1.0, target / tris):.5f}"]
            out = OUT / f"{name}.glb"
            subprocess.run(["npx", "--yes", "gltfpack@1.3.0", "-i", gltf, "-o", str(out),
                            "-noq", "-kn", *args], check=True, capture_output=True)
            print(f"{name}: 約 {target} 面，{out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    unknown = [n for n in sys.argv[1:] if n not in TARGETS and n not in TREES]
    if unknown:
        sys.exit(f"不在 TARGETS、TREES 裡：{unknown}")
    main(sys.argv[1:] or [*TARGETS, *TREES])
