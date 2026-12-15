"""審核狀態：`review: pending` 的迷霧段落不上正式島（specs/content-pack.md §1.8；
docs/plans/eai-delivery-plan.md §5 G02 裁定）；以及真實主題包的活動清單（擴充房開房依據）。
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import pytest

from backend.game.expedition.questions import boss_round_question, boss_round_type, make_question
from backend.game.expedition.world import build_world
from backend.packs.loader import load_packs
from backend.packs.schema import FogSegment, Pack

SA = "solar-altitude"
SEEDS = list(range(60))
# 改動前在整合分支 fece4d1 計算：擴充房的島（seed 0..199、None）與關主題序列
EXPANSION_FINGERPRINT = "6c5d43155961279e1acb6c75577bcb6d457af1e0a717ebff78ee14a0580ca2de"
# protocol.md EXP_WORLD（技術主管補，W2）：擴充房村民帶 lab: true 後的新指紋（W2d 記錄）；拿掉 lab 仍須等於上面的舊指紋
EXPANSION_FINGERPRINT_LAB = "3b99cb74fad292e3e0ae79503c079ec5e8448c2aa98567370f80515217919d6b"
BOSS_GENERAL_FINGERPRINT = "1cf4eeda2939caa5e7919703b163d9c36d16af51341a4142097340c305bb83b7"
BOSS_EXPANSION_FINGERPRINT = "49f15e2177305c02ee731605b9c37e9626d3e8348fad07dadf0d4a4e4600567f"
# SPEC-AI §1.1 第 1 條（P0，技術主管 W2b 裁定）：公開迷霧題加 origin 後的新指紋（W2c 記錄）；
# 拿掉 origin 仍須等於上面兩個舊指紋
BOSS_GENERAL_FINGERPRINT_ORIGIN = "081a73437fea7ea23b33752227847ca082c4ee5f0be8717577883c0e3ca7b3fb"
BOSS_EXPANSION_FINGERPRINT_ORIGIN = "cd35a7f1abb22cd7edd50b5b9f780f66dd0efb22c72166d64c9ec1575ad51b12"


def _dict() -> dict:
    return json.loads(Path("content/packs/jh-science-seasons.json").read_text(encoding="utf-8"))


def _pending(fog_ids: list[str], concept: str = SA) -> Pack:
    d = _dict()
    c = next(c for c in d["concepts"] if c["concept_id"] == concept)
    for f in c["fog"]:
        if f["fog_id"] in fog_ids:
            f["review"] = "pending"
    return Pack.model_validate(d)


def _sentences(pack: Pack, concept: str, fog_id: str) -> tuple:
    return tuple(s.text for f in pack.concept(concept).fog if f.fog_id == fog_id for s in f.sentences)


def _boss_fogs(pack: Pack, concept_ids: list[str], exclude=None, ai_fogs=(), rounds=150) -> list[tuple]:
    rng = random.Random(11)
    out, last = [], None
    for r in range(rounds):
        cid, qtype = boss_round_type(pack, concept_ids, r, last, rng, exclude=exclude)
        last = qtype
        for offset in (0, 1, 2):
            q, _ = boss_round_question(pack, cid, qtype, r, rng, offset=offset, exclude=exclude,
                                       ai_fogs=ai_fogs if cid == SA else ())
            if qtype == "fog":
                out.append((cid, tuple(s["text"] for s in q["sentences"])))
    return out


@pytest.mark.parametrize("activities", [False, True], ids=["general", "expansion"])
def test_pending_fog_never_on_monsters(activities):
    """§1.8：pending 段落不進迷霧怪輪替（一般房與擴充房）。"""
    pack = _pending(["f1"])
    for seed in SEEDS:
        w = build_world(pack, seed, activities=activities)
        fogs = {fid for e in w.encounters.values() if e.concept_id == SA for fid in e.ref.get("fog_ids", [])}
        assert "f1" not in fogs
        if not activities:
            assert fogs == {"f2"}
        else:   # f2 又被洩答排除 → 沒有可用段落，該區沒有迷霧怪
            assert fogs == set()
            assert not [e for e in w.encounters.values() if e.zone == 2 and e.kind == "monster"]


@pytest.mark.parametrize("activities", [False, True], ids=["general", "expansion"])
def test_pending_fog_never_in_boss_rounds(activities):
    """§1.8：區域關主與最終關主的回合題不出 pending 段落；沒有可用段落就不抽 fog 題型。"""
    pack = _pending(["f1"])
    f1 = _sentences(pack, SA, "f1")
    w = build_world(pack, 0, activities=activities)
    for ids in ([SA], [c.concept_id for c in pack.concepts]):
        items = [x for x in _boss_fogs(pack, ids, exclude=w.excluded) if x[0] == SA]
        assert all(x[1] != f1 for x in items)
        if activities:
            assert items == []
        else:
            assert items


def test_all_pending_concept_has_no_fog_encounters():
    """§1.8：概念的段落全部 pending → 該區沒有迷霧怪，關主不抽 fog 題型，直接出迷霧題也不會選到。"""
    pack = _pending(["f1", "f2", "e1", "e2"])
    for seed in SEEDS[:20]:
        w = build_world(pack, seed)
        assert not [e for e in w.encounters.values() if e.zone == 2 and e.kind == "monster"]
    assert [x for x in _boss_fogs(pack, [SA]) if x[0] == SA] == []


def test_pending_ai_fog_not_drawn():
    """§1.8、SPEC-AI §1.1：AI 段落也照審核狀態；明確標 pending 的不出（未標者照現行輪流出）。"""
    pack = _pending([])
    seg = lambda fid, review: FogSegment(  # noqa: E731
        fog_id=fid, origin="ai", review=review, reason_choices=["甲", "乙", "丙"], correct_choice=1,
        sentences=[{"id": "s0", "text": f"{fid} 錯句", "is_error": True, "misconception": "m2"},
                   {"id": "s1", "text": "陽光直線前進。"}, {"id": "s2", "text": "地球會自轉。"}])
    pending, ok = seg("ai-solar-altitude-1", "pending"), seg("ai-solar-altitude-2", None)
    rng = random.Random(3)
    seen = set()
    for attempt in range(12):
        q, _ = make_question(pack, "fog", SA, {"fog_ids": ["f1", "f2"]}, attempt, rng, ai_fogs=[pending, ok])
        seen.add(q["sentences"][0]["text"])
    assert "ai-solar-altitude-1 錯句" not in seen
    assert "ai-solar-altitude-2 錯句" in seen
    items = _boss_fogs(pack, [SA], ai_fogs=[pending])
    assert items and all(x[1][0] != "ai-solar-altitude-1 錯句" for x in items)


def test_real_pack_worlds_and_boss_unchanged():
    """真實主題包全部 approved：擴充房的島、一般房與擴充房的關主題序列與改動前完全相同。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    def islands(strip_lab=False):
        h = hashlib.sha256()
        for s in list(range(200)) + [None]:
            pub = build_world(pack, s, activities=True).public()
            if strip_lab:
                pub["encounters"] = [{k: v for k, v in e.items() if k != "lab"} for e in pub["encounters"]]
            w = build_world(pack, s, activities=True)
            h.update(json.dumps([pub, [(e.encounter_id, e.ref) for e in w.encounters.values()]],
                                sort_keys=True, ensure_ascii=False).encode())
        return h.hexdigest()
    # 拿掉 EXP_WORLD.encounters[].lab 後與改動前完全相同：唯一差異是 protocol.md EXP_WORLD（技術主管補，W2）的 lab 旗標
    assert islands(strip_lab=True) == EXPANSION_FINGERPRINT
    assert islands() == EXPANSION_FINGERPRINT_LAB

    def boss(ex, strip_origin=False):
        rng, out, last = random.Random(7), [], None
        for r in range(150):
            cid, t = boss_round_type(pack, [c.concept_id for c in pack.concepts], r, last, rng, exclude=ex)
            last = t
            q, _ = boss_round_question(pack, cid, t, r, rng, offset=r % 3, exclude=ex)
            if strip_origin:
                q = {k: v for k, v in q.items() if k != "origin"}
            out.append((cid, t, q))
        return hashlib.sha256(json.dumps(out, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    ex = build_world(pack, 0, activities=True).excluded
    # 拿掉公開題目的 origin 後與改動前完全相同：唯一差異是 SPEC-AI §1.1 第 1 條要求的 origin 欄位
    assert boss(None, strip_origin=True) == BOSS_GENERAL_FINGERPRINT
    assert boss(ex, strip_origin=True) == BOSS_EXPANSION_FINGERPRINT
    assert boss(None) == BOSS_GENERAL_FINGERPRINT_ORIGIN
    assert boss(ex) == BOSS_EXPANSION_FINGERPRINT_ORIGIN


# ---------------------------------------------------------------------- 真實主題包的活動清單（擴充房開房依據）

def test_real_pack_activity_inventory(tmp_path):
    """真實包恰有一個活動 solar-altitude／p2／sa-p2-flagpole（solar_shadow v1）；
    Concept.activities 是串列、Pack.activities() 是方法，兩者一致；Hub.pack_supports_lab 認得它。"""
    from backend.config import Settings
    from backend.main import Hub
    pack = load_packs("content/packs")["jh-science-seasons"]
    inv = [(c.concept_id, a.point_id, a.item_id, a.model, a.model_version) for c in pack.concepts for a in c.activities]
    assert inv == [(SA, "p2", "sa-p2-flagpole", "solar_shadow", 1)]
    assert callable(pack.activities)
    assert [(c.concept_id, a.item_id) for c, a in pack.activities()] == [(SA, "sa-p2-flagpole")]
    assert all(isinstance(c.activities, list) for c in pack.concepts)
    assert [v.variant_id for v in pack.variants] == ["sa-p2-bamboo", "sa-p2-two-poles", "sa-p2-probe-mast"]
    assert [r.rubric_id for r in pack.rubrics] == ["shadow_comparison_v1"]
    hub = Hub(Settings(packs_dir="content/packs", db_path=str(tmp_path / "x.db")))
    assert hub.pack_supports_lab(pack) is True
    d = _dict()
    for k in ("format_version", "rubrics", "variants"):
        d.pop(k)
    for c in d["concepts"]:
        c.pop("activities", None)
    assert hub.pack_supports_lab(Pack.model_validate(d)) is False


# ---------------------------------------------------------------------- 迷霧題 key 帶 origin（SPEC-AI §1.1 第 1 條）

def test_fog_key_carries_origin():
    """SPEC-AI §1.1 第 1 條：make_question 的迷霧題 key 帶段落的 origin（pack／ai），lab-engine 不必再比對錯句推回。
    公開題目欄位不變（key 只留在 Server）。"""
    pack = _pending([])
    ai = FogSegment(fog_id="ai-solar-altitude-1", origin="ai", reason_choices=["甲", "乙", "丙"], correct_choice=1,
                    sentences=[{"id": "s0", "text": "AI 錯句", "is_error": True, "misconception": "m2"},
                               {"id": "s1", "text": "陽光直線前進。"}, {"id": "s2", "text": "地球會自轉。"}])
    rng = random.Random(5)
    q0, k0 = make_question(pack, "fog", SA, {"fog_ids": ["f1", "f2"]}, 0, rng, ai_fogs=[ai])
    q1, k1 = make_question(pack, "fog", SA, {"fog_ids": ["f1", "f2"]}, 1, rng, ai_fogs=[ai])
    assert k0["origin"] == "pack" and q0["sentences"][0]["text"] != "AI 錯句"
    assert k1["origin"] == "ai" and k1["wrong_text"] == "AI 錯句"
    # SPEC-AI §1.1 第 1 條（P0，技術主管 W2b 裁定）：公開題目也帶 origin，Client 顯示「AI 練習段落」
    assert set(q0) == set(q1) == {"type", "concept_id", "sentences", "reason_choices", "origin"}
    assert (q0["origin"], q1["origin"]) == ("pack", "ai")
    rng = random.Random(1)
    _, kb = boss_round_question(pack, SA, "fog", 0, rng)
    assert kb["origin"] == "pack"


# ---------------------------------------------------------------------- AC-AI-04、AC-AI-01（題目部分）

def test_ac_ai_04_pack_fog_origin_ai_rejected(tmp_path):
    """AC-AI-04：主題包 fog 段落寫 origin: "ai" → 載入失敗並指出段落 ID；伺服器不以這份主題包開房。"""
    from backend.config import Settings
    from backend.main import Hub
    from backend.packs.loader import PackError
    d = _dict()
    d["concepts"][0]["fog"][0]["origin"] = "ai"
    fog_id = d["concepts"][0]["fog"][0]["fog_id"]
    (tmp_path / "jh.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "jh.json" in str(exc.value) and "concepts[0].fog[0].origin" in str(exc.value)
    assert f"fog_id {fog_id!r}" in str(exc.value)
    with pytest.raises(PackError):
        Hub(Settings(packs_dir=str(tmp_path), db_path=str(tmp_path / "x.db")))


def test_ac_ai_01_monster_first_pack_retry_ai():
    """AC-AI-01（題目部分）：judge=ai、FakeAI 預設輸出、季節包、固定種子。同一隻迷霧怪第 1 次題目與 key 的
    origin 為 pack；重試抽到 AI 段落時為 ai。EXP_RESULT 與航海日誌由 lab-engine 驗。"""
    from backend.ai.fake import default_output
    from backend.game.expedition import ExpeditionGame
    pack = load_packs("content/packs")["jh-science-seasons"]
    g = ExpeditionGame(pack, "alice", judge="ai", rng=random.Random(7), clock=lambda: 0.0)
    g.add_player("alice")
    for req in [r for r in g.take_ai_requests() if r.kind == "generate_fog"]:
        g.on_ai_result(req.request_id, default_output("generate_fog", req.data))
    monster = next(e for e in g.world.encounters.values() if e.kind == "monster")
    ai = g.ai_fogs[monster.concept_id]
    assert ai and all(seg.origin == "ai" for seg in ai)
    rng = random.Random(7)
    q0, k0 = make_question(pack, "fog", monster.concept_id, monster.ref, 0, rng, ai_fogs=ai)
    q1, k1 = make_question(pack, "fog", monster.concept_id, monster.ref, 1, rng, ai_fogs=ai)
    assert (q0["origin"], k0["origin"]) == ("pack", "pack")
    assert (q1["origin"], k1["origin"]) == ("ai", "ai")
    assert [s["text"] for s in q1["sentences"]] == [s.text for s in ai[0].sentences]


# ---------------------------------------------------------------------- EXP_WORLD.encounters[].lab（specs/protocol.md EXP_WORLD，技術主管補，W2）

def test_world_public_lab_flag_only_on_hosting_villager():
    """擴充房掛活動的村民 public() 帶 lab: true（只有布林，不含 activity_id、題目或答案）；
    其他遭遇與一般房的遭遇都沒有 lab 鍵。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    for seed in SEEDS:
        w = build_world(pack, seed, activities=True)
        pub = {e["encounter_id"]: e for e in w.public()["encounters"]}
        flagged = {eid for eid, e in pub.items() if "lab" in e}
        assert flagged == set(w.activities) == {"z2-villager-1"}
        assert pub["z2-villager-1"]["lab"] is True
        text = json.dumps(w.public(), ensure_ascii=False)
        assert "activity_id" not in text and "sa-p2-flagpole" not in text
        general = build_world(pack, seed)
        assert all("lab" not in e for e in general.public()["encounters"])
