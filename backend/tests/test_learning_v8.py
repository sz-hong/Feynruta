"""interfaces §6.8：learning.service 的 v8 行為（daily_items、依模式的 record_session、history／profile／replay）。

用假的遊戲物件（只提供 learning_report()／replay_data() 與基本屬性）與暫存 SQLite 資料庫；時間一律注入，
而且刻意設在牆上時鐘之後（2031 年），若實作誤用 datetime.now() 會失敗。
"""
from __future__ import annotations

import copy
import random
from datetime import datetime, timedelta, timezone

import pytest

from backend.learning import service
from backend.store.db import Database

NOW = datetime(2031, 3, 10, 9, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
PACK_POINTS = {"c1": ["p1", "p2", "p3"], "c2": ["p1", "p2", "p3", "p4"], "c3": ["p1", "p2", "p3"]}


def as_dt(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def mastery_tuple(got):
    if got is None:
        return None
    if isinstance(got, dict):
        return got["interval_level"], as_dt(got["next_due"])
    level, nd = got
    return level, as_dt(nd)


def review_xp(update):
    return sum(x["amount"] for x in update["xp_awarded"] if x["reason"] == "review")


def badge(update, code):
    for b in update["new_badges"]:
        if b["code"] == code:
            return b["tier"]
    return None


# ======================================================================
# fixtures and fakes
# ======================================================================

@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "v8.db"))
    await d.init()
    for u in ("alice", "bob", "carol"):
        await d.create_user(u, "h")
    return d


_codes = iter(range(1, 10_000))


async def new_session(db, mode, members=(("alice", "A"),)):
    return await db.create_session(f"S{next(_codes)}", "test-pack", {"mode": mode}, list(members))


class FakeGame:
    """record_session 只需要 learning_report() 與 replay_data()；其他屬性照 §6.2 提供，以防實作讀取。"""

    def __init__(self, mode, reports, replay=None, teams=None):
        self.mode = mode
        self._reports = reports
        self._replay = replay if replay is not None else {}
        self.humans = list(reports)
        self.teams = teams or {"A": list(reports), "B": []}
        self.members = {u: t for t, us in self.teams.items() for u in us}
        self.creator = self.humans[0]
        self.finished = True
        self.active = False
        self.paused = False
        self.step = "SUMMARY"
        self.concept_id = None
        self.concept_ids = []
        self.score_public = {}

    def learning_report(self):
        return copy.deepcopy(self._reports)

    def replay_data(self):
        return copy.deepcopy(self._replay)

    def final_xp(self):
        return {u: r["xp"] for u, r in self._reports.items()}


def pt(pid, bet, success, wrong=None, corr=None, sampled=False, hinted=False, repaired=False):
    return {"point_id": pid, "bet": bet, "sampled": sampled, "success": success, "hinted": hinted,
            "wrong_text": wrong, "correction": corr, "repaired": repaired}


def bridge_report(points, *, mode="bridge", concept="c1", stars=1, xp=5, stage="novice", chain_ok=True,
                  flags=(), counts=None):
    cal = [{1: 1, 2: 2, 3: 3}[p["bet"]] if p["success"] else {1: 0, 2: -1, 3: -3}[p["bet"]]
           for p in points if p["bet"] is not None]
    first_ok = sum(1 for p in points if p["success"])
    c = {"points_first_ok": first_ok, "chain_ok": int(chain_ok), "deep_questions": 0, "flag_hits": 0,
         "repairs_ok": 0}
    c.update(counts or {})
    return {"mode": mode, "stars": stars, "xp": xp,
            "concepts": [{"concept_id": concept, "chapter_id": "ch1", "stage": stage, "points": points,
                          "chain_ok": chain_ok}],
            "calibration": cal, "flags": list(flags), "counts": c}


def hunt_report(hits, xp=None, rounds=5, difficulty="normal"):
    return {"mode": "hunt", "stars": 0, "xp": hits * 2 if xp is None else xp, "concepts": [], "calibration": [],
            "flags": [], "counts": {"fog_hits": hits},
            "hunt": {"difficulty": difficulty, "rounds": rounds, "hits": hits}}


GRID = {"ok": "🟩", "partial": "🟨", "wrong": "🟥"}


def daily_report(items):
    """items: [(item_id, kind, concept_id, point_id, lesson_id, verdict)]"""
    its = [{"item_id": i, "kind": k, "concept_id": c, "point_id": p, "lesson_id": l, "verdict": v}
           for i, k, c, p, l, v in items]
    xp = sum({"ok": 2, "partial": 1, "wrong": 0}[it["verdict"]] for it in its)
    return {"mode": "daily", "stars": 0, "xp": xp, "concepts": [], "calibration": [], "flags": [],
            "counts": {"recall_ok": sum(1 for it in its if it["verdict"] == "ok")},
            "daily": {"items": its, "grid": [GRID[it["verdict"]] for it in its]}}


async def record(db, pack, mode, reports, now=NOW, replay=None, members=None):
    members = members or [(u, "A") for u in reports]
    sid = await new_session(db, mode, members)
    teams = {"A": [u for u, t in members if t == "A"], "B": [u for u, t in members if t == "B"]}
    out = await service.record_session(db, pack, FakeGame(mode, reports, replay, teams), sid, now)
    return sid, out


async def add_lesson(db, created, user="alice", concept="c1", point="p1", pack_id="test-pack", bet=3):
    return await db.add_lesson(user, pack_id, concept, point, "錯的說法", "正確說法", bet, created,
                               created + DAY, created + 7 * DAY)


async def lesson_by_id(db, lid, user="alice"):
    found = [l for l in await db.lessons(user) if l["id"] == lid]
    assert found, f"lesson {lid} missing"
    return found[0]


def prof_badge(prof, code):
    found = [b for b in prof["badges"] if b["code"] == code]
    assert found, f"badge {code} missing from profile"
    return found[0]


# ======================================================================
# daily_items
# ======================================================================

def item_key(it):
    return (it["kind"], it["concept_id"], it["point_id"], it.get("lesson_id"))


async def test_daily_items_new_user_practice_fill(db, pack):
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(1))
    # spec §6.8：沒有到期題目 → 不足 3 題時補練習題；使用者沒玩過任何概念 → 從全部概念補
    assert len(items) == 3
    assert [it["item_id"] for it in items] == ["d1", "d2", "d3"]
    for it in items:
        assert it["kind"] == "practice"
        assert it["concept_id"] in PACK_POINTS
        assert it["point_id"] in PACK_POINTS[it["concept_id"]]
        assert it.get("lesson_id") is None


async def test_daily_items_deterministic_with_seed(db, pack):
    a = await service.daily_items(db, pack, "alice", NOW, random.Random(42))
    b = await service.daily_items(db, pack, "alice", NOW, random.Random(42))
    assert [item_key(x) for x in a] == [item_key(x) for x in b]


async def test_daily_items_order_lesson_concept_practice(db, pack):
    lid = await add_lesson(db, NOW - DAY - timedelta(hours=1), concept="c1", point="p2")   # 第 1 天到期
    await db.set_mastery("alice", "test-pack", "c2", 1, NOW - timedelta(hours=1))         # 概念到期
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(3))
    assert [it["item_id"] for it in items] == ["d1", "d2", "d3"]
    assert [it["kind"] for it in items] == ["lesson", "concept", "practice"]
    assert (items[0]["concept_id"], items[0]["point_id"], items[0]["lesson_id"]) == ("c1", "p2", lid)
    assert items[1]["concept_id"] == "c2" and items[1]["point_id"] in PACK_POINTS["c2"]
    assert items[1].get("lesson_id") is None
    assert items[2]["concept_id"] in PACK_POINTS and items[2]["point_id"] in PACK_POINTS[items[2]["concept_id"]]


async def test_daily_items_uses_injected_now(db, pack):
    # 錯題在 2031 年到期；牆上時鐘（2026 年）看起來還沒到期
    await add_lesson(db, NOW - DAY - timedelta(hours=1))
    await db.set_mastery("alice", "test-pack", "c2", 0, NOW - timedelta(minutes=1))
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(0))
    assert [it["kind"] for it in items][:2] == ["lesson", "concept"]
    # 同樣的資料在較早的時間點：都還沒到期 → 只有練習題
    early = await service.daily_items(db, pack, "alice", NOW - 2 * DAY, random.Random(0))
    assert [it["kind"] for it in early] == ["practice"] * 3


async def test_daily_items_lesson_due_rules(db, pack):
    not_yet = await add_lesson(db, NOW - timedelta(hours=2), point="p1")                 # 還沒到第 1 天
    d1_due = await add_lesson(db, NOW - 2 * DAY, point="p2")                               # 第 1 天到期
    d1_done = await add_lesson(db, NOW - 3 * DAY, point="p3")                              # 已做第 1 天、未到第 7 天
    await db.update_lesson(d1_done, {"d1_done": True})
    d7_due = await add_lesson(db, NOW - 8 * DAY, concept="c2", point="p1")                 # 第 7 天到期
    await db.update_lesson(d7_due, {"d1_done": True})
    resolved = await add_lesson(db, NOW - 9 * DAY, concept="c2", point="p2")
    await db.update_lesson(resolved, {"d1_done": True, "resolved_at": NOW - DAY})
    other_pack = await add_lesson(db, NOW - 2 * DAY, pack_id="other-pack")
    other_user = await add_lesson(db, NOW - 2 * DAY, user="bob")
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(0))
    lesson_ids = {it["lesson_id"] for it in items if it["kind"] == "lesson"}
    assert lesson_ids == {d1_due, d7_due}
    assert not lesson_ids & {not_yet, d1_done, resolved, other_pack, other_user}
    # 錯題排在最前面
    assert [it["kind"] for it in items][:2] == ["lesson", "lesson"]


async def test_daily_items_max_five(db, pack):
    for c, p in [("c1", "p1"), ("c1", "p2"), ("c2", "p1"), ("c2", "p2")]:
        await add_lesson(db, NOW - 2 * DAY, concept=c, point=p)
    for c in ("c1", "c2", "c3"):
        await db.set_mastery("alice", "test-pack", c, 1, NOW - DAY)
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(5))
    assert len(items) == 5
    assert [it["item_id"] for it in items] == ["d1", "d2", "d3", "d4", "d5"]
    assert [it["kind"] for it in items] == ["lesson"] * 4 + ["concept"]


async def test_daily_items_no_practice_when_three_due(db, pack):
    for c in ("c1", "c2", "c3"):
        await db.set_mastery("alice", "test-pack", c, 2, NOW - DAY)
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(9))
    assert [it["kind"] for it in items] == ["concept"] * 3
    assert sorted(it["concept_id"] for it in items) == ["c1", "c2", "c3"]   # 每個到期概念各 1 條
    for it in items:
        assert it["point_id"] in PACK_POINTS[it["concept_id"]]


async def test_daily_items_concept_point_drawn_with_rng(db, pack):
    await db.set_mastery("alice", "test-pack", "c2", 1, NOW - DAY)
    seen = set()
    for seed in range(40):
        items = await service.daily_items(db, pack, "alice", NOW, random.Random(seed))
        con = [it for it in items if it["kind"] == "concept"]
        assert len(con) == 1 and con[0]["concept_id"] == "c2"
        seen.add(con[0]["point_id"])
    assert len(seen) > 1                     # 由 rng 抽，不是固定第一條


async def test_daily_items_practice_from_played_concepts(db, pack):
    # 玩過 c1（未到期）→ 練習題只從 c1 補
    sid = await new_session(db, "bridge")
    await db.add_concept_result("alice", sid, "test-pack", "ch1", "c1", 3, 3, NOW - DAY)
    await db.set_mastery("alice", "test-pack", "c1", 2, NOW + 5 * DAY)
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(7))
    # spec: 「從使用者玩過的該主題包概念（沒有則全部概念）隨機補」——只玩過 1 個概念時，3 題都來自它
    assert [it["kind"] for it in items] == ["practice"] * 3
    assert {it["concept_id"] for it in items} == {"c1"}


async def test_daily_items_other_pack_mastery_ignored(db, pack):
    await db.set_mastery("alice", "other-pack", "c1", 1, NOW - DAY)
    items = await service.daily_items(db, pack, "alice", NOW, random.Random(0))
    assert all(it["kind"] == "practice" for it in items)


# ======================================================================
# record_session：bridge／solo
# ======================================================================

async def test_bridge_returns_update_per_human(db, pack):
    reps = {"alice": bridge_report([pt("p1", 2, True), pt("p3", 2, True)]),
            "bob": bridge_report([pt("p2", 1, True)])}
    _, out = await record(db, pack, "bridge", reps, members=[("alice", "A"), ("bob", "B")])
    assert set(out) == {"alice", "bob"}
    for up in out.values():
        assert {"xp_awarded", "new_badges", "lesson_added", "stage_changes"} <= set(up)
        assert isinstance(up["xp_awarded"], list) and isinstance(up["new_badges"], list)
        assert isinstance(up["stage_changes"], list)


async def test_bridge_adds_lessons_for_bet_ge_2_failures(db, pack):
    rep = bridge_report([pt("p1", 3, False, "錯一", "對一"), pt("p2", 2, False, None, None),
                         pt("p3", 1, False, "錯三", "對三")])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert out["alice"]["lesson_added"] == 2
    ls = await db.lessons("alice")
    assert sorted((l["concept_id"], l["point_id"], l["bet_level"]) for l in ls) == [("c1", "p1", 3), ("c1", "p2", 2)]
    l1 = next(l for l in ls if l["point_id"] == "p1")
    assert l1["quote"] == "錯一" and l1["correction"] == "對一"
    # spec: game-rules §6「第 1、7 天再挑戰」→ due_d1 = now + 1 天、due_d7 = now + 7 天
    assert as_dt(l1["due_d1"]) == NOW + DAY and as_dt(l1["due_d7"]) == NOW + 7 * DAY
    assert not l1["d1_done"] and l1["resolved_at"] is None


async def test_solo_single_bet_lesson_only_sampled(db, pack):
    rep = bridge_report([pt("p1", 3, False, "錯", "對", sampled=True), pt("p2", None, False, "錯", "對"),
                         pt("p3", 3, True, sampled=True)], mode="solo", stage="expert")
    _, out = await record(db, pack, "solo", {"alice": rep})
    assert out["alice"]["lesson_added"] == 1
    assert [l["point_id"] for l in await db.lessons("alice")] == ["p1"]


async def test_bridge_first_play_sets_mastery_and_concept_result(db, pack):
    rep = bridge_report([pt("p1", 2, True), pt("p2", 2, False), pt("p3", 1, True)])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c1")) == (0, NOW + DAY)
    assert review_xp(out["alice"]) == 0
    got = await db.recent_concept_results("alice", "test-pack", "ch1")
    r = got[0]
    pair = (r["assigned"], r["first_ok"]) if isinstance(r, dict) else tuple(r)[:2]
    assert pair == (3, 2)


async def test_bridge_due_concept_all_ok_gives_review_4(db, pack):
    await db.set_mastery("alice", "test-pack", "c1", 1, NOW - DAY)
    rep = bridge_report([pt("p1", 2, True), pt("p2", 3, True), pt("p3", 1, True)], stars=3)
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert review_xp(out["alice"]) == 4
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c1")) == (2, NOW + 7 * DAY)
    assert (await db.xp_by_reason("alice")).get("review") == 4


async def test_bridge_not_due_no_review_bonus(db, pack):
    await db.set_mastery("alice", "test-pack", "c1", 1, NOW + DAY)
    rep = bridge_report([pt("p1", 2, True), pt("p2", 3, True), pt("p3", 1, True)])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert review_xp(out["alice"]) == 0


async def test_bridge_due_but_failed_resets_mastery(db, pack):
    await db.set_mastery("alice", "test-pack", "c1", 3, NOW - DAY)
    rep = bridge_report([pt("p1", 1, True), pt("p2", 1, False), pt("p3", 1, True)])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert review_xp(out["alice"]) == 0
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c1")) == (0, NOW + DAY)


async def test_bridge_lesson_rechallenge_flip(db, pack):
    lid = await add_lesson(db, NOW - 8 * DAY, point="p1")
    await db.update_lesson(lid, {"d1_done": True})
    rep = bridge_report([pt("p1", 2, True), pt("p2", 2, True), pt("p3", 2, True)])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert review_xp(out["alice"]) == 4               # 第一次玩這個概念（沒有 mastery）→ 沒有到期加給
    assert badge(out["alice"], "flipper") == "bronze"
    assert as_dt((await lesson_by_id(db, lid))["resolved_at"]) == NOW


async def test_bridge_stage_novice_to_expert(db, pack):
    sid = await new_session(db, "bridge")
    await db.add_concept_result("alice", sid, "test-pack", "ch1", "c2", 4, 4, NOW - 2 * DAY)
    await db.add_concept_result("alice", sid, "test-pack", "ch1", "c3", 3, 3, NOW - DAY)
    rep = bridge_report([pt("p1", 2, True), pt("p2", 2, True), pt("p3", 2, True)])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert {"pack_id": "test-pack", "chapter_id": "ch1", "from": "novice", "to": "expert"} in out["alice"]["stage_changes"]
    assert (await db.get_stage("alice", "test-pack", "ch1"))[0] == "expert"


async def test_bridge_stage_expert_to_novice(db, pack):
    await db.set_stage("alice", "test-pack", "ch1", "expert", False)
    sid = await new_session(db, "bridge")
    await db.add_concept_result("alice", sid, "test-pack", "ch1", "c2", 4, 0, NOW - 2 * DAY)
    await db.add_concept_result("alice", sid, "test-pack", "ch1", "c3", 3, 1, NOW - DAY)
    rep = bridge_report([pt("p1", None, False), pt("p2", None, False), pt("p3", 3, False, sampled=True)],
                        stage="expert")
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert {"pack_id": "test-pack", "chapter_id": "ch1", "from": "expert", "to": "novice"} in out["alice"]["stage_changes"]
    assert (await db.get_stage("alice", "test-pack", "ch1"))[0] == "novice"


async def test_bridge_stage_unchanged_with_fewer_than_three(db, pack):
    rep = bridge_report([pt("p1", 2, True), pt("p2", 2, True), pt("p3", 2, True)])
    _, out = await record(db, pack, "bridge", {"alice": rep})
    assert out["alice"]["stage_changes"] == []
    assert (await db.get_stage("alice", "test-pack", "ch1"))[0] == "novice"


async def test_bridge_all_lit_and_replay_saved(db, pack):
    replay = {"teams": {"A": ["alice"], "B": ["AI學徒B"]},
              "concepts": [{"concept_id": "c1", "title": "概念一", "bridges": {"A": [], "B": []},
                            "verdicts": [], "questions": []}],
              "score": {"brightness": 10, "max": 10, "stars": 3}}
    rep = bridge_report([pt("p1", 3, True), pt("p2", 3, True), pt("p3", 3, True)], mode="solo", stars=3)
    sid, out = await record(db, pack, "solo", {"alice": rep}, replay=replay,
                            members=[("alice", "A"), ("AI學徒B", "B")])
    assert badge(out["alice"], "all_lit") == "single"
    assert await db.replay(sid) == replay
    assert set(out) == {"alice"}                       # 學徒不在 learning_report 中


# ======================================================================
# record_session：hunt
# ======================================================================

async def test_hunt_only_result_and_badges(db, pack):
    replay = {"rounds": [{"round": 1, "concept_id": "c1",
                          "sentences": [{"sentence_id": "s1", "text": "x", "is_error": True}],
                          "picked": ["s1"], "points": 2}]}
    sid, out = await record(db, pack, "hunt", {"alice": hunt_report(5)}, replay=replay)
    up = out["alice"]
    assert up["lesson_added"] == 0
    assert up["stage_changes"] == []
    assert review_xp(up) == 0
    assert badge(up, "fog_hunter") == "bronze"
    assert await db.lessons("alice") == []
    assert await db.mastery_list("alice") == []
    assert await db.recent_concept_results("alice", "test-pack", "ch1") == []
    hist = await service.history(db, "alice")
    assert len(hist) == 1 and hist[0]["session_id"] == sid
    assert hist[0]["mode"] == "hunt" and hist[0]["xp"] == 10 and hist[0]["stars"] == 0
    assert await db.replay(sid) == replay


async def test_hunt_fog_hits_accumulate(db, pack):
    _, out1 = await record(db, pack, "hunt", {"alice": hunt_report(3)})
    assert badge(out1["alice"], "fog_hunter") is None
    prof = await service.profile(db, "alice", NOW)
    fh = prof_badge(prof, "fog_hunter")
    assert fh["value"] == 3 and fh["tier"] is None and fh["next"] == 5
    _, out2 = await record(db, pack, "hunt", {"alice": hunt_report(3)}, now=NOW + timedelta(hours=1))
    assert badge(out2["alice"], "fog_hunter") == "bronze"
    prof = await service.profile(db, "alice", NOW + timedelta(hours=1))
    fh = prof_badge(prof, "fog_hunter")
    assert fh["value"] == 6 and fh["tier"] == "bronze" and fh["next"] == 20


async def test_hunt_does_not_touch_due_lessons(db, pack):
    lid = await add_lesson(db, NOW - 2 * DAY)
    await record(db, pack, "hunt", {"alice": hunt_report(1)})
    l = await lesson_by_id(db, lid)
    assert not l["d1_done"] and l["resolved_at"] is None


# ======================================================================
# record_session：daily
# ======================================================================

async def test_daily_lesson_d1_ok(db, pack):
    lid = await add_lesson(db, NOW - DAY - timedelta(hours=1))
    rep = daily_report([("d1", "lesson", "c1", "p1", lid, "ok")])
    _, out = await record(db, pack, "daily", {"alice": rep})
    up = out["alice"]
    assert review_xp(up) == 4
    assert badge(up, "flipper") is None
    l = await lesson_by_id(db, lid)
    assert l["d1_done"] and l["resolved_at"] is None
    assert up["lesson_added"] == 0 and up["stage_changes"] == []


async def test_daily_lesson_d7_ok_flips(db, pack):
    lid = await add_lesson(db, NOW - 7 * DAY - timedelta(hours=1))
    await db.update_lesson(lid, {"d1_done": True})
    rep = daily_report([("d1", "lesson", "c1", "p1", lid, "ok")])
    _, out = await record(db, pack, "daily", {"alice": rep})
    assert review_xp(out["alice"]) == 4
    assert badge(out["alice"], "flipper") == "bronze"
    assert as_dt((await lesson_by_id(db, lid))["resolved_at"]) == NOW


@pytest.mark.parametrize("verdict", ["partial", "wrong"])
async def test_daily_lesson_d7_not_ok_postpones(db, pack, verdict):
    lid = await add_lesson(db, NOW - 8 * DAY)
    await db.update_lesson(lid, {"d1_done": True})
    rep = daily_report([("d1", "lesson", "c1", "p1", lid, verdict)])
    _, out = await record(db, pack, "daily", {"alice": rep})
    # spec §6.8：challenge(entry, verdict == "ok", now)——partial 也算失敗
    assert review_xp(out["alice"]) == 0
    l = await lesson_by_id(db, lid)
    assert l["resolved_at"] is None and as_dt(l["due_d7"]) == NOW + 7 * DAY


async def test_postponed_d7_waits_in_review_and_daily_items(db, pack):
    lid = await add_lesson(db, NOW - 8 * DAY)
    rep = daily_report([("d1", "lesson", "c1", "p1", lid, "wrong")])
    await record(db, pack, "daily", {"alice": rep})
    assert (await lesson_by_id(db, lid))["d1_done"]              # D7 失敗同時寫 d1_done（退版保護，data-model §2.1）
    for now, due in [(NOW + 2 * DAY, "waiting"), (NOW + 7 * DAY, "d7")]:
        review = await service.review(db, "alice", now)
        assert review["lessons"][0]["due"] == due
        items = await service.daily_items(db, pack, "alice", now, random.Random(0))
        assert [i["lesson_id"] for i in items if i["kind"] == "lesson"] == ([lid] if due == "d7" else [])


async def test_daily_concept_due_ok(db, pack):
    await db.set_mastery("alice", "test-pack", "c2", 1, NOW - DAY)
    rep = daily_report([("d1", "concept", "c2", "p3", None, "ok")])
    _, out = await record(db, pack, "daily", {"alice": rep})
    assert review_xp(out["alice"]) == 4
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c2")) == (2, NOW + 7 * DAY)
    assert (await db.xp_by_reason("alice")).get("review") == 4


@pytest.mark.parametrize("verdict", ["partial", "wrong"])
async def test_daily_concept_due_not_ok(db, pack, verdict):
    # spec: §6.8「到期且 ok → +4，並以 next_mastery(level, verdict == "ok", now) 更新」——
    # 參數帶 verdict == "ok" 表示不 ok 時也要更新（回到 level 0）
    await db.set_mastery("alice", "test-pack", "c2", 2, NOW - DAY)
    rep = daily_report([("d1", "concept", "c2", "p1", None, verdict)])
    _, out = await record(db, pack, "daily", {"alice": rep})
    assert review_xp(out["alice"]) == 0
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c2")) == (0, NOW + DAY)


async def test_daily_practice_does_not_change_schedule(db, pack):
    await db.set_mastery("alice", "test-pack", "c3", 2, NOW + 4 * DAY)
    rep = daily_report([("d1", "practice", "c3", "p1", None, "ok"),
                        ("d2", "practice", "c1", "p2", None, "ok"),
                        ("d3", "practice", "c3", "p2", None, "wrong")])
    _, out = await record(db, pack, "daily", {"alice": rep})
    assert review_xp(out["alice"]) == 0
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c3")) == (2, NOW + 4 * DAY)
    assert await db.get_mastery("alice", "test-pack", "c1") is None
    assert await db.lessons("alice") == []


async def test_daily_mixed_items(db, pack):
    lid = await add_lesson(db, NOW - 2 * DAY, concept="c1", point="p2")
    await db.set_mastery("alice", "test-pack", "c2", 0, NOW - DAY)
    rep = daily_report([("d1", "lesson", "c1", "p2", lid, "ok"),
                        ("d2", "concept", "c2", "p1", None, "ok"),
                        ("d3", "practice", "c3", "p1", None, "partial")])
    _, out = await record(db, pack, "daily", {"alice": rep})
    assert review_xp(out["alice"]) == 8
    assert (await lesson_by_id(db, lid))["d1_done"]
    assert mastery_tuple(await db.get_mastery("alice", "test-pack", "c2")) == (1, NOW + 3 * DAY)


async def test_daily_days_badge_counts_distinct_days(db, pack):
    rep = daily_report([("d1", "practice", "c1", "p1", None, "ok")])
    t1 = NOW
    _, o1 = await record(db, pack, "daily", {"alice": rep}, now=t1)
    _, o2 = await record(db, pack, "daily", {"alice": rep}, now=t1 + timedelta(hours=3))   # 同一天
    _, o3 = await record(db, pack, "daily", {"alice": rep}, now=t1 + DAY)
    assert badge(o1["alice"], "daily") is None
    assert badge(o2["alice"], "daily") is None
    assert badge(o3["alice"], "daily") is None                # 只有 2 個不同日期
    prof = await service.profile(db, "alice", t1 + DAY)
    d = prof_badge(prof, "daily")
    assert d["value"] == 2 and d["tier"] is None and d["next"] == 3
    _, o4 = await record(db, pack, "daily", {"alice": rep}, now=t1 + 2 * DAY)
    assert badge(o4["alice"], "daily") == "bronze"
    assert badge(o4["alice"], "fog_hunter") is None


async def test_daily_days_only_counts_daily_mode(db, pack):
    for i in range(3):
        await record(db, pack, "hunt", {"alice": hunt_report(0)}, now=NOW + i * DAY)
    prof = await service.profile(db, "alice", NOW + 3 * DAY)
    assert prof_badge(prof, "daily")["value"] == 0


# ======================================================================
# history／profile／replay
# ======================================================================

async def test_history_includes_mode_newest_first(db, pack):
    s1, _ = await record(db, pack, "bridge", {"alice": bridge_report([pt("p1", 1, True)])}, now=NOW)
    s2, _ = await record(db, pack, "hunt", {"alice": hunt_report(2)}, now=NOW + timedelta(hours=1))
    s3, _ = await record(db, pack, "daily", {"alice": daily_report([("d1", "practice", "c1", "p1", None, "ok")])},
                         now=NOW + timedelta(hours=2))
    hist = await service.history(db, "alice")
    assert [(h["session_id"], h["mode"]) for h in hist] == [(s3, "daily"), (s2, "hunt"), (s1, "bridge")]
    for h in hist:
        assert {"session_id", "pack_id", "mode", "stars", "xp", "ended_at"} <= set(h)
        assert h["pack_id"] == "test-pack"


async def test_profile_mode_counts(db, pack):
    await record(db, pack, "bridge", {"alice": bridge_report([pt("p1", 1, True)])})
    await record(db, pack, "hunt", {"alice": hunt_report(1)})
    await record(db, pack, "hunt", {"alice": hunt_report(1)})
    await record(db, pack, "daily", {"alice": daily_report([("d1", "practice", "c1", "p1", None, "ok")])})
    prof = await service.profile(db, "alice", NOW)
    mc = prof["mode_counts"]
    expected = {"bridge": 1, "hunt": 2, "daily": 1}
    for k, v in expected.items():
        assert mc.get(k) == v
    assert all(v == 0 for k, v in mc.items() if k not in expected)
    assert len(prof["badges"]) == 12
    assert "author" not in {b["code"] for b in prof["badges"]}
    assert "daily" in {b["code"] for b in prof["badges"]}


async def test_profile_mode_counts_empty_user(db):
    prof = await service.profile(db, "carol", NOW)
    assert all(v == 0 for v in prof["mode_counts"].values())


async def test_replay_hunt_returns_replay_data(db, pack):
    replay = {"rounds": [{"round": 1, "concept_id": "c1",
                          "sentences": [{"sentence_id": "s1", "text": "對", "is_error": False},
                                        {"sentence_id": "s2", "text": "錯", "is_error": True}],
                          "picked": ["s2"], "points": 2}]}
    sid, _ = await record(db, pack, "hunt", {"alice": hunt_report(1)}, replay=replay)
    assert await service.replay(db, sid, "alice") == replay
    with pytest.raises(PermissionError):
        await service.replay(db, sid, "bob")
    with pytest.raises(KeyError):
        await service.replay(db, sid + 999, "alice")


async def test_replay_daily_returns_replay_data(db, pack):
    replay = {"items": [{"item_id": "d1", "kind": "practice", "concept_id": "c1", "point_id": "p1",
                         "text": "我的回答", "verdict": "ok", "points": 2}], "grid": ["🟩"]}
    rep = daily_report([("d1", "practice", "c1", "p1", None, "ok")])
    sid, _ = await record(db, pack, "daily", {"alice": rep}, replay=replay)
    # spec: §6.6 沒有定義 DailyGame.replay_data() 的格式；只要求 replay() 原樣回傳
    assert await service.replay(db, sid, "alice") == replay
