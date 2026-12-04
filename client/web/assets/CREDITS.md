# 素材來源與授權

`client/web/assets/` 底下所有外部素材的出處。新增素材時請在這裡補一列。

| 檔案 | 內容 | 來源 | 授權 |
| --- | --- | --- | --- |
| `hdri/belfast_sunset_puresky_2k.hdr` | 港口、登入畫面的夕陽天空 | [Poly Haven：Belfast Sunset (Pure Sky)](https://polyhaven.com/a/belfast_sunset_puresky) | CC0 |
| `hdri/kloofendal_48d_partly_cloudy_puresky_2k.hdr` | 探險島的白天天空 | [Poly Haven：Kloofendal 48d Partly Cloudy (Pure Sky)](https://polyhaven.com/a/kloofendal_48d_partly_cloudy_puresky) | CC0 |
| `textures/terrain_albedo.jpg`、`textures/terrain_normal.jpg` | 地面貼圖集（6 種地面合併，見下方） | Poly Haven textures | CC0 |
| `textures/waternormals.jpg` | 海面波紋法線 | [three.js r160 examples](https://github.com/mrdoob/three.js/blob/r160/examples/textures/waternormals.jpg) | MIT |
| `vendor/three_examples.js` | 反射海面 `Water.js`、HDR 讀取 `RGBELoader.js` | [three.js r160 examples/jsm](https://github.com/mrdoob/three.js/tree/r160/examples/jsm) | MIT（`../THREE_LICENSE.txt`） |
| `vendor/three_gltf.js` | 模型讀取 `GLTFLoader.js` | [three.js r160 examples/jsm](https://github.com/mrdoob/three.js/tree/r160/examples/jsm) | MIT（`../THREE_LICENSE.txt`） |
| `models/boulder_01.glb` | 巨石（關卡岩壁、峽谷） | [Poly Haven：boulder_01](https://polyhaven.com/a/boulder_01) | CC0 |
| `models/namaqualand_boulder_02.glb` | 岩石（關卡岩壁、峽谷） | [Poly Haven：namaqualand_boulder_02](https://polyhaven.com/a/namaqualand_boulder_02) | CC0 |
| `models/rock_moss_set_01.glb` | 長苔的岩石 6 款（關卡岩壁、峽谷） | [Poly Haven：rock_moss_set_01](https://polyhaven.com/a/rock_moss_set_01) | CC0 |
| `models/rock_07.glb` | 岩石（峽谷、山頂） | [Poly Haven：rock_07](https://polyhaven.com/a/rock_07) | CC0 |
| `models/fern_02.glb` | 蕨類 4 款（海灣、森林） | [Poly Haven：fern_02](https://polyhaven.com/a/fern_02) | CC0 |
| `models/shrub_02.glb` | 開花灌木 4 款（海灣） | [Poly Haven：shrub_02](https://polyhaven.com/a/shrub_02) | CC0 |
| `models/shrub_03.glb` | 灌木 4 款（海灣） | [Poly Haven：shrub_03](https://polyhaven.com/a/shrub_03) | CC0 |
| `models/flower_gazania.glb` | 橘色野花 8 款（海灣） | [Poly Haven：flower_gazania](https://polyhaven.com/a/flower_gazania) | CC0 |
| `models/nettle_plant.glb` | 蕁麻 6 款（森林） | [Poly Haven：nettle_plant](https://polyhaven.com/a/nettle_plant) | CC0 |
| `models/tree_stump_01.glb` | 樹樁（森林） | [Poly Haven：tree_stump_01](https://polyhaven.com/a/tree_stump_01) | CC0 |
| `models/dead_tree_trunk.glb` | 倒木（森林） | [Poly Haven：dead_tree_trunk](https://polyhaven.com/a/dead_tree_trunk) | CC0 |
| `models/quiver_tree_02.glb` | 箭袋樹（海灣，少量） | [Poly Haven：quiver_tree_02](https://polyhaven.com/a/quiver_tree_02) | CC0 |
| `models/island_tree_01.glb` | 海灣的闊葉樹（村莊、海灘） | [Poly Haven：island_tree_01](https://polyhaven.com/a/island_tree_01) | CC0 |
| `models/island_tree_02.glb` | 海灣的闊葉樹 | [Poly Haven：island_tree_02](https://polyhaven.com/a/island_tree_02) | CC0 |
| `models/tree_small_02.glb` | 海灣的小樹 | [Poly Haven：tree_small_02](https://polyhaven.com/a/tree_small_02) | CC0 |
| `models/jacaranda_tree.glb` | 藍花楹（海灣，較高） | [Poly Haven：jacaranda_tree](https://polyhaven.com/a/jacaranda_tree) | CC0 |
| `models/fir_sapling_medium.glb` | 冷杉 3 款（森林、雪山） | [Poly Haven：fir_sapling_medium](https://polyhaven.com/a/fir_sapling_medium) | CC0 |
| `models/treasure_chest.glb` | 寶箱（第 3 款，蓋子會打開） | [Poly Haven：treasure_chest](https://polyhaven.com/a/treasure_chest) | CC0 |
| `models/wooden_barrels_01.glb` | 木桶（村莊屋旁） | [Poly Haven：wooden_barrels_01](https://polyhaven.com/a/wooden_barrels_01) | CC0 |
| `models/wooden_crate_01.glb` | 木箱（村莊屋旁） | [Poly Haven：wooden_crate_01](https://polyhaven.com/a/wooden_crate_01) | CC0 |

地面貼圖集由 `client/tools/build_terrain_atlas.py` 從以下 Poly Haven 材質（1K JPG：diff、nor_gl、rough）產生：

| 格子 | 用途 | 材質 |
| --- | --- | --- |
| 0 | 草地 | [aerial_grass_rock](https://polyhaven.com/a/aerial_grass_rock) |
| 1 | 森林地面 | [forrest_ground_01](https://polyhaven.com/a/forrest_ground_01) |
| 2 | 沙灘 | [coast_sand_01](https://polyhaven.com/a/coast_sand_01) |
| 3 | 泥土小路、峽谷 | [rocky_trail](https://polyhaven.com/a/rocky_trail) |
| 4 | 岩壁 | [rock_face](https://polyhaven.com/a/rock_face) |
| 5 | 山頂的雪 | [snow_02](https://polyhaven.com/a/snow_02) |

模型由 `client/tools/pack_polyhaven.py` 從 Poly Haven 1K glTF 簡化而成（貼圖縮到 512，面數見該檔的 `TARGETS`）；樹另外用 `client/tools/reduce_tree.py` 把葉子換成葉片卡（參數見 `TREES`）。

既有素材：Kenney Nature Kit（CC0，`../KENNEY_LICENSE.txt`）、three.js 本體（MIT，`../THREE_LICENSE.txt`）。

## 授權規則

- **CC0**（Poly Haven、Kenney、Quaternius）：可以直接用，不必標示，但仍記在這裡。
- **CC-BY**（很多 Sketchfab 模型）：必須在這份檔案寫上作者、作品名、連結，並在 README 註明。
- **Mixamo**：可以用在作品裡，但不能把原始檔當素材再散布。GitHub 專案若是公開的，放 Mixamo 檔案前要先確認。
- 不要用：CC-BY-NC、沒標授權的模型、從商業遊戲拆出來的模型。
