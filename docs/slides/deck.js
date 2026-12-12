(function () {
  "use strict";
  const stage = document.getElementById("stage");
  const slides = [...document.querySelectorAll(".slide")];
  const bar = document.querySelector("#progress div");
  const counter = document.getElementById("counter");
  let cur = -1;

  slides.forEach(s => { if (s.dataset.bg) s.style.backgroundImage = `url(${s.dataset.bg})`; });

  /* 循序圖：[from, to, 文字, 種類]；種類 req＝請求、res＝回覆或推送、x＝中斷／錯誤；
     ["note", a, b, 文字] 是橫跨 a..b 的註記；第 5 欄為 true 時與上一則同一列。 */
  const SEQ = {
    login: { actors: ["💻 Client", "🖥️ Server", "🗄️ SQLite"], rows: [
      [0, 1, "POST /auth/register", "req"], [1, 2, "PBKDF2 雜湊後寫入", "req"], [1, 0, "201 <em>（帳號重複 409）</em>", "res"],
      [0, 1, "POST /auth/login", "req"], [1, 2, "取出雜湊並比對", "req"], [1, 0, "200 {token} <em>（錯誤 401）</em>", "res"],
      [0, 1, "建立 WebSocket /ws", "req"], [0, 1, "AUTH {token} <em>5 秒內</em>", "req"], [1, 0, "RESULT {user}", "res"],
      [0, 1, "HARBOR_ENTER", "req"], [1, 0, "RESULT {me, boats}", "res"]] },
    lobby: { actors: ["🧑 Client A（建立者）", "🖥️ Server", "🧑 Client B"], rows: [
      [0, 1, "CREATE_ROOM {mode: naval}", "req"], [1, 0, "RESULT {code}", "res"], [1, 0, "LOBBY_STATUS {missing: 1}", "res"],
      [2, 1, "JOIN_ROOM {code, team: B}", "req"], [1, 2, "RESULT {room}", "res"],
      [1, 0, "LOBBY_STATUS {missing: 0, can_start}", "res"], [1, 2, "LOBBY_STATUS", "res", true],
      [2, 1, "START_GAME", "req"], [1, 2, "ERROR NOT_CREATOR", "x"],
      [0, 1, "START_GAME", "req"], [1, 0, "RESULT", "res"], [1, 0, "SEA_START", "res"], [1, 2, "SEA_START", "res", true]] },
    naval: { actors: ["🟥 Client A（紅帆號）", "🖥️ Server", "🟦 Client B（藍鯨號）"], rows: [
      ["note", 0, 2, "船長操舵時重複以下兩則"], [0, 1, "SEA_STEER {x, z, heading}", "req"], [1, 2, "SEA_SHIP {A, x, z, heading}", "res"],
      [0, 1, "SEA_DRAW {fire}", "req"], [1, 0, "RESULT {question, 30 秒}", "res"], [1, 2, "SEA_CREW {A 作答中}", "res"],
      [0, 1, "SEA_ANSWER {level: 3, answer}", "req"], [1, 0, "RESULT + SEA_RESULT {loaded: 3}", "res"],
      ["note", 1, 1, "每秒 tick()：射程 30・側舷射界 → 自動開火"],
      [1, 0, "SEA_EVENT {shot, hp}", "res"], [1, 2, "SEA_EVENT {shot, hp}", "res", true]] },
    recon: { actors: ["🧑 Client A", "🖥️ Server", "🧑 Client B"], rows: [
      [0, 1, "連線中斷", "x"], ["note", 1, 1, "暫停場次，開始 60 秒寬限"], [1, 2, "PEER_DISCONNECTED + SESSION_PAUSED", "res"],
      ["note", 0, 0, "重新連線中・退避重試"], [0, 1, "建立 /ws + AUTH {token}", "req"], [1, 0, "RESULT {user}", "res"],
      ["note", 1, 1, "取消寬限計時"], [1, 0, "SESSION_SYNC {步驟、私有資訊}", "res"], [1, 2, "PEER_RECONNECTED + SESSION_RESUMED", "res"]] },
    kick: { actors: ["💻 舊 Client", "🖥️ Server", "💻 新 Client"], rows: [
      [2, 1, "POST /auth/login", "req"], [1, 0, "KICKED", "res"], [1, 0, "關閉舊連線", "x"],
      [1, 2, "200 {token}", "res"], [2, 1, "AUTH {token}", "req"], [1, 2, "RESULT + SESSION_SYNC", "res"],
      ["note", 0, 2, "不算斷線，不暫停場次"]] },
  };
  const X = [12, 50, 88];
  document.querySelectorAll(".seqd").forEach(box => {
    const def = SEQ[box.dataset.seq];
    if (!def) return;
    let html = def.actors.map((a, i) => `<div class="sq-actor${i === 1 ? " srv" : ""}" style="left:${X[i]}%">${a}</div><div class="sq-life" style="left:${X[i]}%"></div>`).join("");
    const nRows = def.rows.filter(r => r[4] !== true).length;
    const top = 100, h = Math.min(68, (680 - top) / nRows);
    let row = -1, k = 0;
    def.rows.forEach(r => {
      if (r[4] !== true) row++;
      const y = top + row * h + 20, d = (0.4 + k++ * 0.42).toFixed(2) + "s";
      if (r[0] === "note") {
        html += `<div class="sq-note" style="left:${(X[r[1]] + X[r[2]]) / 2}%;top:${y}px;--d:${d}">${r[3]}</div>`;
        return;
      }
      const [a, b, text, kind] = r, l = Math.min(X[a], X[b]), w = Math.abs(X[a] - X[b]);
      html += `<div class="sq-msg ${kind} ${b > a ? "rt" : "lt"}" style="left:${l}%;width:${w}%;top:${y}px;--d:${d}"><span>${text}</span></div>`;
    });
    box.innerHTML = html;
  });

  function fit() {
    const k = Math.min(innerWidth / 1600, innerHeight / 900);
    stage.style.transform = `scale(${k})`;
  }
  addEventListener("resize", fit);
  fit();

  function countUp(el) {
    const to = +el.dataset.count, pre = el.dataset.prefix || "", t0 = performance.now(), dur = 1400;
    (function step(t) {
      const p = Math.min(1, (t - t0) / dur), v = Math.round(to * (1 - Math.pow(1 - p, 3)));
      el.textContent = pre + v.toLocaleString("en-US");
      if (p < 1 && el.closest(".slide").classList.contains("active")) requestAnimationFrame(step);
      else if (p >= 1) el.textContent = pre + to.toLocaleString("en-US");
    })(t0);
  }

  function go(i) {
    i = Math.max(0, Math.min(slides.length - 1, i));
    if (i === cur) return;
    if (cur >= 0) slides[cur].classList.remove("active");
    cur = i;
    const s = slides[cur];
    void s.offsetWidth;                       // 重設 CSS 動畫，回到這頁時重播
    s.classList.add("active");
    s.querySelectorAll("svg").forEach(svg => { if (svg.setCurrentTime) svg.setCurrentTime(0); });
    s.querySelectorAll("[data-count]").forEach(countUp);
    bar.style.width = ((cur + 1) / slides.length * 100) + "%";
    counter.textContent = `${cur + 1} / ${slides.length}`;
    if (location.hash !== "#" + (cur + 1)) history.replaceState(null, "", "#" + (cur + 1));
  }

  addEventListener("keydown", e => {
    const k = e.key;
    if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(k)) { e.preventDefault(); go(cur + 1); }
    else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(k)) { e.preventDefault(); go(cur - 1); }
    else if (k === "Home") go(0);
    else if (k === "End") go(slides.length - 1);
    else if (k === "f" || k === "F") {
      if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(() => {});
    }
  });
  addEventListener("click", e => {
    if (e.target.closest("a")) return;
    go(e.clientX < innerWidth / 3 ? cur - 1 : cur + 1);
  });
  let tx = null;
  addEventListener("touchstart", e => { tx = e.touches[0].clientX; }, { passive: true });
  addEventListener("touchend", e => {
    if (tx === null) return;
    const dx = e.changedTouches[0].clientX - tx; tx = null;
    if (Math.abs(dx) > 50) go(dx < 0 ? cur + 1 : cur - 1);
  });
  addEventListener("hashchange", () => go((parseInt(location.hash.slice(1), 10) || 1) - 1));

  go((parseInt(location.hash.slice(1), 10) || 1) - 1);
})();
