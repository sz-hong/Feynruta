"""G08 審查修正（技術主管 72d1c26 審查）：關主一定打得贏；選方式之前不洩題；斷線、全員跳過、離開的收尾。

1. 新規則不能輪替（只剩一種題型、或沒有核可組句而排除 talk 後只剩一種）→ 開戰時判定，這一場照原規則，
   答對的隊伍一定打贏；季節包每位關主、多個種子都打得贏。
2. 選方式之前：提示卷 WRONG_STEP（不扣卷）、pick_reason 不送；選定後才給。
a. 已選未答就斷線：隊友等到重連或寬限期滿，期滿即結算。b. 全員每回合跳過到第 8 回合：一般撤退、可再挑戰、
   不扣不給。c. 選方式階段離開：不留倒數、不補未作答。
"""
from __future__ import annotations

import itertools

import pytest

import backend.game.expedition.boss_phases as bp
import backend.game.expedition.coop as coop_mod
from backend.game.expedition.coop import BOSS_MAX_ROUNDS
from backend.learning.director import BOSS_REASON
from backend.tests.test_lab_g08_modes import BOSS, _answer, _call, _code, _last_battle, _mode, _pack, talk_rounds  # noqa: F401
from backend.tests.test_lab_kit import PACK, Box
from shared.protocol import ErrorCode, ExpUseItemPayload

NAMES = ("amy", "ben", "cat", "dan")


def _correct(cur):
    key, qt = cur["key"], cur["qtype"]
    if qt in ("quiz", "scenario"):
        return key["answer"]
    if qt == "fog":
        return {"sentence_id": key["error_id"], "choice": key["correct_choice"]}
    if qt == "chain":
        return key["order"]
    return key["answer_card"]["content"]


def _start(b, boss, users):
    for u in users:
        b.p(u).current = None
        b.p(u).hp = b.p(u).hp_max
    b.deliver(b.g._battle_start(b.g.world.encounters[boss], list(users), None))
    return b.g.battles.get(boss)


def _play_to_the_end(b, boss, users):
    """全隊每回合答對（方式回合選 free）；回傳是否打贏。"""
    for _ in range(BOSS_MAX_ROUNDS * len(users) + 4):
        bt = b.g.battles.get(boss)
        if bt is None:
            break
        for u in list(bt["alive"]):
            if bt["over"] or u in bt["answered"]:
                continue
            m = (bt.get("modes") or {}).get(u)
            if m is not None and m["state"] == "offered":
                _mode(b, u, "free") if boss == BOSS else _call_mode(b, u, boss, bt)
            cur = b.p(u).current
            _call(b, u, "EXP_ANSWER", _ans(boss, _correct(cur)))
    return boss in b.g.opened


def _call_mode(b, u, boss, bt):
    from shared.protocol import ExpBossModePayload
    _call(b, u, "EXP_BOSS_MODE", ExpBossModePayload(encounter_id=boss, round=bt["round"] + 1, mode="free"))


def _ans(boss, answer):
    from shared.protocol import ExpAnswerPayload
    return ExpAnswerPayload(encounter_id=boss, level=3, answer=answer)


# ---------------------------------------------------------------------------------------------- 1. 打得贏


FLAGS = [dict(boss_phases=p, boss_explain_modes=m) for p, m in itertools.product((False, True), repeat=2)]


@pytest.mark.parametrize("n", [1, 4])
@pytest.mark.parametrize("flags", FLAGS, ids=lambda f: f"phases{int(f['boss_phases'])}-modes{int(f['boss_explain_modes'])}")
@pytest.mark.parametrize("material", ["quiz_only", "talk_dropped"])
def test_1_team_answering_correctly_always_wins(monkeypatch, n, flags, material):
    real = bp.boss_types_available
    keep = {"quiz"} if material == "quiz_only" else {"talk", "quiz"}
    monkeypatch.setattr(bp, "boss_types_available", lambda *a, **k: [t for t in real(*a, **k) if t in keep])
    users = NAMES[:n]
    b = Box(users, seed=11, pack=_pack(status="pending" if material == "talk_dropped" else "approved"))
    b.g.flags.update(flags)
    _start(b, BOSS, users)
    assert _play_to_the_end(b, BOSS, users)
    short = flags["boss_phases"] or flags["boss_explain_modes"] if material == "quiz_only" else flags["boss_explain_modes"]
    assert [r["encounter_id"] for r in getattr(b.g, "material_shortages", [])] == ([BOSS] if short else [])


@pytest.mark.parametrize("seed", range(8))
def test_1_every_season_boss_is_winnable_with_all_g08_flags(seed):
    for boss in ("z0-boss", "z1-boss", "z2-boss", "summit-boss"):
        for users in (("amy",), NAMES):
            b = Box(users, seed=seed)
            b.g.flags.update(boss_phases=True, boss_explain_modes=True)
            b.g.opened.discard(boss)
            _start(b, boss, users)
            assert _play_to_the_end(b, boss, users), (boss, seed, len(users))


# ---------------------------------------------------------------------------------------------- 2. 不洩題


def test_2_hint_before_choosing_is_refused_without_spending_and_allowed_after(talk_rounds):
    from backend.tests.test_lab_g08_modes import _box
    b = _box()
    for u in ("amy", "ben"):
        b.p(u).items["hint"] = 2
    use = lambda u: _call(b, u, "EXP_USE_ITEM", ExpUseItemPayload(item="hint"))  # noqa: E731
    assert _code(use, "amy") == ErrorCode.WRONG_STEP and b.p("amy").items["hint"] == 2
    _mode(b, "amy", "free")
    use("amy")
    assert b.p("amy").items["hint"] == 1
    _mode(b, "ben", "skip")
    assert _code(use, "ben") == ErrorCode.WRONG_STEP and b.p("ben").items["hint"] == 2


def test_2_pick_reason_waits_until_the_choice(talk_rounds, monkeypatch):
    from backend.tests.test_lab_g08_modes import _box
    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_picks", lambda self, b, cid, qs, **kw: {"amy": (0, BOSS_REASON)})
    b = _box()
    offer = [m for u, m in b.sent if u == "amy" and m["type"] == "EXP_BATTLE"]
    assert offer and all("pick_reason" not in m["payload"] for m in offer)
    assert "pick_reason" not in b.g._coop_reply("amy")
    b.clear_sent()
    _mode(b, "amy", "compose")
    m = _last_battle(b, "amy")
    assert m["my_mode"] == "compose" and m["pick_reason"]["reason_key"] == BOSS_REASON
    assert not [x for u, x in b.sent if u != "amy" and "pick_reason" in x["payload"]]


# ---------------------------------------------------------------------------------------------- a、b、c


@pytest.mark.parametrize("n", [2, 4])
def test_a_chosen_then_offline_waits_the_offline_budget_then_the_round_resolves(talk_rounds, n):
    from backend.tests.test_lab_g08_modes import _box
    users = NAMES[:n]
    b = _box(users)
    for u in users:
        _mode(b, u, "free")
    b.deliver(b.g.on_disconnect("amy"))
    for u in users[1:]:
        _answer(b, u, "正午太陽最高")
    bt = b.g.battles[BOSS]
    b.tick(9.9)                                          # W6-2：已選方式、離線 → 隊友合計最多再等 10 秒（§9.4.1）
    assert bt["round"] == 0 and "amy" in bt["alive"]
    b.tick(0.1)
    assert bt["round"] == 1 and "amy" in bt["alive"] and bt["out"] == ["amy"]
    assert [r["reason"] for r in bt["unanswered_log"]] == ["disconnected"]
    b.deliver(b.g.on_grace_expired("amy"))
    assert "amy" not in bt["alive"] and set(bt["alive"]) == set(users[1:])


def test_b_everyone_skips_every_round_ends_as_a_normal_retreat_and_can_retry(talk_rounds):
    from backend.tests.test_lab_g08_modes import _box
    b = _box(("amy", "ben"))
    before = {u: (b.p(u).hp, b.p(u).lights, len(b.p(u).log), len(b.p(u).mistakes)) for u in ("amy", "ben")}
    for _ in range(BOSS_MAX_ROUNDS):
        for u in ("amy", "ben"):
            _mode(b, u, "skip")
    assert BOSS not in b.g.battles and BOSS not in b.g.busy and BOSS not in b.g.opened
    assert all(b.p(u).current is None for u in ("amy", "ben"))
    assert _last_battle(b, "amy")["battle"]["retreat"] is True
    assert {u: (b.p(u).hp, b.p(u).lights, len(b.p(u).log), len(b.p(u).mistakes)) for u in ("amy", "ben")} == before
    un = [e for u in ("amy", "ben") for e in b.p(u).events_mem if e["verb"] == "unanswered"]
    assert len(un) == 2 * BOSS_MAX_ROUNDS
    assert _start(b, BOSS, ("amy", "ben")) is not None                              # 可再挑戰


def test_c_leaving_while_offered_leaves_no_timer_and_no_unanswered_event(talk_rounds):
    from backend.tests.test_lab_g08_modes import _box
    from shared.protocol import EmptyPayload
    b = _box(("amy", "ben", "cat"))
    _call(b, "amy", "EXP_LEAVE_ENCOUNTER", EmptyPayload())
    bt = b.g.battles[BOSS]
    assert "amy" not in bt["alive"] and "amy" not in (bt["modes"] or {})
    _mode(b, "ben", "free")
    b.tick(60)                                           # cat 逾時；amy 不在戰鬥裡，不補
    assert b.g.boss_next_deadline() is None or b.g.boss_next_deadline() > b.clock.t
    un = [(e["username"], e["unanswered_reason"]) for p in b.g.players.values() for e in p.events_mem
          if e["verb"] == "unanswered"]
    assert un == [("cat", "timeout")]


def test_c_knocked_out_player_gets_no_timer_or_unanswered_later(talk_rounds):
    from backend.tests.test_lab_g08_modes import _box
    b = _box(("amy", "ben"))
    _mode(b, "amy", "free")
    b.p("amy").hp = 1
    _answer(b, "amy", "不知道", level=3)                # 答錯押 3 → 體力歸零、退出戰鬥
    bt = b.g.battles[BOSS]
    assert "amy" not in bt["alive"]
    _mode(b, "ben", "skip")
    b.tick(120)
    assert not [e for e in b.p("amy").events_mem if e["verb"] == "unanswered"]


# ---------------------------------------------------------------------------------------------- G01 回報


def test_g01_the_last_skip_reports_the_round_it_skipped(talk_rounds):
    from backend.tests.test_lab_g08_modes import _box
    from shared.protocol import ExpBossModePayload
    b = _box(("amy", "ben"))
    _mode(b, "amy", "skip")
    r = _call(b, "ben", "EXP_BOSS_MODE", ExpBossModePayload(encounter_id=BOSS, round=1, mode="skip"))
    assert r["unanswered"] == {"round": 1, "reason": "skipped"} and b.g.battles[BOSS]["round"] == 1


def test_g01_safety_net_retreat_carries_reason_material_shortage(monkeypatch):
    """開戰判定被繞過（安全網）：回合中抽不到題 → 撤退，公開 battle 帶 reason，不帶玩家或重點資料。"""
    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_rules_check", lambda self, b: None)
    real = bp.boss_types_available
    monkeypatch.setattr(bp, "boss_types_available", lambda *a, **k: [t for t in real(*a, **k) if t == "quiz"])
    b = Box(("amy", "ben"), seed=3)
    b.g.flags["boss_phases"] = True
    bt = _start(b, BOSS, ("amy", "ben"))
    b.clear_sent()
    b.deliver(b.g._battle_resolve(bt))
    for u in ("amy", "ben"):
        last = [m["payload"]["battle"] for m in b.got(u, "EXP_BATTLE")][-1]
        assert last["retreat"] is True and last["reason"] == "material_shortage"
        assert not {"point_id", "user", "username"} & set(last)


def test_g01_normal_retreat_has_no_reason(talk_rounds):
    from backend.tests.test_lab_g08_modes import _box
    b = _box(("amy",))
    for _ in range(BOSS_MAX_ROUNDS):
        _mode(b, "amy", "skip")
    assert "reason" not in _last_battle(b, "amy")["battle"]
