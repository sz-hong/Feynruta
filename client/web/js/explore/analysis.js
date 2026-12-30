/* 個人學習分析（SPEC-UI §7「回港與圖書塔」、SPEC-EXP-LEARN §3.2、§3.5、§6）。
 *
 * 用在探險日誌（EXP_LOG）、通關畫面（EXP_CLEAR）、圖書塔的重播（visits[].expedition.analysis）與歷程
 * （GET /me/profile → learner_model.expedition_analysis）。資料形狀見 backend/learning/analysis.py build_analysis：
 *   {version, overall: metrics, concepts: [{concept_id, metrics, next, points?}], truncated}
 *   metrics = {first, supported, repair, transfer, sure_wrong}，每項 {num, den, rate}（分母 0 時 rate = null）
 *
 * 首屏：一項具體成功、一次修正、一個下一步（三行，各自沒有資料時寫「尚無資料」）。
 * 展開（<details>，鍵盤可開）：分母、提示來源、無提示遷移、D1／D7、個人參與；全島成果另列，不放進首屏。
 * 空值一律「尚無資料」，不畫成 0。舊報告沒有 analysis（或形狀不對）時不渲染、不報錯。文字一律走 textContent。
 *
 * APP.expAnalysis.render(analysis, {conceptName(id) → 名稱, island?: {total, goals, reached} | null}) → Element | null
 *   island 鍵存在才列「全島成果」（null → 尚無資料）；圖書塔跨趟沒有島，不傳此鍵。
 */
(function () {
  "use strict";
  const APP = window.APP = window.APP || {};

  const NO_DATA = "尚無資料";
  // §3.5 範本（與 backend/learning/metrics.py NEXT_TEMPLATES 同文字；未知範本不自行編句）
  const NEXT_TEXT = {
    "next.lesson_due": "錯題本有一題到了再挑戰的時間，去試試看能不能自己答出來。",
    "next.sure_wrong": "上次你很有把握的那一題，結果和預想不同。換個情境再驗證一次吧。",
    "next.supported": "上次用了提示才完成。這次試著不看提示，自己做一次。",
    "next.try_yourself": "你看過大家怎麼做了，下次輪到你自己放旗預測看看。",
    "next.transfer": "你已經能在原本的情境答對，換一個新情境試試同一個道理。",
  };
  // learning-events ASSISTANCE：answer、hint、peer、reveal
  const SOURCE = { hint: "提示卷", answer: "看過答案卡", peer: "隊友的結果", reveal: "看過揭曉" };

  const isObj = v => !!v && typeof v === "object" && !Array.isArray(v);
  const isCount = v => typeof v === "number" && Number.isFinite(v) && v >= 0;
  /** {num, den, rate} → 「3/5（60%）」；分母 0、缺欄位或 rate = null → 「尚無資料」。 */
  function ratio(r) {
    if (!isObj(r) || !isCount(r.num) || !isCount(r.den) || r.den === 0) return NO_DATA;
    const rate = typeof r.rate === "number" ? r.rate : r.num / r.den;
    return `${r.num}/${r.den}（${Math.round(rate * 100)}%）`;
  }
  const has = r => isObj(r) && isCount(r.num) && isCount(r.den) && r.den > 0;

  function valid(a) {
    return isObj(a) && isObj(a.overall) && (a.concepts === undefined || Array.isArray(a.concepts));
  }

  /** 首屏三行：成功、修正、下一步（§1）。 */
  function firstScreen(a, name) {
    const cs = (a.concepts || []).filter(c => isObj(c) && isObj(c.metrics));
    const success = cs.find(c => has(c.metrics.first) && c.metrics.first.num > 0);
    let s;
    if (success) s = `〈${name(success.concept_id)}〉自己第一次就答對 ${success.metrics.first.num}/${success.metrics.first.den}`;
    else if (has(a.overall.transfer) && a.overall.transfer.num > 0) s = `換了情境、沒看提示也答對 ${a.overall.transfer.num}/${a.overall.transfer.den}`;
    const fixed = cs.find(c => has(c.metrics.repair) && c.metrics.repair.num > 0);
    const open = cs.find(c => has(c.metrics.repair) && c.metrics.repair.num === 0);
    let f;
    if (fixed) f = `〈${name(fixed.concept_id)}〉答錯後修正了 ${fixed.metrics.repair.num}/${fixed.metrics.repair.den} 題`;
    else if (open) f = `〈${name(open.concept_id)}〉有 ${open.metrics.repair.den} 題可以再修正`;
    const nx = cs.find(c => isObj(c.next) && NEXT_TEXT[c.next.template_id]);
    const n = nx ? `〈${name(nx.concept_id)}〉${NEXT_TEXT[nx.next.template_id]}` : null;
    return { success: s || null, correction: f || null, next: n };
  }

  function render(a, opts = {}) {
    if (!valid(a)) return null;
    const el = APP.ui.el;
    const name = id => {
      const n = typeof opts.conceptName === "function" ? opts.conceptName(id) : null;
      return typeof n === "string" && n ? n : String(id == null ? "" : id);
    };
    const fs = firstScreen(a, name);
    const line = (k, icon, label, text) => el("div.an-line", { "data-k": k }, [
      el("span.an-icon", { "aria-hidden": "true" }, icon), el("b", label + "："), text ? el("span", text) : el("span.an-val", NO_DATA)]);
    const head = el("div.an-first", [
      line("success", "✅", "做到了", fs.success),
      line("correction", "✏️", "修正", fs.correction),
      line("next", "🧭", "下一步", fs.next),
    ]);

    const row = (label, value, extra) => el("div.an-row", [el("span.an-label", label), el("span.an-val", value), extra ? el("small.an-extra", extra) : null]);
    function block(title, m) {
      m = isObj(m) ? m : {};
      const sup = m.supported, src = isObj(sup) && isObj(sup.sources) ? Object.entries(sup.sources).filter(([, n]) => isCount(n) && n > 0) : [];
      const coop = m.cooperation;
      return el("div.an-block", [
        el("div.an-title", title),
        row("獨立首答", ratio(m.first), has(m.first) && m.first.partial ? `另有部分答對 ${m.first.partial} 題` : null),
        row("用了協助", ratio(sup)),
        row("提示來源", src.length ? src.map(([k, n]) => `${SOURCE[k] || k} ${n} 次`).join("、") : NO_DATA),
        row("無提示遷移", ratio(m.transfer), has(m.transfer) || (isObj(m.transfer) && m.transfer.assisted) ? (m.transfer.assisted ? `換情境但受助 ${m.transfer.assisted} 題（不算）` : null) : null),
        row("答錯後修正", ratio(m.repair), isObj(m.repair) && m.repair.unattempted ? `還沒嘗試 ${m.repair.unattempted} 題` : null),
        row("很有把握卻答錯", ratio(m.sure_wrong)),
        row("D1／D7 再挑戰", has(m.d1) || has(m.d7) ? `D1 ${ratio(m.d1)}　D7 ${ratio(m.d7)}` : NO_DATA),
        row("個人參與", isObj(coop) && Object.values(coop).some(v => isCount(v) && v > 0)
          ? Object.entries(coop).filter(([, v]) => isCount(v)).map(([k, v]) => `${k} ${v}`).join("、") : NO_DATA),
      ]);
    }
    const blocks = [block("這一趟（全部概念）", a.overall)];
    (a.concepts || []).filter(isObj).forEach(c => blocks.push(block(`〈${name(c.concept_id)}〉`, c.metrics)));
    const isl = opts.island;
    const island = !("island" in opts) ? null : el("div.an-island", [el("div.an-title", "🔥 全島成果（大家一起，不算個人掌握）"),
      isObj(isl) && isCount(isl.total)
        ? el("div", `全島燈火 ${isl.total}${Array.isArray(isl.goals) && isCount(isl.reached) ? `，火盆 ${isl.reached}/${isl.goals.length}` : ""}`)
        : el("span.an-val", NO_DATA)]);
    const more = el("details.an-more", [el("summary", "展開：分母、提示來源與遷移"),
      a.truncated === true ? el("div.an-note", "明細太多，這裡只列重點數字；完整內容請到圖書塔的「歷程」查看。") : null,
      ...blocks]);
    return el("div.an-panel", [el("div.an-heading", "📈 你的學習分析（只有你看得到）"), head, more, island]);
  }

  APP.expAnalysis = { render, logic: { ratio, firstScreen, valid, NEXT_TEXT, NO_DATA } };
})();
