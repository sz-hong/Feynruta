"""把 Poly Haven 的地面材質（CC0）合併成地形用的兩張貼圖集。

    python client/tools/build_terrain_atlas.py <材質資料夾> client/web/assets/textures

<材質資料夾> 底下每個材質一個子資料夾，內含 <id>_diff_1k.jpg、<id>_nor_gl_1k.jpg、<id>_rough_1k.jpg
（Poly Haven 下載 1K JPG 即可）。輸出：

    terrain_albedo.jpg   顏色
    terrain_normal.jpg   R、G＝法線 x、y（OpenGL 方向），B＝粗糙度；z 在 shader 裡由 x、y 算回來

每張貼圖集是 3×2 格，每格 = 中間 TILE 像素的材質 + 四周 PAD 像素「繞回來的同一張材質」。
shader 只取每格中間那塊；mipmap 縮小時讀到的邊緣仍是同一張材質，所以不會滲進隔壁格的顏色。
格子順序必須和 client/web/env_realistic.js 的 TERRAIN_LAYERS 一致。
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

LAYERS = [  # 與 env_realistic.js 的 TERRAIN_LAYERS 對應
    "aerial_grass_rock",   # 0 草地
    "forrest_ground_01",   # 1 森林地面
    "coast_sand_01",       # 2 沙灘
    "rocky_trail",         # 3 泥土小路
    "rock_face",           # 4 岩壁
    "snow_02",             # 5 雪
]
TILE, PAD, COLS, ROWS = 768, 96, 3, 2
CELL = TILE + 2 * PAD


def load(path: Path, mode: str) -> np.ndarray:
    img = Image.open(path).convert(mode).resize((TILE, TILE), Image.LANCZOS)
    return np.asarray(img)


def padded(a: np.ndarray) -> np.ndarray:
    """四周補上繞回來的同一張圖（材質本身是無縫的）。"""
    return np.pad(a, ((PAD, PAD), (PAD, PAD), (0, 0)), mode="wrap")


def main(src: Path, out: Path) -> None:
    albedo = np.zeros((ROWS * CELL, COLS * CELL, 3), np.uint8)
    normal = np.zeros_like(albedo)
    for i, name in enumerate(LAYERS):
        d = src / name
        diff = load(d / f"{name}_diff_1k.jpg", "RGB")
        nor = load(d / f"{name}_nor_gl_1k.jpg", "RGB")
        rough = load(d / f"{name}_rough_1k.jpg", "L")
        nr = np.dstack([nor[..., 0], nor[..., 1], rough])
        y, x = (i // COLS) * CELL, (i % COLS) * CELL
        albedo[y:y + CELL, x:x + CELL] = padded(diff)
        normal[y:y + CELL, x:x + CELL] = padded(nr)
    out.mkdir(parents=True, exist_ok=True)
    Image.fromarray(albedo).save(out / "terrain_albedo.jpg", quality=86, optimize=True)
    Image.fromarray(normal).save(out / "terrain_normal.jpg", quality=92, optimize=True)
    print("wrote", out / "terrain_albedo.jpg", out / "terrain_normal.jpg", albedo.shape)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
