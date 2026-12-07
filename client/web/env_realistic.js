/* 寫實環境：HDRI 天空與環境光、反射海面、PBR 地形材質。
 *
 * 需要先載入 three.min.js、models.js、assets/vendor/three_examples.js。任何一項缺少或載入失敗時，
 * 場景會維持 models.js 原本的程式天空、波浪海面與低多邊形地面，畫面不會壞掉。
 *
 *   FEYN.createSkyManager(renderer, scene, env)   → sky.use("sunset" | "day")
 *   FEYN.createRealWater({ size, sun })            → 反射海面（three.js Water.js）
 *   FEYN.terrainMaterial()                          → 地形材質（6 種地面貼圖混合）
 *   FEYN.applyTerrainWeights(geo, fn)               → 幫地形幾何加上每個頂點的混合權重
 *
 * 素材來源與授權見 assets/CREDITS.md。檔案用相對路徑載入，index.html 與 gallery.html 都在 client/web/。
 */
(function (global) {
  "use strict";
  const T = global.THREE, F = global.FEYN, V = global.FEYN_VENDOR || {};
  if (!T || !F) return;

  const BASE = "assets/";
  const SKIES = {
    // 港口、登入、大廳：夕陽
    sunset: {
      file: "hdri/belfast_sunset_puresky_2k.hdr", exposure: 0.5, sunAzimuth: -2.6,   // 太陽轉到左後方（登入畫面看得到夕陽）
      sunColor: 0xffc994, sunIntensity: 2.3, hemi: 0.25, rim: 0.5, water: 0x0f3a4a,
    },
    // 探險島：白天
    day: {
      file: "hdri/kloofendal_48d_partly_cloudy_puresky_2k.hdr", exposure: 0.55, sunAzimuth: 2.5,     // 左前方
      sunColor: 0xfff1dc, sunIntensity: 2.6, hemi: 0.2, rim: 0.0, water: 0x0e4a5c,
    },
  };

  // ------------------------------------------------------------------ 載入工具
  // file:// 底下 fetch() 不能用；XHR 在 QtWebEngine 開了 LocalContentCanAccessFileUrls 後可以讀本機檔
  function loadBinary(url) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("GET", url, true);
      x.responseType = "arraybuffer";
      x.onload = () => ((x.status === 200 || x.status === 0) && x.response && x.response.byteLength
        ? resolve(x.response) : reject(new Error("load failed: " + url)));
      x.onerror = () => reject(new Error("load failed: " + url));
      x.send();
    });
  }
  const texLoader = new T.TextureLoader();
  function loadTexture(file, srgb) {
    const tex = texLoader.load(BASE + file);
    tex.colorSpace = srgb ? T.SRGBColorSpace : T.NoColorSpace;
    return tex;
  }

  // three.js 的 ACESFilmicToneMapping，用來讓霧的顏色與天空背景在畫面上一致（霧是在 tone mapping 之後才混色）
  function acesDisplay(rgb, exposure) {
    const e = exposure / 0.6, [r, g, b] = rgb.map(v => v * e);
    const i = [0.59719 * r + 0.35458 * g + 0.04823 * b, 0.07600 * r + 0.90834 * g + 0.01566 * b, 0.02840 * r + 0.13383 * g + 0.83777 * b];
    const f = i.map(v => (v * (v + 0.0245786) - 0.000090537) / (v * (0.983729 * v + 0.4329510) + 0.238081));
    const o = [1.60475 * f[0] - 0.53108 * f[1] - 0.07367 * f[2], -0.10208 * f[0] + 1.10813 * f[1] - 0.00605 * f[2], -0.00327 * f[0] - 0.07276 * f[1] + 1.07602 * f[2]];
    return o.map(v => { v = Math.min(1, Math.max(0, v)); return v <= 0.0031308 ? v * 12.92 : 1.055 * Math.pow(v, 1 / 2.4) - 0.055; });
  }

  /**
   * 從 HDR 資料找太陽方向，並把整張圖水平旋轉，讓太陽落在 targetAz 的方位
   * （r160 還沒有 scene.backgroundRotation，所以直接轉資料）。回傳太陽方向與地平線顏色。
   */
  function analyseHdr(tex, targetAz) {
    const { width: W, height: H, data } = tex.image;
    const half = tex.type === T.HalfFloatType, get = half ? i => T.DataUtils.fromHalfFloat(data[i]) : i => data[i];
    let best = -1, br = 0, bc = 0;
    for (let r = 0; r < H / 2; r += 2) {               // 第 0 列是天頂
      for (let c = 0; c < W; c += 4) {
        const i = (r * W + c) * 4, L = 0.2126 * get(i) + 0.7152 * get(i + 1) + 0.0722 * get(i + 2);
        if (L > best) { best = L; br = r; bc = c; }
      }
    }
    let az = ((bc + 0.5) / W - 0.5) * Math.PI * 2;
    if (targetAz != null) {
      const shift = ((Math.round((targetAz - az) / (Math.PI * 2) * W) % W) + W) % W;
      if (shift) {
        const row = new data.constructor(W * 4);
        for (let r = 0; r < H; r++) {
          const o = r * W * 4;
          row.set(data.subarray(o, o + W * 4));
          data.set(row.subarray((W - shift) * 4), o);
          data.set(row.subarray(0, (W - shift) * 4), o + shift * 4);
        }
        az += shift / W * Math.PI * 2;
      }
    }
    // 地平線顏色：取仰角 0～5° 的像素，去掉最亮的 1/4（太陽附近），其餘平均
    const px = [];
    for (let r = Math.floor(H * (0.5 - 0.05 / Math.PI * 2)); r < H / 2; r++) {
      for (let c = 0; c < W; c += 8) { const i = (r * W + c) * 4; px.push([get(i), get(i + 1), get(i + 2)]); }
    }
    px.sort((a, b) => (a[0] + a[1] + a[2]) - (b[0] + b[1] + b[2]));
    const keep = px.slice(0, Math.max(1, Math.floor(px.length * 0.75)));
    const horizon = [0, 1, 2].map(k => keep.reduce((s, p) => s + p[k], 0) / keep.length);
    const el = (0.5 - (br + 0.5) / H) * Math.PI;
    const sunDir = new T.Vector3(Math.cos(az) * Math.cos(el), Math.sin(el), Math.sin(az) * Math.cos(el)).normalize();
    return { sunDir, horizon };
  }

  // ------------------------------------------------------------------ 天空
  /**
   * 管理 HDRI 天空：背景、環境光（PMREM）、霧色、太陽方向。
   * 每張 HDRI 第一次 use() 時才載入；載入失敗就保留原本的程式天空。
   */
  function createSkyManager(renderer, scene, env) {
    if (!renderer || !V.RGBELoader) return null;
    const pmrem = new T.PMREMGenerator(renderer);
    const cache = {};
    let current = null, want = null;
    env.sunOffset = env.sunOffset || env.sun.position.clone();

    function load(name) {
      if (!cache[name]) {
        const p = SKIES[name];
        cache[name] = loadBinary(BASE + p.file).then(buf => {
          const d = new V.RGBELoader().parse(buf);
          const tex = new T.DataTexture(d.data, d.width, d.height, T.RGBAFormat, d.type);
          tex.colorSpace = T.LinearSRGBColorSpace;
          tex.minFilter = tex.magFilter = T.LinearFilter;
          tex.generateMipmaps = false;
          tex.flipY = true;
          tex.mapping = T.EquirectangularReflectionMapping;
          tex.needsUpdate = true;
          const info = analyseHdr(tex, p.sunAzimuth);
          const envMap = pmrem.fromEquirectangular(tex).texture;
          return Object.assign({ name, tex, envMap }, info);
        });
        cache[name].catch(e => console.warn("[sky]", e.message));
      }
      return cache[name];
    }

    function apply(s) {
      const p = SKIES[s.name];
      current = s.name;
      scene.background = s.tex;
      scene.environment = s.envMap;
      if (env.sky) env.sky.visible = false;           // 程式天空（含星星）只在沒有 HDRI 時使用
      renderer.toneMappingExposure = p.exposure;
      const fog = acesDisplay(s.horizon, p.exposure);
      if (scene.fog) scene.fog.color.setRGB(fog[0], fog[1], fog[2], T.LinearSRGBColorSpace);
      // 陰影要看得清楚：太陽方位照 HDRI，但仰角至少 35°（夕陽貼著地平線會讓影子拉到畫面外）
      const dir = s.sunDir.clone();
      const minEl = 0.61, el = Math.asin(Math.min(1, dir.y));
      if (el < minEl) { const h = Math.hypot(dir.x, dir.z) || 1; dir.set(dir.x / h * Math.cos(minEl), Math.sin(minEl), dir.z / h * Math.cos(minEl)); }
      env.sunOffset.copy(dir).multiplyScalar(25);
      env.sun.position.copy(env.sun.target.position).add(env.sunOffset);
      env.sun.color.setHex(p.sunColor);
      env.sun.intensity = p.sunIntensity;
      env.hemi.intensity = p.hemi;
      if (env.rim) env.rim.intensity = p.rim;
      if (env.ocean && env.ocean.userData.setSky) env.ocean.userData.setSky(s.sunDir, p.sunColor, p.water);
    }

    return {
      /** 切換天空；回傳 Promise（載入失敗時 resolve(false)）。 */
      use(name) {
        want = name;
        if (current === name) return Promise.resolve(true);
        return load(name).then(s => { if (want === name) apply(s); return true; }, () => false);
      },
      preload(name) { load(name).catch(() => {}); },
      get current() { return current; },
    };
  }

  // ------------------------------------------------------------------ 海面
  let _waterNormals = null;
  /** three.js Water.js 的反射海面。opts.size：邊長；opts.alpha：透明度（看得到淺灘）。 */
  function createRealWater(opts = {}) {
    if (!V.Water) return null;
    if (!_waterNormals) {
      _waterNormals = loadTexture("textures/waternormals.jpg", false);
      _waterNormals.wrapS = _waterNormals.wrapT = T.RepeatWrapping;
    }
    const size = opts.size ?? 400;
    const water = new V.Water(new T.PlaneGeometry(size, size), {
      textureWidth: opts.resolution ?? 512, textureHeight: opts.resolution ?? 512,
      waterNormals: _waterNormals,
      sunDirection: new T.Vector3(-0.5, 0.5, -0.7).normalize(),
      sunColor: 0xffffff, waterColor: 0x0f3a4a,
      distortionScale: 1.6, alpha: opts.alpha ?? 0.9, fog: true,
    });
    water.rotation.x = -Math.PI / 2;
    water.material.transparent = (opts.alpha ?? 0.9) < 1;
    water.material.uniforms.size.value = 6.0;      // 波紋大小：數字越大波紋越細
    // 原版的基礎反射率 0.3 是給遼闊海面用的；近看小島時太像鏡子，改成接近真實水面的 0.04
    water.material.fragmentShader = water.material.fragmentShader.replace("float rf0 = 0.3;", "float rf0 = 0.04;");
    water.receiveShadow = false;      // 水面上不畫硬邊的陰影
    water.userData.update = t => { water.material.uniforms.time.value = t * 0.35; };
    water.userData.setSky = (sunDir, sunColor, waterColor) => {
      const u = water.material.uniforms;
      u.sunDirection.value.copy(sunDir).normalize();
      u.sunColor.value.setHex(sunColor);
      u.waterColor.value.setHex(waterColor);
    };
    return water;
  }

  // ------------------------------------------------------------------ 地形
  // 地面貼圖集的格子順序，必須與 client/tools/build_terrain_atlas.py 的 LAYERS 一致
  const TERRAIN = { GRASS: 0, FOREST: 1, SAND: 2, PATH: 3, ROCK: 4, SNOW: 5 };
  const ATLAS = { cols: 3, rows: 2, tile: 768, pad: 96 };
  let _terrainTex = null;

  /**
   * 地形材質：依頂點屬性 splatA（草、森林、沙、路）與 splatB（岩、雪）混合 6 種地面。
   * 岩壁用三向投影，陡坡不會被拉長。頂點色（color）乘在最後，用來調各區的色調與水下變暗。
   */
  function terrainMaterial(opts = {}) {
    if (!_terrainTex) {
      const a = loadTexture("textures/terrain_albedo.jpg", true), n = loadTexture("textures/terrain_normal.jpg", false);
      for (const t of [a, n]) { t.anisotropy = 4; t.wrapS = t.wrapT = T.ClampToEdgeWrapping; }
      _terrainTex = { a, n };
    }
    const m = new T.MeshStandardMaterial({ vertexColors: true, roughness: 1, metalness: 0 });
    const cell = ATLAS.tile + ATLAS.pad * 2, W = ATLAS.cols * cell;
    m.onBeforeCompile = sh => {
      sh.uniforms.tAlbedo = { value: _terrainTex.a };
      sh.uniforms.tNormalRough = { value: _terrainTex.n };
      sh.uniforms.uScale = { value: opts.scale ?? 0.55 };
      sh.vertexShader = sh.vertexShader
        .replace("#include <common>", `#include <common>
          attribute vec4 splatA; attribute vec2 splatB;
          varying vec4 vSplatA; varying vec2 vSplatB; varying vec3 vWPos; varying vec3 vWNrm;`)
        .replace("#include <begin_vertex>", `#include <begin_vertex>
          vSplatA = splatA; vSplatB = splatB;
          vWPos = (modelMatrix * vec4(transformed, 1.0)).xyz;
          vWNrm = normalize(mat3(modelMatrix) * objectNormal);`);
      sh.fragmentShader = sh.fragmentShader
        .replace("#include <common>", `#include <common>
          uniform sampler2D tAlbedo; uniform sampler2D tNormalRough; uniform float uScale;
          varying vec4 vSplatA; varying vec2 vSplatB; varying vec3 vWPos; varying vec3 vWNrm;
          const vec2 GRID = vec2(${ATLAS.cols}.0, ${ATLAS.rows}.0);
          const float INNER = ${(ATLAS.tile / cell).toFixed(6)};
          const float PADF = ${(ATLAS.pad / cell).toFixed(6)};
          const float MAXD = ${(64 / W).toFixed(6)};     // 限制 mipmap 層級，避免讀到隔壁格
          vec3 tAcc; vec3 tPert; float tRough;
          // 導數在分支之前先算好（非一致的控制流程裡 dFdx 沒有定義）
          void tSample(float idx, vec2 uv, vec2 ddx, vec2 ddy, vec3 T, vec3 B, float w) {
            vec2 cell = vec2(mod(idx, GRID.x), GRID.y - 1.0 - floor(idx / GRID.x));
            vec2 g = vec2(INNER) / GRID;
            vec2 dx = ddx * g, dy = ddy * g;
            float m = max(length(dx), length(dy));
            if (m > MAXD) { dx *= MAXD / m; dy *= MAXD / m; }
            vec2 st = (cell + PADF + fract(uv) * INNER) / GRID;
            vec3 a = textureGrad(tAlbedo, st, dx, dy).rgb;
            vec3 nr = textureGrad(tNormalRough, st, dx, dy).rgb;
            vec2 n = nr.rg * 2.0 - 1.0;
            tAcc += a * w; tPert += (T * n.x + B * n.y) * w; tRough += nr.b * w;
          }`)
        .replace("#include <map_fragment>", `
          float wt[6];
          wt[0] = vSplatA.x; wt[1] = vSplatA.y; wt[2] = vSplatA.z; wt[3] = vSplatA.w; wt[4] = vSplatB.x; wt[5] = vSplatB.y;
          float wsum = 0.0;
          for (int i = 0; i < 6; i++) { wt[i] = pow(max(wt[i], 0.0), 1.6); wsum += wt[i]; }
          tAcc = vec3(0.0); tPert = vec3(0.0); tRough = 0.0;
          vec3 wn = normalize(vWNrm);
          vec2 uvTop = vec2(vWPos.x, -vWPos.z) * uScale;
          vec2 uvF = vec2(vWPos.x, vWPos.y) * uScale, uvS = vec2(-vWPos.z, vWPos.y) * uScale;
          vec2 dTx = dFdx(uvTop), dTy = dFdy(uvTop), dFx = dFdx(uvF), dFy = dFdy(uvF), dSx = dFdx(uvS), dSy = dFdy(uvS);
          for (int i = 0; i < 6; i++) {
            float w = wt[i] / max(wsum, 1e-4);
            if (w < 0.004) continue;
            if (i == 4) {   // 岩壁：三向投影
              vec3 bw = pow(abs(wn), vec3(4.0)); bw /= (bw.x + bw.y + bw.z);
              if (bw.y > 0.01) tSample(4.0, uvTop, dTx, dTy, vec3(1,0,0), vec3(0,0,-1), w * bw.y);
              if (bw.z > 0.01) tSample(4.0, uvF, dFx, dFy, vec3(1,0,0), vec3(0,1,0), w * bw.z);
              if (bw.x > 0.01) tSample(4.0, uvS, dSx, dSy, vec3(0,0,-1), vec3(0,1,0), w * bw.x);
            } else {
              tSample(float(i), uvTop, dTx, dTy, vec3(1,0,0), vec3(0,0,-1), w);
            }
          }
          diffuseColor.rgb *= tAcc;`)
        .replace("#include <roughnessmap_fragment>", "float roughnessFactor = clamp(tRough, 0.3, 1.0);")
        .replace("#include <normal_fragment_maps>", `
          vec3 pw = normalize(wn + tPert * ${(opts.normalStrength ?? 1.0).toFixed(2)});
          normal = normalize((viewMatrix * vec4(pw, 0.0)).xyz);`);
    };
    m.customProgramCacheKey = () => "feyn-terrain";
    return m;
  }

  /**
   * geo 必須是 indexed（頂點共用，才有平滑法線）並已 computeVertexNormals()。
   * fn(x, y, z, ny, i) 回傳 { w: [草, 森林, 沙, 路, 岩, 雪], tint: THREE.Color（可省略）}。
   */
  function applyTerrainWeights(geo, fn) {
    const pos = geo.attributes.position, nrm = geo.attributes.normal, n = pos.count;
    const a = new Float32Array(n * 4), b = new Float32Array(n * 2), col = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const r = fn(pos.getX(i), pos.getY(i), pos.getZ(i), nrm.getY(i), i);
      const w = r.w;
      a[i * 4] = w[0] || 0; a[i * 4 + 1] = w[1] || 0; a[i * 4 + 2] = w[2] || 0; a[i * 4 + 3] = w[3] || 0;
      b[i * 2] = w[4] || 0; b[i * 2 + 1] = w[5] || 0;
      const t = r.tint;
      col[i * 3] = t ? t.r : 1; col[i * 3 + 1] = t ? t.g : 1; col[i * 3 + 2] = t ? t.b : 1;
    }
    geo.setAttribute("splatA", new T.BufferAttribute(a, 4));
    geo.setAttribute("splatB", new T.BufferAttribute(b, 2));
    geo.setAttribute("color", new T.BufferAttribute(col, 3));
    return geo;
  }

  // ------------------------------------------------------------------ 模型（Poly Haven，已簡化成遊戲用）
  // 每個 .glb 的每個子節點是一個「款式」（例如 fern_02 有 4 叢不同的蕨）。由 client/tools/pack_polyhaven.py 產生。
  const MODELS = [
    "boulder_01", "namaqualand_boulder_02", "rock_moss_set_01", "rock_07",
    "fern_02", "shrub_02", "shrub_03", "flower_gazania", "nettle_plant",
    "tree_stump_01", "dead_tree_trunk", "quiver_tree_02",
    "island_tree_01", "island_tree_02", "tree_small_02", "jacaranda_tree", "fir_sapling_medium",
    "treasure_chest", "wooden_barrels_01", "wooden_crate_01",
    // v12：船、碼頭、燈籠、酒館家具、雕像、城門、武器、港口雜物（models_hq.js 用）
    "dutch_ship_medium", "dutch_ship_large_01", "cannon_01",
    "wooden_lantern_01", "Lantern_01", "lantern_chandelier_01", "bar_chair_round_01", "wooden_stool_01", "wine_barrel_01", "wine_bottles_01", "brass_goblets", "jug_01", "wooden_bookshelf_worn",
    "wooden_bucket_01", "lion_head",
    "ornate_war_hammer", "kite_shield", "antique_estoc", "fishermans_hat", "wicker_basket_01",
    "spinning_wheel_01", "book_encyclopedia_set_01",
  ];
  const _models = {};          // name → { whole: Group, variants: [Group] }（底部中心在原點）
  const _pendingSlots = [];
  let _modelsPromise = null, _modelsLoaded = false;

  /** 畫質「低」不用寫實模型（沿用低多邊形），其他畫質有載入就用。 */
  function realModelsWanted() {
    const gfx = global.APP && global.APP.gfx;
    return !(gfx && gfx.level === "low");
  }

  function centred(obj) {
    obj.updateMatrixWorld(true);
    const box = new T.Box3().setFromObject(obj), c = box.getCenter(new T.Vector3());
    const g = new T.Group();
    obj.position.x -= c.x; obj.position.z -= c.z; obj.position.y -= box.min.y;
    g.add(obj);
    g.userData.size = box.getSize(new T.Vector3());
    return g;
  }

  function loadModels() {
    if (_modelsPromise) return _modelsPromise;
    if (!V.GLTFLoader) return (_modelsPromise = Promise.resolve(false));
    const loader = new V.GLTFLoader();
    _modelsPromise = Promise.all(MODELS.map(name => loadBinary(BASE + "models/" + name + ".glb")
      .then(buf => new Promise((res, rej) => loader.parse(buf, "", res, rej)))
      .then(gltf => {
        const root = gltf.scene;
        root.traverse(o => {
          if (!o.isMesh) return;
          o.castShadow = true; o.receiveShadow = true;
          [].concat(o.material).forEach(m => {
            if (!(m.alphaTest > 0)) return;
            m.side = T.DoubleSide; o.castShadow = true;
            // 樹葉、草叢邊緣：寫實模型只在中／高畫質使用，那時畫面有 MSAA（後製的多重取樣畫布），
            // 用 alpha-to-coverage 把鏤空邊緣變成平滑的半透明，不會一粒一粒閃爍；不增加 draw call
            m.alphaToCoverage = true;
            m.alphaTest = Math.min(m.alphaTest, 0.4);
          });
        });
        const variants = root.children.slice().map(ch => centred(ch.clone()));
        _models[name] = { whole: centred(root), variants };
      })
      .catch(e => console.warn("[models]", name, e.message))))
      .then(() => {
        _modelsLoaded = true;
        // 一個換失敗不能拖累其他的（不然後面的全都停在低多邊形）
        _pendingSlots.splice(0).forEach(f => { try { f(); } catch (e) { console.warn("[models] slot", e && e.message, e && e.stack && e.stack.split("\n")[1]); } });
        return true;
      });
    return _modelsPromise;
  }

  /**
   * 取得一個寫實模型（新的 Group，幾何與材質共用）。沒載入、畫質低或沒有這個模型時回傳 null。
   * opts.variant：第幾款（超過會繞回來；省略＝整個檔案）；opts.height／opts.width：縮放到指定高度或寬度。
   */
  function realModel(name, opts = {}) {
    if (!realModelsWanted()) return null;
    const m = _models[name];
    if (!m) return null;
    const src = opts.variant == null ? m.whole : m.variants[opts.variant % m.variants.length];
    const g = src.clone();
    const s = src.userData.size;
    let k = 1;
    if (opts.height) k = opts.height / Math.max(s.y, 1e-3);
    else if (opts.width) k = opts.width / Math.max(s.x, s.z, 1e-3);
    g.scale.setScalar(k);
    g.userData.size = s.clone().multiplyScalar(k);
    return g;
  }

  /**
   * 放一個「之後會換成寫實模型」的位置：先放 fallback（低多邊形），模型載入完成後自動換掉。
   * make() 要是確定的（隨機數請先取好），回傳 realModel(...) 的結果。
   */
  function realSlot(make, fallback) {
    const g = new T.Group();
    const swap = () => {
      const m = make();
      if (!m) return false;
      g.clear();
      g.add(m);
      return true;
    };
    if (!swap()) {
      if (fallback) g.add(fallback);
      if (!_modelsLoaded && realModelsWanted() && V.GLTFLoader) _pendingSlots.push(swap);
    }
    return g;
  }

  if (global.document && V.GLTFLoader) loadModels();

  const realTerrain = !!(global.document && global.WebGL2RenderingContext);   // textureGrad 需要 WebGL2
  Object.assign(F, {
    createSkyManager, createRealWater, terrainMaterial: realTerrain ? terrainMaterial : null,
    applyTerrainWeights, TERRAIN, SKIES,
    loadModels, realModel, realSlot, realModelsWanted, REAL_MODELS: MODELS,
  });
})(window);
