/* 迷霧怪的「拆」：用燈籠照出錯的那一句（specs/expedition.md §4、§14）。
 *
 * 內在整合（Habgood & Ainsworth, 2011）：找錯句這個學習動作，就是遊戲裡「舉起燈籠照向霧中的話」這個動作，
 * 而不是在兩段遊戲之間插一張題目卡。怪物說的每一句話變成飄在牠身邊的霧團文字；點一下就把燈籠的光照過去
 * （等於選了那一句），題目卡上也同步選好，再在卡上選它錯在哪裡、選信心、送出。答對時那團霧被光燒散。
 *
 *   APP.expLantern.show({ anchor, from, sentences, selected, onPick })   anchor／from：() => THREE.Vector3
 *   APP.expLantern.select(sentenceId)
 *   APP.expLantern.resolve(verdict, errorId)                             結果動畫
 *   APP.expLantern.hide()
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});
  const T = window.THREE;

  const W = 512, LINE = 34, PAD = 22, MAXW = W - PAD * 2;
  let state = null;

  function wrap(ctx, text) {
    const lines = [];
    let cur = "";
    for (const ch of String(text)) {
      if (ctx.measureText(cur + ch).width > MAXW && cur) { lines.push(cur); cur = ch; } else cur += ch;
    }
    if (cur) lines.push(cur);
    return lines.slice(0, 4);
  }

  /** 一團霧裡的文字（canvas 貼圖）。look：normal／lit（被燈籠照到）／wrong（答錯時標出真正的錯句）。 */
  function paint(sp, look) {
    const c = sp.userData.canvas, ctx = c.getContext("2d");
    ctx.font = "600 26px 'Noto Sans TC', 'Microsoft JhengHei', sans-serif";
    const lines = wrap(ctx, sp.userData.text);
    const h = PAD * 2 + lines.length * LINE;
    c.height = h;
    ctx.clearRect(0, 0, W, h);
    const fill = look === "lit" ? "rgba(255,226,140,0.95)" : look === "wrong" ? "rgba(255,170,160,0.95)" : "rgba(214,206,236,0.86)";
    const edge = look === "lit" ? "#ffb52e" : look === "wrong" ? "#d84a3a" : "rgba(120,100,170,0.9)";
    ctx.fillStyle = fill;
    ctx.strokeStyle = edge;
    ctx.lineWidth = 5;
    const r = 26;
    ctx.beginPath();
    ctx.moveTo(r, 3); ctx.lineTo(W - r, 3); ctx.quadraticCurveTo(W - 3, 3, W - 3, r);
    ctx.lineTo(W - 3, h - r); ctx.quadraticCurveTo(W - 3, h - 3, W - r, h - 3);
    ctx.lineTo(r, h - 3); ctx.quadraticCurveTo(3, h - 3, 3, h - r);
    ctx.lineTo(3, r); ctx.quadraticCurveTo(3, 3, r, 3);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.font = "600 26px 'Noto Sans TC', 'Microsoft JhengHei', sans-serif";
    ctx.fillStyle = look === "lit" ? "#5a3410" : "#2e2445";
    ctx.textBaseline = "top";
    lines.forEach((ln, i) => ctx.fillText(ln, PAD, PAD + i * LINE));
    sp.userData.tex.needsUpdate = true;
    const k = 4.2 / W;
    sp.scale.set(W * k, h * k, 1);
    sp.userData.h = h * k;
  }

  function makeSprite(s) {
    const canvas = document.createElement("canvas");
    canvas.width = W; canvas.height = 128;
    const tex = new T.CanvasTexture(canvas);
    tex.minFilter = T.LinearFilter;
    const sp = new T.Sprite(new T.SpriteMaterial({ map: tex, transparent: true, depthTest: false, opacity: 0 }));
    sp.renderOrder = 50;
    sp.userData = { canvas, tex, text: s.text, id: s.sentence_id, look: "normal", h: 1 };
    paint(sp, "normal");
    return sp;
  }

  function makeBeam() {
    const geo = new T.CylinderGeometry(0.55, 0.06, 1, 14, 1, true);
    geo.translate(0, 0.5, 0);
    geo.rotateX(Math.PI / 2);                 // 沿 +z 長出去，用 lookAt 對準目標
    const m = new T.MeshBasicMaterial({ color: 0xffd77a, transparent: true, opacity: 0, depthWrite: false, side: T.DoubleSide,
                                        blending: T.AdditiveBlending });
    const beam = new T.Mesh(geo, m);
    beam.renderOrder = 49;
    return beam;
  }

  function layout(dt) {
    const s = state, cam = APP.world.camera;
    const right = new T.Vector3().setFromMatrixColumn(cam.matrixWorld, 0).setY(0).normalize();
    const base = s.anchor();
    const n = s.sprites.length, gap = 0.35;
    const total = s.sprites.reduce((a, sp) => a + sp.userData.h, 0) + gap * (n - 1);
    let y = base.y + 1.2 + total;
    s.t += dt;
    s.sprites.forEach((sp, i) => {
      y -= sp.userData.h / 2;
      const side = (i % 2 ? 1 : -1) * 0.9, bob = Math.sin(s.t * 1.3 + i * 1.7) * 0.08;
      const target = base.clone().addScaledVector(right, side).setY(y + bob);
      sp.position.lerp(target, sp.userData.placed ? Math.min(1, dt * 6) : 1);
      sp.userData.placed = true;
      y -= sp.userData.h / 2 + gap;
      // 淡入／淡出
      const want = sp.userData.gone ? 0 : 1;
      const mat = sp.material;
      mat.opacity += (want - mat.opacity) * Math.min(1, dt * (sp.userData.gone ? 3 : 4));
      if (sp.userData.gone) sp.scale.multiplyScalar(1 + dt * 0.6);
    });
    // 燈籠的光：從自己手上照到選中的那一句
    const lit = s.sprites.find(sp => sp.userData.id === s.selected && !sp.userData.gone);
    const want = lit && !s.beamOff ? 0.42 + Math.sin(s.t * 9) * 0.05 : 0;
    s.beam.material.opacity += (want - s.beam.material.opacity) * Math.min(1, dt * 8);
    if (lit) {
      const from = s.from();
      const to = lit.position;
      s.beam.position.copy(from);
      s.beam.lookAt(to);
      s.beam.scale.set(1, 1, Math.max(0.1, from.distanceTo(to)));
    }
  }

  const api = {
    active: () => !!state,
    show(opts) {
      const key = opts.sentences.map(s => s.sentence_id + s.text).join("|");
      if (state && state.key === key) { api.select(opts.selected); state.onPick = opts.onPick; return; }
      api.hide();
      const sprites = opts.sentences.map(makeSprite);
      const beam = makeBeam();
      const group = new T.Group();
      sprites.forEach(sp => group.add(sp));
      group.add(beam);
      APP.world.scene.add(group);
      state = { key, group, sprites, beam, anchor: opts.anchor, from: opts.from, onPick: opts.onPick, selected: null, t: 0, beamOff: false };
      sprites.forEach(sp => APP.world.pickable(sp, () => { if (state && !state.done && state.onPick) state.onPick(sp.userData.id); },
        on => { if (state && !state.done && sp.userData.look === "normal") sp.material.color.setScalar(on ? 1.12 : 1); }));
      let last = performance.now();
      state.unframe = APP.world.onFrame(() => {
        const now = performance.now();
        if (state) layout(Math.min(0.1, (now - last) / 1000));
        last = now;
      });
      api.select(opts.selected);
    },
    select(id) {
      if (!state) return;
      state.selected = id || null;
      state.sprites.forEach(sp => {
        const look = sp.userData.id === state.selected ? "lit" : "normal";
        if (sp.userData.look !== look) { sp.userData.look = look; paint(sp, look); }
      });
    },
    /** 答對：被照到的霧團燒散；答錯：光熄掉，真正的錯句變紅。 */
    resolve(verdict, errorId) {
      if (!state) return;
      state.done = true;
      state.sprites.forEach(sp => APP.world.unpickable(sp));
      if (verdict === "ok") {
        const hit = state.sprites.find(sp => sp.userData.id === errorId);
        if (hit) hit.userData.gone = true;
        setTimeout(() => { if (state) state.beamOff = true; }, 700);
      } else {
        state.beamOff = true;
        const err = state.sprites.find(sp => sp.userData.id === errorId);
        if (err) { err.userData.look = "wrong"; paint(err, "wrong"); }
      }
    },
    hide() {
      if (!state) return;
      state.sprites.forEach(sp => { APP.world.unpickable(sp); sp.material.map.dispose(); sp.material.dispose(); });
      state.beam.geometry.dispose();
      state.beam.material.dispose();
      APP.world.scene.remove(state.group);
      if (state.unframe) state.unframe();
      state = null;
    },
  };
  APP.expLantern = api;
})();
