# 素材來源與授權

`client/web/assets/` 底下所有外部素材的出處。新增素材時請在這裡補一列。

| 檔案 | 內容 | 來源 | 授權 |
| --- | --- | --- | --- |
| `hdri/belfast_sunset_puresky_2k.hdr` | 港口、登入畫面的夕陽天空 | [Poly Haven：Belfast Sunset (Pure Sky)](https://polyhaven.com/a/belfast_sunset_puresky) | CC0 |
| `hdri/kloofendal_48d_partly_cloudy_puresky_2k.hdr` | 探險島的白天天空 | [Poly Haven：Kloofendal 48d Partly Cloudy (Pure Sky)](https://polyhaven.com/a/kloofendal_48d_partly_cloudy_puresky) | CC0 |
| `textures/terrain_albedo.jpg`、`textures/terrain_normal.jpg` | 地面貼圖集（6 種地面合併，見下方） | Poly Haven textures | CC0 |
| `textures/waternormals.jpg` | 海面波紋法線 | [three.js r160 examples](https://github.com/mrdoob/three.js/blob/r160/examples/textures/waternormals.jpg) | MIT |
| `vendor/three_examples.js` | 反射海面 `Water.js`、HDR 讀取 `RGBELoader.js` | [three.js r160 examples/jsm](https://github.com/mrdoob/three.js/tree/r160/examples/jsm) | MIT（`../THREE_LICENSE.txt`） |

地面貼圖集由 `client/tools/build_terrain_atlas.py` 從以下 Poly Haven 材質（1K JPG：diff、nor_gl、rough）產生：

| 格子 | 用途 | 材質 |
| --- | --- | --- |
| 0 | 草地 | [aerial_grass_rock](https://polyhaven.com/a/aerial_grass_rock) |
| 1 | 森林地面 | [forrest_ground_01](https://polyhaven.com/a/forrest_ground_01) |
| 2 | 沙灘 | [coast_sand_01](https://polyhaven.com/a/coast_sand_01) |
| 3 | 泥土小路、峽谷 | [rocky_trail](https://polyhaven.com/a/rocky_trail) |
| 4 | 岩壁 | [rock_face](https://polyhaven.com/a/rock_face) |
| 5 | 山頂的雪 | [snow_02](https://polyhaven.com/a/snow_02) |

既有素材：Kenney Nature Kit（CC0，`../KENNEY_LICENSE.txt`）、three.js 本體（MIT，`../THREE_LICENSE.txt`）。

## 授權規則

- **CC0**（Poly Haven、Kenney、Quaternius）：可以直接用，不必標示，但仍記在這裡。
- **CC-BY**（很多 Sketchfab 模型）：必須在這份檔案寫上作者、作品名、連結，並在 README 註明。
- **Mixamo**：可以用在作品裡，但不能把原始檔當素材再散布。GitHub 專案若是公開的，放 Mixamo 檔案前要先確認。
- 不要用：CC-BY-NC、沒標授權的模型、從商業遊戲拆出來的模型。
