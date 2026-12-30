"""教學策略登錄（specs/teaching-strategies.md §2、§3、AC-EXT-03a、03b、03p；docs/plans/w4-content.md §3；
w4-rulings §1.3「策略登錄標記涵蓋的意圖與是否需打字」、PM-2 旗標 `strategy_registry_enabled` 預設關）。"""
from __future__ import annotations

import hashlib
import json
import random
from types import SimpleNamespace

import pytest

from backend.packs import strategies as st
from backend.packs.loader import load_packs
from backend.packs.registry import default_registry
from backend.packs.schema import STRATEGIES
from backend.packs.strategies import (INTENTS, Candidate, SelectCtx, Selection, StrategyRegistry, StrategySpec,
                                      default_strategies, option_profile, registry_if_enabled, select)


def _cand(item_id, interactions, strategy_ids=("inquiry",), typing=False, renderer="solar_shadow", concept="c1"):
    return Candidate(item_id=item_id, concept_id=concept, strategy_ids=tuple(strategy_ids),
                     interactions=frozenset(interactions), renderer_id=renderer, typing=typing)


CTX = SelectCtx(ai_on=False, renderers=frozenset({"solar_shadow", "evidence_cards"}), last_item_id=None, seed="7:s1:jia")


# ---------------------------------------------------------------------- 登錄內容（learning 8）

def test_default_registry_declares_every_strategy():
    """SPEC-STRAT §2、§3 第 4 點：六個策略都登錄意圖、所需互動、離線、是否打字與追問上限。"""
    reg = default_strategies()
    assert sorted(reg.ids()) == sorted(STRATEGIES)
    for sid in STRATEGIES:
        s = reg.get(sid)
        assert s.intents <= set(INTENTS)
        assert isinstance(s.typing, bool) and isinstance(s.offline, bool)
        assert 0 <= s.followup_cap <= 1             # 不得超過 SPEC-EXP-AI §3.1 每事件一次
    # learning §1.3 表：意圖 → 建議的策略標籤
    assert reg.get("probe").intents == {"counterexample"}
    assert reg.get("inquiry").intents == {"scaffold", "no_typing"}
    assert reg.get("retrieval").intents == {"vary_context"}
    assert reg.get("inquiry").typing is False and reg.get("teach_back").typing is True
    assert reg.frozen


def test_option_profile_for_learning():
    """learning 的 Option.intents／typing：由教材 strategy_ids 依登錄算出。"""
    reg = default_strategies()
    assert option_profile(("inquiry",), reg) == (frozenset({"scaffold", "no_typing"}), False)
    assert option_profile(("teach_back", "inquiry"), reg) == (frozenset({"scaffold", "no_typing"}), True)
    assert option_profile((), reg) == (frozenset(), False)
    with pytest.raises(KeyError):
        option_profile(("nope",), reg)


def test_registry_duplicate_and_freeze():
    reg = StrategyRegistry()
    spec = StrategySpec("order_only", frozenset({"scaffold"}), frozenset({"sequence"}), offline=True, typing=False,
                        followup_cap=1)
    reg.register(spec)
    with pytest.raises(st.StrategyError):
        reg.register(spec)
    reg.freeze()
    with pytest.raises(st.StrategyError):
        reg.register(StrategySpec("other", frozenset(), frozenset(), True, False, 1))
    with pytest.raises(st.StrategyError):
        StrategySpec("bad", frozenset({"not_an_intent"}), frozenset(), True, False, 1)
    with pytest.raises(st.StrategyError):
        StrategySpec("bad", frozenset(), frozenset(), True, False, 2)


# ---------------------------------------------------------------------- PM-2 旗標與 AC-EXT-03p

def test_ext_03p_flag_off_reads_nothing():
    """PM-2：`strategy_registry_enabled` 預設關；關閉時不建也不讀策略登錄（AC-EXT-03p 不退化）。"""
    from backend.config import Settings
    before = st.READS
    assert registry_if_enabled(Settings()) is None
    assert registry_if_enabled(SimpleNamespace()) is None
    assert registry_if_enabled(SimpleNamespace(strategy_registry_enabled=False)) is None
    assert st.READS == before
    on = registry_if_enabled(SimpleNamespace(strategy_registry_enabled=True))
    assert st.READS == before + 1
    assert on is default_strategies()


# ---------------------------------------------------------------------- AC-EXT-03a：只支援排序的新策略

@pytest.fixture()
def order_only():
    reg = StrategyRegistry()
    reg.register(StrategySpec("order_only", frozenset({"scaffold"}), frozenset({"sequence"}), offline=True,
                              typing=False, followup_cap=1))
    reg.register(StrategySpec("probe", frozenset({"counterexample"}), frozenset(), offline=True, typing=False,
                              followup_cap=1))
    reg.freeze()
    return reg


def test_ext_03a_compatible_item_selected(order_only):
    """AC-EXT-03a：有含 sequence 互動的題才選中 order_only。"""
    cands = [_cand("b-cards", {"compare", "sequence"}, ("order_only",)),
             _cand("a-dial", {"manipulate"}, ("order_only",))]
    got = select(["scaffold"], cands, order_only, CTX)
    assert got == Selection(intent="scaffold", strategy_id="order_only", item_id="b-cards")


def test_ext_03a_fallback_to_next_intent_then_none(order_only):
    """AC-EXT-03a：沒有相容題時試下一個意圖；都沒有回 None（保留原遭遇）。"""
    cands = [_cand("a-dial", {"manipulate"}, ("order_only", "probe"))]
    assert select(["scaffold", "counterexample"], cands, order_only, CTX) == \
           Selection(intent="counterexample", strategy_id="probe", item_id="a-dial")
    assert select(["scaffold"], cands, order_only, CTX) is None
    assert select([], cands, order_only, CTX) is None


def test_ext_03a_rerun_identical_and_world_rng_untouched(order_only):
    """AC-EXT-03a：同輸入重跑輸出相同；不碰全域與建島亂數（world 指紋不變）。"""
    from backend.game.expedition.world import build_world
    pack = load_packs("content/packs")["jh-science-seasons"]
    before = hashlib.sha256(json.dumps(build_world(pack, 5).public(), sort_keys=True).encode()).hexdigest()
    cands = [_cand(f"x{i}", {"sequence"}, ("order_only",)) for i in range(6)]
    state = random.getstate()
    runs = {select(["scaffold"], cands, order_only, CTX) for _ in range(5)}
    assert len(runs) == 1
    assert random.getstate() == state
    after = hashlib.sha256(json.dumps(build_world(pack, 5).public(), sort_keys=True).encode()).hexdigest()
    assert before == after
    # 不同玩家（種子）可選到不同的等價題，但各自穩定
    picks = {select(["scaffold"], cands, order_only, SelectCtx(False, CTX.renderers, None, f"7:s1:u{i}")).item_id
             for i in range(20)}
    assert len(picks) > 1


def test_select_respects_material_order_typing_ai_renderer_and_last(order_only):
    reg = default_strategies()
    # 教材 strategy_ids 順序：第一個相容者
    c = _cand("a", {"compare", "sequence"}, ("teach_back", "inquiry"))
    assert select(["scaffold"], [c], reg, CTX).strategy_id == "inquiry"
    # no_typing：選項需要打字就不選
    assert select(["no_typing"], [_cand("a", {"compare"}, typing=True)], reg, CTX) is None
    assert select(["no_typing"], [_cand("a", {"compare"})], reg, CTX).strategy_id == "inquiry"
    # AI 關閉：只用 offline 策略
    probe_only = _cand("p", set(), ("probe",))
    assert select(["counterexample"], [probe_only], reg, CTX) is None
    assert select(["counterexample"], [probe_only], reg, SelectCtx(True, CTX.renderers, None, CTX.seed)).item_id == "p"
    # 有人不支援呈現器：不選
    assert select(["scaffold"], [_cand("a", {"compare"}, renderer="hologram")], reg, CTX) is None
    # 排除上一次（有其他候選時）
    two = [_cand("a", {"compare"}), _cand("b", {"compare"})]
    for last in ("a", "b"):
        got = select(["scaffold"], two, reg, SelectCtx(False, CTX.renderers, last, CTX.seed))
        assert got.item_id != last
    assert select(["scaffold"], two[:1], reg, SelectCtx(False, CTX.renderers, "a", CTX.seed)).item_id == "a"
    with pytest.raises(ValueError):
        select(["no_such_intent"], two, reg, CTX)


def test_candidates_from_pack():
    """real pack 的活動轉成候選：互動、呈現器、教材策略順序照登錄。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    cands = st.candidates(pack, default_registry())
    assert cands == [Candidate(item_id="sa-p2-flagpole", concept_id="solar-altitude", strategy_ids=("inquiry",),
                               interactions=frozenset({"manipulate", "simulate", "compare", "sequence"}),
                               renderer_id="solar_shadow", typing=False)]


# ---------------------------------------------------------------------- AC-EXT-03b：台詞來源（範本端）

def test_ext_03b_template_line_source_keeps_ids():
    """AC-EXT-03b：敘事只換 text，template_id 不變；逾時／關閉／遲到／不合規的生成一律回範本。"""
    lab = default_registry().build(load_packs("content/packs")["jh-science-seasons"], "sa-p2-flagpole")
    src = st.TemplateLines()
    base = src.line(lab, "ev_ok", True)
    assert base == lab.line("ev_ok", True)
    assert st.narrate(base, "同一根桿子比一比，就看得出來。") == {"template_id": base["template_id"],
                                                               "text": "同一根桿子比一比，就看得出來。"}
    for bad in (None, "", "長" * 41, "你好 {name}", "<b>粗</b>"):
        assert st.narrate(base, bad) == base
    assert st.narrate(None, "任何字") is None
    # 判定與台詞來源無關
    assert lab.grade_evidence(["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]).verdict == "ok"
