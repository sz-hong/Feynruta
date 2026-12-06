/* 音效與環境音樂（client-ui §1.6 F3）。
 *
 *   APP.sound.play(name)      音效：click correct wrong lantern levelup door land badge（assets/audio/*.ogg，CC0）
 *   APP.sound.music(name)     環境音樂：harbor、explore（Web Audio 即時合成，不用檔案）；null 停止
 *   APP.sound.setMuted(b)     靜音（記住在 localStorage feyn.sound）
 *   APP.sound.button()        右上角的 🔊／🔇 按鈕
 *
 * 瀏覽器要求使用者互動後才能出聲：第一次按鍵或點擊時才建立 AudioContext。
 * 音檔讀不到或解不開時改用合成的短音，不會讓畫面出錯。
 */
(function () {
  "use strict";
  const APP = (window.APP = window.APP || {});

  // 音量（0–1）：總音量、音效、音樂
  const VOLUME = 0.6, SFX = 0.9, MUSIC = 0.22, FADE = 1.2;
  const NAMES = ["click", "correct", "wrong", "lantern", "levelup", "door", "land", "badge"];
  // 音檔讀不到時的替代合成音：[頻率…]、每個音的長度（秒）、波形
  const SYNTH = {
    click: [[880], 0.04, "square"], correct: [[660, 990], 0.12, "triangle"], wrong: [[220, 165], 0.18, "sawtooth"],
    lantern: [[1320, 1760], 0.08, "sine"], levelup: [[523, 659, 784, 1047], 0.12, "triangle"], door: [[196, 262], 0.2, "triangle"],
    land: [[110], 0.15, "sine"], badge: [[784, 988, 1175, 1568], 0.12, "sine"],
  };

  let ctx = null, master = null, sfxGain = null, musicGain = null, muted = false, current = null, wantMusic = null;
  const buffers = {}, log = [];
  try { muted = localStorage.getItem("feyn.sound") === "off"; } catch (e) { /* 無法使用 localStorage */ }

  function ensure() {
    if (ctx) { if (ctx.state === "suspended") ctx.resume(); return ctx; }
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    master = ctx.createGain(); master.gain.value = muted ? 0 : VOLUME; master.connect(ctx.destination);
    sfxGain = ctx.createGain(); sfxGain.gain.value = SFX; sfxGain.connect(master);
    musicGain = ctx.createGain(); musicGain.gain.value = MUSIC; musicGain.connect(master);
    NAMES.forEach(load);
    if (wantMusic) startMusic(wantMusic);
    return ctx;
  }
  // 本機音檔用和 3D 模型一樣的 THREE.FileLoader 讀（畫面本身不連網路，client-ui §1）
  function load(name) {
    const fail = () => { buffers[name] = null; };    // 改用合成音
    if (!window.THREE) return fail();
    new THREE.FileLoader().setResponseType("arraybuffer").load(`assets/audio/${name}.ogg`,
      b => ctx.decodeAudioData(b, buf => { buffers[name] = buf; }, fail), undefined, fail);
  }
  // 第一次互動才建立 AudioContext
  const unlock = () => { ensure(); window.removeEventListener("pointerdown", unlock, true); window.removeEventListener("keydown", unlock, true); };
  window.addEventListener("pointerdown", unlock, true);
  window.addEventListener("keydown", unlock, true);

  function synth(name, at) {
    const [freqs, len, type] = SYNTH[name] || SYNTH.click;
    freqs.forEach((f, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain(), t = at + i * len * 0.9;
      o.type = type; o.frequency.value = f;
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(0.25, t + 0.01); g.gain.exponentialRampToValueAtTime(0.001, t + len);
      o.connect(g); g.connect(sfxGain); o.start(t); o.stop(t + len + 0.02);
    });
  }
  function play(name) {
    log.push(name);
    if (log.length > 50) log.shift();
    if (!ensure() || muted) return;
    const buf = buffers[name];
    if (buf) {
      const s = ctx.createBufferSource(); s.buffer = buf; s.connect(sfxGain); s.start();
    } else synth(name, ctx.currentTime);
  }

  // ---------------------------------------------------------------- 環境音樂（合成）
  // 港口：慢慢起伏的和弦墊音＋浪聲；探險：同一組和弦，加上稀疏的五聲音階撥弦
  const CHORDS = [[220, 277.2, 329.6], [196, 246.9, 293.7], [174.6, 220, 261.6], [196, 246.9, 329.6]];   // A–G–F–G
  const PENTA = [440, 493.9, 587.3, 659.3, 784, 880];
  function startMusic(name) {
    stopMusic();
    const out = ctx.createGain(); out.gain.value = 0; out.connect(musicGain);
    out.gain.linearRampToValueAtTime(1, ctx.currentTime + FADE);
    const lp = ctx.createBiquadFilter(); lp.type = "lowpass"; lp.frequency.value = 900; lp.connect(out);
    const m = { name, out, nodes: [], timer: null, bar: 0, next: ctx.currentTime + 0.05 };
    if (name === "harbor") {                                   // 浪聲：濾過的白噪音，音量慢慢起伏
      const len = ctx.sampleRate * 2, nb = ctx.createBuffer(1, len, ctx.sampleRate), d = nb.getChannelData(0);
      for (let i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
      const src = ctx.createBufferSource(); src.buffer = nb; src.loop = true;
      const bp = ctx.createBiquadFilter(); bp.type = "lowpass"; bp.frequency.value = 500;
      const wg = ctx.createGain(); wg.gain.value = 0.12;
      const lfo = ctx.createOscillator(), lg = ctx.createGain(); lfo.frequency.value = 0.12; lg.gain.value = 0.1;
      lfo.connect(lg); lg.connect(wg.gain);
      src.connect(bp); bp.connect(wg); wg.connect(out); src.start(); lfo.start();
      m.nodes.push(src, lfo);
    }
    const BAR = name === "harbor" ? 4.8 : 3.2;
    const schedule = () => {
      if (muted) { m.next = Math.max(m.next, ctx.currentTime + 0.05); return; }      // 靜音時不排程新的音（uxredesign R13）
      while (m.next < ctx.currentTime + 1.5) {
        const t = m.next, chord = CHORDS[m.bar % CHORDS.length];
        chord.forEach(f => {                                    // 和弦墊音
          const o = ctx.createOscillator(), g = ctx.createGain();
          o.type = "triangle"; o.frequency.value = f / 2;
          g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(0.09, t + BAR * 0.3); g.gain.linearRampToValueAtTime(0, t + BAR * 1.05);
          o.connect(g); g.connect(lp); o.start(t); o.stop(t + BAR * 1.1);
        });
        if (name === "explore") {                               // 撥弦：每小節 3–4 個音
          for (let i = 0; i < 4; i++) {
            if (Math.random() < 0.25) continue;
            const tt = t + i * BAR / 4 + Math.random() * 0.05, o = ctx.createOscillator(), g = ctx.createGain();
            o.type = "sine"; o.frequency.value = PENTA[Math.floor(Math.random() * PENTA.length)];
            g.gain.setValueAtTime(0, tt); g.gain.linearRampToValueAtTime(0.07, tt + 0.01); g.gain.exponentialRampToValueAtTime(0.001, tt + 0.9);
            o.connect(g); g.connect(out); o.start(tt); o.stop(tt + 1);
          }
        }
        m.bar++; m.next += BAR;
      }
    };
    schedule();
    m.timer = setInterval(schedule, 400);
    current = m;
  }
  function stopMusic() {
    if (!current) return;
    const m = current; current = null;
    clearInterval(m.timer);
    const now = ctx.currentTime;
    m.out.gain.cancelScheduledValues(now); m.out.gain.setValueAtTime(m.out.gain.value, now); m.out.gain.linearRampToValueAtTime(0, now + FADE);
    setTimeout(() => { m.nodes.forEach(n => { try { n.stop(); } catch (e) { /* 已停止 */ } }); m.out.disconnect(); }, FADE * 1000 + 100);
  }
  function music(name) {
    if (name === wantMusic) return;
    wantMusic = name || null;
    log.push(`music:${wantMusic}`);
    if (!ctx) return;                       // 還沒互動：等 ensure() 再開始
    if (wantMusic) startMusic(wantMusic); else stopMusic();
  }

  function setMuted(b) {
    muted = !!b;
    try { localStorage.setItem("feyn.sound", muted ? "off" : "on"); } catch (e) { /* 忽略 */ }
    if (master) master.gain.setTargetAtTime(muted ? 0 : VOLUME, ctx.currentTime, 0.05);
    document.querySelectorAll("[data-sound-btn]").forEach(paint);
  }
  function paint(b) { b.textContent = muted ? "🔇" : "🔊"; b.title = muted ? "開啟聲音" : "關閉聲音"; }
  function button() {
    const b = APP.ui.button("", () => setMuted(!muted), "small ghost soundbtn");
    b.setAttribute("data-sound-btn", "1");
    paint(b);
    return b;
  }

  // 所有按鈕的點擊聲（捕捉階段，不影響原本的處理）
  document.addEventListener("click", e => {
    const b = e.target.closest && e.target.closest("button, .btn");
    if (b && !b.disabled && !b.hasAttribute("data-sound-btn")) play("click");
  }, true);

  APP.sound = { play, music, setMuted, button, get muted() { return muted; }, debug: () => ({ log: log.slice(), ctx: ctx && ctx.state, loaded: Object.keys(buffers).filter(k => buffers[k]), music: wantMusic }) };
})();
