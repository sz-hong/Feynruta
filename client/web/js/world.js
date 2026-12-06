/* 持久的 3D 世界：群島場景、相機轉場、滑鼠點選。各畫面在這個世界裡加減物件。 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const F = window.FEYN;

  const host = document.getElementById("scene");
  let renderer = null;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });   // 雙顯卡時用獨立顯卡
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.05;
    host.appendChild(renderer.domElement);
  } catch (e) {
    renderer = null;
  }
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 400);
  const env = F.createEnvironment(scene);
  if (APP.gfx) APP.gfx.setup(renderer, scene, env);   // 畫質：環境光照、後製、陰影解析度（js/gfx.js）
  // HDRI 天空（env_realistic.js）：港口用夕陽，探險島用白天；載入失敗時維持程式天空與 gfx 烘的環境光
  const skies = F.createSkyManager ? F.createSkyManager(renderer, scene, env) : null;
  if (skies) skies.use("sunset").then(ok => { if (ok && APP.gfx) APP.gfx.useExternalEnvironment(); skies.preload("day"); });

  // ---------------------------------------------------------------- 固定場景：兩座主島、燈塔、圖書塔、碼頭
  const islandL = F.createIsland({ radius: 4.8, seed: 3, palms: 4, bushes: 7,
    avoid: (x, z) => Math.hypot(x + 2.4, z + 1.0) < 1.6 || Math.hypot(x + 1, z - 2.4) < 1.6 });
  islandL.position.x = -11.5;
  const islandR = F.createIsland({ radius: 4.8, seed: 11, palms: 4, bushes: 7,
    avoid: (x, z) => Math.hypot(x - 1.6, z + 2.0) < 1.8 || Math.hypot(x - 0.8, z - 3.3) < 1.5 });
  islandR.position.x = 11.5;
  scene.add(islandL, islandR);
  const groundL = (x, z) => islandL.userData.heightAt(x - islandL.position.x, z - islandL.position.z);
  const groundR = (x, z) => islandR.userData.heightAt(x - islandR.position.x, z - islandR.position.z);
  const ground = (x, z) => (x < 0 ? groundL(x, z) : groundR(x, z));

  const lighthouse = F.createLighthouse();
  lighthouse.position.set(-2.4, islandL.userData.heightAt(-2.4, -1.0) - 0.1, -1.0);
  lighthouse.rotation.y = 0.6;
  islandL.add(lighthouse);

  const library = F.createLibraryTower();
  library.position.set(1.6, islandR.userData.heightAt(1.6, -2.0) - 0.05, -2.0);
  library.rotation.y = 2.3;
  islandR.add(library);

  const dock = F.createDock({ length: 3.6 });
  dock.position.set(0.6, -0.1, 4.0);
  dock.rotation.y = -Math.PI / 2;
  islandR.add(dock);
  const boat = F.createBoat({ y: 0.05 });
  boat.position.set(12.9, 0.05, 7.8);
  boat.rotation.y = Math.PI / 2;
  scene.add(boat);

  const decor = [["campfire_stones", -1.0, 2.4, 0.3], ["log_stack", -0.2, 2.9, 0.45]];
  for (const [name, x, z, h] of decor) {
    const hqName = name === "campfire_stones" ? "campfire" : "logStack";     // 中／高畫質：程式建模的寫實營火與柴堆
    const m = F.hq && F.hq.wanted() ? F.hq[hqName]() : F.kenney(name, { height: h, tint: false });
    if (!m) continue;
    m.position.set(x, islandL.userData.heightAt(x, z) - 0.03, z);
    m.rotation.y = x * 2;
    islandL.add(m);
  }
  if (F.kenneyAvailable("campfire_stones")) {
    const fire = F.createGlow(0xff9a3c, 1.6, 0.8);
    fire.position.set(-1.0, islandL.userData.heightAt(-1.0, 2.4) + 0.25, 2.4);
    fire.userData.update = t => { fire.material.opacity = 0.65 + Math.sin(t * 9) * 0.1 + Math.sin(t * 23) * 0.06; };
    islandL.add(fire);
  }

  const gulls = F.createGullFlock({ count: 4, radius: 10 });
  gulls.position.set(0, 10, -3);
  scene.add(gulls);
  const fogs = [];
  for (const [x, z, s] of [[-28, -34, 9], [24, -38, 10], [38, 2, 7], [-38, 8, 7], [0, -52, 12]]) {
    const fog = F.createFogBank({ seed: x + 100, spread: s * 1.4, size: s * 0.8, opacity: 0.45 });
    fog.position.set(x, 1, z);
    scene.add(fog);
    fogs.push(fog);
  }
  // AI 判定中的迷霧：平常看不見，setMist(true) 時湧進海峽
  const mist = F.createFogBank({ seed: 77, count: 14, spread: 22, size: 6, opacity: 0 });
  mist.position.set(0, 1.5, 0);
  scene.add(mist);
  let mistTarget = 0;

  // ---------------------------------------------------------------- 相機：以「目標點 + 球座標」描述，畫面切換時平滑移動
  const PRESETS = {
    login:    { target: [-11.5, 4.2, -1.0], r: 14, az: 0.62, pol: 1.62 },
    lobby:    { target: [0, 0, 14], r: 36, az: 0.0, pol: 0.86 },   // 較低的角度俯視自己的船（follow 會把目標移到船上）
    room:     { target: [0, 1.8, 0], r: 25, az: 0.0, pol: 1.12 },
    game:     { target: [0, 2.4, 0], r: 31, az: 0.0, pol: 1.08 },
    learning: { target: [13.1, 2.6, -2.0], r: 11.5, az: 2.25, pol: 1.3 },
  };
  const rig = { target: new THREE.Vector3(...PRESETS.login.target), r: PRESETS.login.r, az: PRESETS.login.az, pol: PRESETS.login.pol };
  let tween = null, orbitEnabled = false, idleSway = true, follow = null, lastNow = 0, sunAt = false;
  scene.add(env.sun.target);
  const user = { az: 0, pol: 0, r: 1, lastInput: -1e9 };
  let shakeLeft = 0, shakeDur = 1, shakeAmp = 0;
  let indoorBase = null;

  function flyTo(name, ms = 1800, opts = {}) {
    const p = typeof name === "string" ? PRESETS[name] : name;
    if (APP.reducedMotion && APP.reducedMotion()) ms = 1;          // 減少動態效果：鏡頭直接切過去（uxredesign R13）
    tween = {
      from: { target: rig.target.clone(), r: rig.r, az: rig.az, pol: rig.pol },
      to: { target: new THREE.Vector3(...p.target), r: p.r, az: p.az, pol: p.pol },
      start: performance.now(), ms,
    };
    user.az = 0; user.pol = 0; user.r = 1;
    orbitEnabled = !!opts.orbit;
    idleSway = opts.sway !== false;
  }

  host.addEventListener("pointerdown", e => {
    drag = { x: e.clientX, y: e.clientY, moved: 0 };
    host.setPointerCapture(e.pointerId);
  });
  let drag = null;
  host.addEventListener("pointermove", e => {
    pointer.x = (e.clientX / window.innerWidth) * 2 - 1;
    pointer.y = -(e.clientY / window.innerHeight) * 2 + 1;
    pointerDirty = true;
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    drag.moved += Math.abs(dx) + Math.abs(dy);
    if (orbitEnabled) {
      user.az -= dx * 0.005;
      user.pol = Math.max(-0.6, Math.min(0.35, user.pol - dy * 0.004));
      user.lastInput = performance.now();
    }
    drag.x = e.clientX; drag.y = e.clientY;
  });
  host.addEventListener("pointerup", () => {
    if (drag && drag.moved < 6 && hovered && hovered.userData.onPick) hovered.userData.onPick(hovered);
    drag = null;
  });
  host.addEventListener("wheel", e => {
    if (!orbitEnabled) return;
    e.preventDefault();
    user.r = Math.min(1.8, Math.max(0.45, user.r * (1 + e.deltaY * 0.001)));
    user.lastInput = performance.now();
  }, { passive: false });

  // ---------------------------------------------------------------- 點選：userData.onPick / onHover
  const pickables = new Set();
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2(-9, -9);
  let pointerDirty = false, hovered = null;
  function pickable(obj, onPick, onHover) {
    obj.userData.onPick = onPick;
    obj.userData.onHover = onHover;
    pickables.add(obj);
    return obj;
  }
  function unpickable(obj) { pickables.delete(obj); if (hovered === obj) setHover(null); }
  function setHover(obj) {
    if (hovered === obj) return;
    if (hovered && hovered.userData.onHover) hovered.userData.onHover(false, hovered);
    hovered = obj;
    if (hovered && hovered.userData.onHover) hovered.userData.onHover(true, hovered);
    host.style.cursor = hovered ? "pointer" : orbitEnabled ? "grab" : "default";
  }
  function updatePick() {
    if (!pointerDirty || !pickables.size) { if (!pickables.size && hovered) setHover(null); return; }
    pointerDirty = false;
    raycaster.setFromCamera(pointer, camera);
    const list = [...pickables].filter(o => o.parent && o.visible);
    const hits = raycaster.intersectObjects(list, true);
    let found = null;
    if (hits.length) {
      let o = hits[0].object;
      while (o && !pickables.has(o)) o = o.parent;
      found = o || null;
    }
    setHover(found);
  }

  // ---------------------------------------------------------------- 每幀
  const frameHooks = new Set();
  function onFrame(fn) { frameHooks.add(fn); return () => frameHooks.delete(fn); }

  let viewShift = 0, viewShiftNow = 0;   // 右側有面板時，把畫面中心往左移（像素）
  function applyView() {
    const w = window.innerWidth, h = window.innerHeight;
    camera.aspect = w / Math.max(h, 1);
    camera.fov = camera.aspect < 1.2 ? 52 : 42;
    if (Math.abs(viewShiftNow) > 0.5) camera.setViewOffset(w, h, viewShiftNow, 0, w, h);
    else camera.clearViewOffset();
    camera.updateProjectionMatrix();
  }
  function resize() {
    if (!renderer) return;
    renderer.setSize(window.innerWidth, window.innerHeight);
    if (APP.gfx) APP.gfx.setSize(window.innerWidth, window.innerHeight);
    applyView();
  }
  window.addEventListener("resize", resize);
  resize();

  const ease = k => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
  const t0 = performance.now();
  let firstFrame = true;
  function loop(now) {
    requestAnimationFrame(loop);
    const t = (now - t0) / 1000;
    const dt = Math.min(0.1, lastNow ? (now - lastNow) / 1000 : 0.016);
    lastNow = now;
    const followAt = follow ? follow() : null;          // 跟隨目標（大廳裡自己的船、探險島上的自己）
    if (sunAt && followAt) {                             // 陰影只算得到太陽附近一塊，讓太陽跟著玩家走
      env.sun.target.position.copy(followAt);
      env.sun.position.copy(followAt).add(env.sunOffset);
    }
    if (tween && followAt) tween.to.target.set(followAt.x, followAt.y, followAt.z);
    else if (followAt) rig.target.lerp(followAt, 1 - Math.exp(-dt * 4));
    if (tween) {
      const k = Math.min(1, (now - tween.start) / tween.ms), e = ease(k);
      rig.target.lerpVectors(tween.from.target, tween.to.target, e);
      rig.r = tween.from.r + (tween.to.r - tween.from.r) * e;
      rig.az = tween.from.az + (tween.to.az - tween.from.az) * e;
      rig.pol = tween.from.pol + (tween.to.pol - tween.from.pol) * e;
      if (k >= 1) tween = null;
    }
    let sway = 0;
    if (idleSway && now - user.lastInput > 4000) sway = Math.sin(t * 0.12) * 0.12;
    const az = rig.az + user.az + sway, pol = Math.min(1.75, rig.pol + user.pol), r = rig.r * user.r;
    const sp = Math.sin(pol);
    camera.position.set(rig.target.x + r * sp * Math.sin(az), rig.target.y + r * Math.cos(pol), rig.target.z + r * sp * Math.cos(az));
    camera.position.y = Math.max(camera.position.y, 0.8);
    camera.lookAt(rig.target);
    if (shakeLeft > 0) {                           // 畫面震動（受到攻擊）：位置與角度小幅抖動，越來越小
      shakeLeft = Math.max(0, shakeLeft - dt * 1000);
      const k = shakeAmp * (shakeLeft / shakeDur) ** 1.5, ph = now * 0.06;
      camera.position.x += (Math.sin(ph * 1.7) + (Math.random() - 0.5)) * k;
      camera.position.y += (Math.cos(ph * 2.3) + (Math.random() - 0.5)) * k * 0.7;
      camera.position.z += (Math.sin(ph * 1.3 + 1) + (Math.random() - 0.5)) * k;
      camera.rotateZ((Math.random() - 0.5) * k * 0.04);
    }

    if (Math.abs(viewShift - viewShiftNow) > 0.5) { viewShiftNow += (viewShift - viewShiftNow) * 0.08; applyView(); }
    mist.children.forEach(s => { s.material.opacity += (mistTarget - s.material.opacity) * 0.02; });
    frameHooks.forEach(fn => fn(t, now));
    F.animate(scene, t);
    updatePick();
    if (renderer) {
      if (APP.gfx) APP.gfx.render(scene, camera); else renderer.render(scene, camera);
      APP.ui.updateLabels(camera, window.innerWidth, window.innerHeight);
    }
    if (firstFrame) { firstFrame = false; hideLoading(); }
  }
  function hideLoading() {
    const l = document.getElementById("loading");
    if (!l || l.dataset.hiding) return;
    l.dataset.hiding = "1";
    l.style.opacity = "0";
    setTimeout(() => l.remove(), 900);
  }
  setTimeout(hideLoading, 400);   // 背景分頁不會跑 requestAnimationFrame，也要把載入畫面拿掉
  requestAnimationFrame(loop);

  APP.world = {
    renderer, scene, camera, env, ground, skies,
    islandL, islandR, lighthouse, library, dock, boat,
    flyTo, pickable, unpickable, onFrame,
    setMist(on) { mistTarget = on ? 0.55 : 0; },
    setViewShift(px) { viewShift = px; },
    /** 相機跟隨：fn() 回傳 THREE.Vector3（或 null 表示暫時不跟），傳 null 取消。 */
    follow(fn) { follow = fn || null; },
    /** 畫面震動：amp 是最大位移（世界單位），ms 是持續時間；震動中再震取較大者。 */
    shake(amp = 0.4, ms = 500) {
      if (shakeLeft > 0 && shakeAmp * (shakeLeft / shakeDur) > amp) return;
      shakeAmp = amp; shakeDur = ms; shakeLeft = ms;
    },
    /** 相機的水平方位角：相機在目標的 (sin az, cos az) 方向；畫面「往前」是 (−sin az, −cos az)。 */
    viewAzimuth() { return Math.atan2(camera.position.x - rig.target.x, camera.position.z - rig.target.z); },
    /** 探險島（specs/expedition.md §14）佔用整片海面：把群島的固定場景藏起來。 */
    setHomeVisible(v) {
      [islandL, islandR, boat, gulls, ...fogs].forEach(o => { o.visible = v; });
      if (skies) skies.use(v ? "sunset" : "day");
    },
    /** 進到室內（海盜酒館）：太陽與天光調暗，讓室內的燈火當主光；false 時恢復。 */
    setIndoor(on) {
      const lights = [[env.sun, 0.12], [env.hemi, 0.32], [env.rim, 0.2]].filter(([l]) => l);
      if (on && !indoorBase) {
        indoorBase = lights.map(([l]) => l.intensity);
        lights.forEach(([l, k]) => { l.intensity *= k; });
      } else if (!on && indoorBase) {
        lights.forEach(([l], i) => { l.intensity = indoorBase[i]; });
        indoorBase = null;
      }
    },
    /** 太陽（與陰影範圍）跟著相機的跟隨目標移動；false 時回到原位。 */
    sunFollow(on) {
      sunAt = !!on;
      if (!on) { env.sun.target.position.set(0, 0, 0); env.sun.position.copy(env.sunOffset); }
    },
    hasWebGL: !!renderer,
  };
})();
