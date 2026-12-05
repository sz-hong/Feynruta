/* 畫質與光影（光線、水面與後製；中／高畫質的寫實模型由 env_realistic.js、models_hq.js、models_bosses.js 換）。
 *
 *   APP.gfx.setup(renderer, scene, env)   world.js 建好場景後呼叫一次
 *   APP.gfx.render(scene, camera)          取代 renderer.render
 *   APP.gfx.setSize(w, h)                  視窗改變大小時
 *   APP.gfx.level / APP.gfx.spec           目前的畫質（low／medium／high）與對應設定
 *   APP.gfx.cycle()                        低 → 中 → 高 → 低（存在 localStorage，草地密度在下一座島生效）
 *
 * 中、高畫質：
 *   - 環境光照（IBL）：把天空烘成環境貼圖（PMREM），材質會反射天空的顏色，水面看得到天空與夕陽。
 *   - 後製：場景先畫到 HDR 的畫布，再做泛光（亮的地方暈開：燈籠、火盆、夕陽、水面反光）、
 *     ACES 色調對應、輕微的調色（對比、飽和、暖亮部／冷暗部）與暗角。
 * 低畫質：直接畫到螢幕（原本的做法），陰影解析度降低，不做後製與草地。
 * 預設：偵測到軟體繪圖（SwiftShader、llvmpipe）時為低，其他為高；網址 ?gfx=low|medium|high 可以指定。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const T = window.THREE;

  const LEVELS = ["low", "medium", "high"];
  const NAMES = { low: "低", medium: "中", high: "高" };
  const SPECS = {
    low:    { ratio: 1,    shadow: 1024, soft: false, post: false, env: false, grass: 0,    samples: 0 },
    medium: { ratio: 1.25, shadow: 2048, soft: true,  post: true,  env: true,  grass: 0.45, samples: 2 },
    high:   { ratio: 2,    shadow: 4096, soft: true,  post: true,  env: true,  grass: 1,    samples: 4 },
  };
  const KEY = "feyn.gfx";

  let renderer = null, scene = null, env = null, level = "high";
  let post = null, envTex = null, hemiBase = null, envExternal = false;

  function storedLevel() {
    try {
      const q = new URLSearchParams(location.search).get("gfx");
      if (LEVELS.includes(q)) return q;
      const v = localStorage.getItem(KEY);
      if (LEVELS.includes(v)) return v;
    } catch (e) { /* 私密視窗等情況拿不到 localStorage */ }
    return null;
  }

  function softwareRenderer(r) {
    try {
      const gl = r.getContext(), ext = gl.getExtension("WEBGL_debug_renderer_info");
      const name = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
      return /swiftshader|llvmpipe|software|basic render/i.test(name);
    } catch (e) { return false; }
  }

  function canPost(r) {
    return r.capabilities.isWebGL2 && (r.extensions.has("EXT_color_buffer_float") || r.extensions.has("EXT_color_buffer_half_float"));
  }

  // ------------------------------------------------------------------ 後製
  const QUAD_VS = `varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;

  function quadPass(fs, uniforms) {
    return new T.ShaderMaterial({ uniforms, vertexShader: QUAD_VS, fragmentShader: fs, depthTest: false, depthWrite: false, toneMapped: false });
  }

  function makePost() {
    const rtOpts = { type: T.HalfFloatType, minFilter: T.LinearFilter, magFilter: T.LinearFilter, depthBuffer: false };
    const scene = new T.WebGLRenderTarget(1, 1, { type: T.HalfFloatType, samples: SPECS[level].samples });
    const levels = [0, 1, 2, 3].map(() => ({ a: new T.WebGLRenderTarget(1, 1, rtOpts), b: new T.WebGLRenderTarget(1, 1, rtOpts) }));
    const quad = new T.Mesh(new T.PlaneGeometry(2, 2));
    const qScene = new T.Scene();
    qScene.add(quad);
    const qCam = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1);

    // 亮部：超過門檻的部分（柔和的膝部，避免硬邊）
    const bright = quadPass(`uniform sampler2D src; uniform float threshold, cap; varying vec2 vUv;
      void main(){ vec3 c = min(texture2D(src, vUv).rgb, vec3(threshold * cap)); float l = max(c.r, max(c.g, c.b));
        float k = clamp((l - threshold) / max(l, 1e-4), 0.0, 1.0); gl_FragColor = vec4(c * k * k, 1.0); }`,
      { src: { value: null }, threshold: { value: 1.0 }, cap: { value: 6.0 } });
    // 縮小（4 點平均）
    const down = quadPass(`uniform sampler2D src; uniform vec2 texel; varying vec2 vUv;
      void main(){ vec3 c = texture2D(src, vUv + texel * vec2(-0.5,-0.5)).rgb + texture2D(src, vUv + texel * vec2(0.5,-0.5)).rgb
        + texture2D(src, vUv + texel * vec2(-0.5,0.5)).rgb + texture2D(src, vUv + texel * vec2(0.5,0.5)).rgb; gl_FragColor = vec4(c * 0.25, 1.0); }`,
      { src: { value: null }, texel: { value: new T.Vector2() } });
    // 9 tap 高斯模糊（線性取樣，等於 17 tap）
    const blur = quadPass(`uniform sampler2D src; uniform vec2 dir; varying vec2 vUv;
      void main(){ vec3 c = texture2D(src, vUv).rgb * 0.2270270270;
        c += (texture2D(src, vUv + dir * 1.3846153846).rgb + texture2D(src, vUv - dir * 1.3846153846).rgb) * 0.3162162162;
        c += (texture2D(src, vUv + dir * 3.2307692308).rgb + texture2D(src, vUv - dir * 3.2307692308).rgb) * 0.0702702703;
        gl_FragColor = vec4(c, 1.0); }`,
      { src: { value: null }, dir: { value: new T.Vector2() } });
    // 合成：場景 + 泛光 → 曝光 → ACES → 調色 → 暗角 → sRGB
    const final = quadPass(`uniform sampler2D src, b0, b1, b2, b3; uniform float exposure, bloom, vignette, saturation, contrast;
      varying vec2 vUv;
      vec3 rrt(vec3 v){ vec3 a = v * (v + 0.0245786) - 0.000090537; vec3 b = v * (0.983729 * v + 0.4329510) + 0.238081; return a / b; }
      vec3 aces(vec3 c){
        const mat3 inM = mat3(0.59719, 0.07600, 0.02840, 0.35458, 0.90834, 0.13383, 0.04823, 0.01566, 0.83777);
        const mat3 outM = mat3(1.60475, -0.10208, -0.00327, -0.53108, 1.10813, -0.07276, -0.07367, -0.00605, 1.07602);
        c *= exposure / 0.6; c = inM * c; c = rrt(c); c = outM * c; return clamp(c, 0.0, 1.0); }
      vec3 toSRGB(vec3 c){ return mix(c * 12.92, pow(c, vec3(0.41666)) * 1.055 - 0.055, step(vec3(0.0031308), c)); }
      void main(){
        vec3 c = texture2D(src, vUv).rgb;
        vec3 bl = texture2D(b0, vUv).rgb * 0.30 + texture2D(b1, vUv).rgb * 0.30 + texture2D(b2, vUv).rgb * 0.25 + texture2D(b3, vUv).rgb * 0.25;
        c += bl * bloom;
        c = aces(c);
        float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
        c = mix(vec3(l), c, saturation);                                  // 飽和
        c = mix(c, c * vec3(1.03, 1.0, 0.95), smoothstep(0.35, 0.9, l));   // 亮部偏暖
        c = mix(c * vec3(0.95, 0.98, 1.05), c, smoothstep(0.0, 0.35, l));  // 暗部偏冷
        c = (c - 0.5) * contrast + 0.5;                                   // 對比
        vec2 d = vUv - 0.5; c *= 1.0 - vignette * smoothstep(0.25, 0.85, dot(d, d) * 2.2);
        gl_FragColor = vec4(toSRGB(clamp(c, 0.0, 1.0)), 1.0);
      }`,
      { src: { value: scene.texture }, b0: { value: levels[0].a.texture }, b1: { value: levels[1].a.texture },
        b2: { value: levels[2].a.texture }, b3: { value: levels[3].a.texture },
        exposure: { value: 1.05 }, bloom: { value: 0.45 }, vignette: { value: 0.32 }, saturation: { value: 1.04 }, contrast: { value: 1.04 } });

    function pass(material, target) {
      quad.material = material;
      renderer.setRenderTarget(target);
      renderer.render(qScene, qCam);
    }
    return {
      scene, levels, final,
      setSize(w, h) {
        scene.setSize(w, h);
        let lw = Math.max(1, w >> 1), lh = Math.max(1, h >> 1);
        levels.forEach(l => { l.a.setSize(lw, lh); l.b.setSize(lw, lh); l.w = lw; l.h = lh; lw = Math.max(1, lw >> 1); lh = Math.max(1, lh >> 1); });
      },
      render(s, cam) {
        // 曝光跟著 renderer（HDRI 天空會調低曝光）；泛光門檻一起換算，亮部的定義不變
        const ex = renderer.toneMappingExposure;
        final.uniforms.exposure.value = ex;
        // HDRI 天空整片都亮、太陽極亮：門檻拉高、上限壓低，只留柔和的太陽光暈與反光，不會把前景洗白
        bright.uniforms.threshold.value = (envExternal ? 2.0 : 1.05) / ex;
        bright.uniforms.cap.value = envExternal ? 2.0 : 6.0;
        renderer.setRenderTarget(scene);
        renderer.render(s, cam);
        bright.uniforms.src.value = scene.texture;
        pass(bright, levels[0].b);
        let src = levels[0].b;
        levels.forEach((l, i) => {
          if (i > 0) {
            down.uniforms.src.value = src.texture;
            down.uniforms.texel.value.set(1 / levels[i - 1].w, 1 / levels[i - 1].h);
            pass(down, l.b);
          }
          blur.uniforms.src.value = l.b.texture; blur.uniforms.dir.value.set(1 / l.w, 0); pass(blur, l.a);
          blur.uniforms.src.value = l.a.texture; blur.uniforms.dir.value.set(0, 1 / l.h); pass(blur, l.b);
          blur.uniforms.src.value = l.b.texture; blur.uniforms.dir.value.set(1 / l.w, 0); pass(blur, l.a);
          src = l.a;
        });
        pass(final, null);
      },
      dispose() {
        scene.dispose();
        levels.forEach(l => { l.a.dispose(); l.b.dispose(); });
        [bright, down, blur, final].forEach(m => m.dispose());
        quad.geometry.dispose();
      },
    };
  }

  // ------------------------------------------------------------------ 環境光照：把天空烘成環境貼圖
  function bakeEnvironment() {
    if (!env || !env.sky) return null;
    const pm = new T.PMREMGenerator(renderer);
    const s = new T.Scene();
    s.add(new T.Mesh(env.sky.geometry, env.sky.material));
    const rt = pm.fromScene(s, 0.02, 0.1, 400);
    pm.dispose();
    return rt.texture;
  }

  function apply() {
    const spec = SPECS[level];
    if (!renderer) return;
    renderer.setPixelRatio(Math.min(spec.ratio, window.devicePixelRatio || 1));
    renderer.shadowMap.type = spec.soft ? T.PCFSoftShadowMap : T.PCFShadowMap;
    if (env && env.sun) {
      const size = spec.shadow;
      if (env.sun.shadow.mapSize.x !== size) {
        env.sun.shadow.mapSize.set(size, size);
        if (env.sun.shadow.map) { env.sun.shadow.map.dispose(); env.sun.shadow.map = null; }
      }
    }
    renderer.shadowMap.needsUpdate = true;
    // 環境光照：天空的光由環境貼圖提供，半球光減弱，避免整體過亮
    // （HDRI 天空載入後由 env_realistic.js 管環境貼圖與半球光，這裡不再改）
    if (envExternal) {
      /* 交給 HDRI */
    } else if (spec.env) {
      if (!envTex) envTex = bakeEnvironment();
      scene.environment = envTex;
      if (env && env.hemi) env.hemi.intensity = hemiBase * 0.6;
    } else {
      scene.environment = null;
      if (env && env.hemi) env.hemi.intensity = hemiBase;
    }
    scene.traverse(o => { if (o.material) [].concat(o.material).forEach(m => { m.needsUpdate = true; }); });
    if (post) { post.dispose(); post = null; }
    if (spec.post && canPost(renderer)) {
      post = makePost();
      const size = renderer.getDrawingBufferSize(new T.Vector2());
      post.setSize(size.x, size.y);
    }
  }

  const api = {
    LEVELS, NAMES,
    get level() { return level; },
    get spec() { return SPECS[level]; },
    get name() { return NAMES[level]; },
    get postActive() { return !!post; },
    setup(r, s, e) {
      renderer = r; scene = s; env = e;
      if (!renderer) return;
      hemiBase = env && env.hemi ? env.hemi.intensity : 1;
      level = storedLevel() || (softwareRenderer(renderer) ? "low" : "high");
      apply();
    },
    /** HDRI 天空已接手環境光照（scene.environment、半球光）。 */
    useExternalEnvironment() { envExternal = true; },
    setLevel(l) {
      if (!LEVELS.includes(l) || l === level) return;
      level = l;
      try { localStorage.setItem(KEY, l); } catch (e) { /* 存不了就只在這次有效 */ }
      if (renderer) { apply(); window.dispatchEvent(new Event("resize")); }
    },
    cycle() { api.setLevel(LEVELS[(LEVELS.indexOf(level) + 1) % LEVELS.length]); return level; },
    setSize(w, h) {
      if (!renderer || !post) return;
      const pr = renderer.getPixelRatio();
      post.setSize(Math.floor(w * pr), Math.floor(h * pr));
    },
    render(s, cam) {
      if (post) post.render(s, cam);
      else renderer.render(s, cam);
    },
    /** 畫質按鈕（放在「規則」旁邊）：點一下切換低／中／高。 */
    button() {
      const ui = APP.ui;
      const b = ui.button(`畫質：${NAMES[level]}`, () => {
        api.cycle();
        b.textContent = `畫質：${NAMES[level]}`;
        ui.toast(`畫質：${NAMES[level]}${level === "low" ? "（關閉光影後製與草地，電腦較慢時使用）" : "（草地在下一次登島時更新）"}`);
      }, "small ghost");
      b.title = "低：不做光影後製；中、高：環境光照、泛光、調色、草地";
      return b;
    },
  };
  APP.gfx = api;
})();
