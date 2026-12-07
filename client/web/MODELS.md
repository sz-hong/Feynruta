# 3D 模型庫（`models.js`）

拱心群島的 3D 模型全部以程式建模（Three.js r160），**不需要外部模型檔、不連網**，可在 `file://` 下由 QtWebEngine 直接載入。畫質「低」是低多邊形（flatShading）＋黃昏光線；中／高畫質由 `env_realistic.js`、`models_hq.js`、`models_bosses.js` 換成寫實模型。

## 檔案

| 檔案 | 用途 |
| --- | --- |
| `models.js` | 模型庫，載入後提供全域 `FEYN` |
| `env_realistic.js` | 寫實天空、海面、地面（見下方「寫實環境」） |
| `models_hq.js` | 寫實模型庫（中／高畫質）：同名換掉 `FEYN.create*`，見下方「寫實模型庫」 |
| `models_bosses.js` | 探險島的寫實 Boss 與遭遇點（`FEYN.hq.boss` 等） |
| `assets/` | HDRI、地面貼圖、three.js 範例程式；出處見 `assets/CREDITS.md` |
| `index.html`、`js/` | 整個遊戲畫面（登入、大廳、配對、8 步、揭曉、結算、學習歷程），見 specs/interfaces.md §3.3。網址加 `?mock` 用假資料預覽 |
| `gallery.html` | 模型展示頁，逐一檢視每個模型與它在遊戲中的意義 |

本機預覽（瀏覽器開 `file://` 也可以，但用 http 比較不會遇到快取問題）：

```bash
python -m http.server 8765 --directory client/web
# 開啟 http://127.0.0.1:8765/gallery.html 或 http://127.0.0.1:8765/index.html?mock&jump=INTERLEAVE
```

## 模型與遊戲名詞的對應

| 遊戲名詞 | 函式 | 說明 |
| --- | --- | --- |
| 石頭（一句話） | `createStone({ verdict, chain:false })` | 楔形拱石，正反面有判定符號，`userData.setGlow(0..1)` 控制發光 |
| 因果鏈句 | `createStone({ verdict, chain:true })` | 拱心石：較大、金框、頂端旋轉寶石 |
| 紅旗 | `createFlag({ height })` | 布面會飄動，可直接 `stone.add(flag)` |
| 押 1–3 箱 | `createCrateStack(n, { size })` | 木箱金字塔＋旋轉金幣 |
| 燈塔（提示） | `createLighthouse({ speed })` | 旋轉光束＋點光源 |
| 迷霧講法 | `createFogBank({ spread, size, opacity })` | 飄動的霧團 |
| 隊伍 | `createTeamBanner("A" \| "B")` | A 藍、B 橘 |
| 群島 | `createIsland({ radius, seed, palms, bushes, rocks, avoid, realTrees })` | `userData.heightAt(x,z)` 查地面高度；`avoid(x,z)` 回傳 true 的位置不放植物 |
| 橋頭 | `createBridgehead({ depth })`、`createLanternPost()` | 石砌橋墩與燈柱 |
| 橋的藍圖 | `createArchGuide(t => Vector3, color)` | 虛線拱 |
| 揭曉特效 | `createBurst(color)` | 光點爆發，播完自動移除 |
| 環境 | `createEnvironment(scene)` | 天空（含星星與夕陽）、波浪海面、光源、霧、陰影設定 |
| 海盜酒館（吹牛大會） | `createTavern({ sign, seed })`、`createBarrel(size, seed)`、`createMug(size)` | 木屋、會搖的招牌、飄動的骷髏旗、酒桶與燈籠柱；`userData.update(t)` 每幀呼叫 |
| 點綴 | `createPalm`、`createBush`、`createRock`、`createBoat`、`createSeagull`、`createGullFlock` | |

判定顏色 `FEYN.VERDICT_COLORS` 與遊戲畫面的圖例一致：`ok` 綠、`partial` 黃、`wrong` 紅、`pending` 灰、`irrelevant` 淡藍。

## 用法

```js
const scene = new THREE.Scene();
FEYN.createEnvironment(scene);
const stone = FEYN.createStone({ verdict: "ok", chain: true });
stone.userData.setGlow(1);
scene.add(stone);

// 每一幀
FEYN.animate(scene, seconds);   // 呼叫所有模型的 userData.update(t)（旗子飄動、波浪、光束旋轉……）
renderer.render(scene, camera);
```

renderer 建議設定：`shadowMap.enabled = true`、`toneMapping = THREE.ACESFilmicToneMapping`。遊戲裡的畫質（環境光照、泛光、調色）由 `js/gfx.js` 處理，見 specs/client-ui.md §1.3。

水面：`FEYN.waterMaterial({ color, waves, ripple, ... })`（`createOcean` 與探險島的湖都用它）：波浪法線、漣漪與天空反射；`waves: 0` 是平靜的湖面。

## 遊戲中用到的其他模型

`createAvatar`（玩家小人，`ghost` 為空位）、`createLibraryTower`（學習歷程）、`createDock`（建立場次）、`createStone({ neutral: true })`（還沒判定的石頭，刻有拱心紋）。

## 寫實環境（`env_realistic.js`）

天空、海面、地面改用真實素材，探險島的樹、岩石、灌木、蕨類、野花、寶箱、木桶也換成 Poly Haven 的模型（來源與授權見 `assets/CREDITS.md`）。登入畫面與港口各島（`createIsland`）的椰子樹也換成闊葉樹與藍花楹（`opts.realTrees: false` 可保留椰子樹）。Poly Haven 沒有椰子樹，海灣改種闊葉樹與藍花楹，另一半是 `models_hq.js` 程式建模的椰子樹。人物、房子等見下方「寫實模型庫」。

| 項目 | 做法 |
| --- | --- |
| 天空與環境光 | `FEYN.createSkyManager(renderer, scene, env)`；`sky.use("sunset")` 用在港口、登入，`sky.use("day")` 用在探險島（`world.setHomeVisible` 會自動切換）。HDRI 同時當背景與 PMREM 環境光，霧色依 HDRI 地平線自動計算，太陽方向從 HDRI 找最亮點，再把整張圖轉到 `SKIES[*].sunAzimuth` 指定的方位 |
| 海面 | three.js 的 `Water.js`（即時反射、波紋、太陽反光），由 `createEnvironment` 自動使用 |
| 模型 | `FEYN.realModel(name, { variant, height／width })` 取一個模型（幾何與材質共用）；`FEYN.realSlot(() => FEYN.realModel(...), 低多邊形)` 先放低多邊形，模型載入後自動換掉。畫質「低」一律回傳 null（沿用低多邊形）。清單見 `env_realistic.js` 的 `MODELS`，每個 `.glb` 的子節點是一個款式 |
| 地面 | `FEYN.terrainMaterial()`：6 種地面貼圖（草、森林、沙、路、岩、雪）依頂點權重混合，岩壁用三向投影；`FEYN.applyTerrainWeights(geo, fn)` 設定權重。`createIsland` 與探險島地形都會用 |

- 素材放在 `assets/`：`hdri/`、`textures/`、`models/`、`vendor/`（three.js 範例與 GLTFLoader 改成一般 `<script>`）。
- 加模型或重做：在 `client/tools/pack_polyhaven.py` 的 `TARGETS` 加一列（名稱＝Poly Haven 網址最後一段，數字＝目標三角形數），執行 `python client/tools/pack_polyhaven.py <名稱>`，再把名稱加進 `env_realistic.js` 的 `MODELS`。工具會把貼圖縮到 512、把葉片的 alpha 併進顏色貼圖、用 gltfpack 簡化。
- 樹：原檔 40 萬～380 萬面，直接簡化葉子會掉光，所以放在 `TREES`（保留葉片數、樹幹面數、放大係數、是否針葉樹），先由 `client/tools/reduce_tree.py` 把每片葉子換成一張葉片卡、隨機保留一部分並放大，樹幹另外簡化。針葉樹（`--sprites`）從葉子貼圖的 alpha 切出每束枝條，沿原本的小枝貼卡片。需要 numpy、scipy、fast-simplification。
- HDRI 用 `XMLHttpRequest` 讀取（`file://` 底下 `fetch` 不能用；QtWebEngine 已開 `LocalContentCanAccessFileUrls`）。
- 沒載入 `env_realistic.js`、HDRI 讀取失敗或瀏覽器不支援 WebGL2 時，自動退回原本的程式天空、波浪海面與低多邊形地面。
- 改地面材質：下載 Poly Haven 1K JPG（diff、nor_gl、rough）後執行 `python client/tools/build_terrain_atlas.py <材質資料夾> client/web/assets/textures`；格子順序要與 `env_realistic.js` 的 `TERRAIN` 一致。
- 一個模型換失敗（例如程式錯誤）不會拖累其他位置：`loadModels` 逐一換、錯誤只記在主控台。
- 效能：海面反射每幀多畫一次場景（512×512）。岩石、植物、道具每個 1,400～6,600 面；樹每棵約 3.4 萬面（冷杉 3 款共 5.2 萬）。42 個模型共 39 MB，建築與衣服的 PBR 材質另外 12 MB。畫質「高」整座探險島約 230 萬面（低多邊形約 14 萬）；登入畫面約 29 萬面，港口約 84 萬面。學校電腦太慢時，可在 `createRealWater` 把 `resolution` 降到 256。

## 寫實模型庫（`models_hq.js`、`models_bosses.js`）

畫質中／高時，`models_hq.js` 用同名函式換掉 `FEYN.create*`（畫質低時自動呼叫原本的版本），所以遊戲程式不用改。換掉的有：`createAvatar`、`createBoat`、`createDock`、`createLanternPost`、`createCrate`、`createCrateStack`、`createBarrel`、`createMug`、`createFlag`、`createTeamBanner`、`createSeagull`、`createGullFlock`、`createRock`、`createBush`、`createPalm`、`createLighthouse`、`createLibraryTower`、`createTavern`、`createTavernInterior`。其他寫實版放在 `FEYN.hq`：

| 函式 | 用在 |
| --- | --- |
| `FEYN.hq.warship({ sail, flag, scale, gunX, gunY })` → `{ obj, flag }` | 海上砲戰的戰艦（`js/screens/naval.js`） |
| `FEYN.hq.human(...)` | 人物（玩家、村民、學者、酒館的海盜） |
| `FEYN.hq.boss(zone, theme)` | 探險島 Boss：`zone < 0` 是群島守護者，其他依 `theme % 4` 是巨蟹守衛、貓頭鷹賢者、符文石像、霜狼。正面朝 +z、原點在腳下，有 `userData.update(t)`、`userData.hit()` |
| `villager`、`house`、`scholar`、`monster`、`ruin`、`flower`、`chest`、`gate` | 探險島的遭遇點（`js/explore/island.js` 的 `hq(...)`），互動部位和低多邊形版相同 |
| `brazier`、`reeds`、`lilyPad`、`campfire`、`logStack` | 登島處的火盆、湖邊的香蒲與睡蓮、港口的營火與柴堆 |
| `FEYN.hq.wanted()` | 現在要不要用寫實模型（畫質不是「低」） |

- 缺的素材都用 three.js 程式建模：皮膚（`MeshPhysicalMaterial` 的次表面散射近似）、頭髮、眼睛、布料（sheen＋會飄的 `cloth`）、繩索、火焰；木頭、磚、石、瓦、布、皮、金屬用 Poly Haven 的 PBR 材質（`assets/textures/pbr/`，由 `client/tools/fetch_textures.py` 下載）。
- Boss 共用 `finishBoss`：符文法陣、光柱、粒子、光暈、點光源、被打中的閃光與晃動（每隻 Boss 有自己的材質副本）。霜狼的毛是 16 層殼（每層往法線推一點、alpha 門檻越來越高）。
- 預覽：`gallery.html` 會用目前畫質顯示；要看單一模型可在主控台呼叫，例如 `FEYN.hq.boss(-1, 0)`。
- 效能：以畫面為優先，不為效能減面。寫實版每個人物約 3 萬面；Boss 1.3～5 萬面（霜狼因為毛髮殼約 23 萬面）；戰艦約 11 萬面、酒館外觀約 3 萬面。電腦跑不動時把畫質切到「低」。

## Kenney Pirate Kit（CC0）

低畫質的船取自 [Kenney Pirate Kit 2.1](https://kenney.nl/assets/pirate-kit)（CC0 1.0，授權檔 `KENNEY_PIRATE_LICENSE.txt`）：港口、場次大廳、探險島靠岸的小船用 `ship-small`，海上砲戰用 `ship-large`。中／高畫質仍用寫實的帆船與戰艦，模型載入前也先顯示這些船。

- 原檔用一張調色盤貼圖（colormap.png）上色。`client/tools/glb_to_js.py --kit "Pirate Kit (2.1)"` 取每個三角形中心的貼圖顏色，每艘船分成 8 種平塗色，轉成 `kenney_pirate.js`（併入 `window.FEYN_KENNEY_DATA`，跟 Nature Kit 共用 `FEYN.kenney()`）。
- `FEYN.createBoat({ ship, length, color })`：船頭轉成朝 +x、等比縮放到 `length`（預設 2.2）長；`color` 把白帆與旗子染成該顏色，用來分辨每個玩家的船與砲戰的隊伍。
- `kenney_pirate.js` 沒載入時，`createBoat()` 退回原本程式建模的小帆船。

## Kenney Nature Kit（CC0）

島上的椰子樹、灌木、花草、蘑菇、岩石，以及右島的營火與木柴堆，取自 [Kenney Nature Kit 2.1](https://kenney.nl/assets/nature-kit)（CC0 1.0，授權檔 `KENNEY_LICENSE.txt`；CC0 不要求標示，但我們仍註明出處）。

- `kenney_nature.js`：從 Nature Kit 的 GLB 挑 23 個模型，烘焙節點變換、依材質合併後，轉成 base64 頂點資料（約 280 KB）。用一般 `<script>` 載入，不需要 GLTFLoader（r160 的 GLTFLoader 只有 ES module 版，在 `file://` 下無法載入）。
- `FEYN.kenney(name, { height, tint })`：取得模型。`tint` 預設會把 Kenney 的青綠色葉子調成場景的綠色；`tint:false` 保留原色。
- `FEYN.kenneyNames()` 列出可用的模型；`FEYN.KENNEY_SETS` 是島嶼隨機擺放時用的分組。
- 沒有載入 `kenney_nature.js` 時，`createIsland` 自動改用程式建模的植物與石頭，畫面仍可正常顯示。

想換或增加模型：下載 Nature Kit，使用 `Models/GLTF format/*.glb`（純色、無貼圖），以 `client/tools/glb_to_js.py` 重新產生 `kenney_nature.js`：

```bash
python client/tools/glb_to_js.py "<解壓路徑>/Models/GLTF format" client/web/kenney_nature.js tree_palmTall rock_largeA ...
```

然後把名稱加進 `KENNEY_SETS`。
