"""港史練習包 `content/packs/dev/harbor-history.json`（specs/activity-system.md §3、AC-EXT-08a／08b 資料面；
docs/plans/w4-content.md §1.4、§1.5；w4-rulings PM-3：先標 pending，只在測試與開發島載入）。"""
from __future__ import annotations

import random
import shutil

import pytest

from backend.game.expedition.questions import BOSS_TYPES, make_question
from backend.game.expedition.world import build_world
from backend.packs.loader import load_packs
from backend.packs.registry import default_registry

DEV = "content/packs/dev"
SRC = "虛構港史練習資料，不作史實引用"


@pytest.fixture(scope="module")
def harbor():
    return load_packs(DEV)["harbor-history"]


def test_pm3_harbor_is_dev_only_and_pending(harbor):
    """PM-3：港史包只在開發目錄；正式目錄（content/packs）不載入它；包與迷霧段落都是 pending。"""
    assert list(load_packs("content/packs")) == ["jh-science-seasons"]
    assert harbor.status != "reviewed"
    assert all(f.review == "pending" for c in harbor.concepts for f in c.fog)


def test_08a_harbor_activity_shape(harbor):
    """AC-EXT-08a：一個概念、一題 evidence_cards；預測、翻卡、選卡、變式全是選項 ID（免打字）。"""
    acts = harbor.activities()
    assert [(c.concept_id, a.point_id, a.item_id, a.model, a.model_version) for c, a in acts] == \
           [("harbor-chronology", "p1", "hh-p1-harbor", "evidence_cards", 1)]
    lab = default_registry().build(harbor, "hh-p1-harbor")
    assert lab.control.control_id == "page" and lab.control.values == ("log_a", "log_b", "drawing_c")
    assert lab.grade_predict("a_first") == "ok"
    seen = frozenset()
    for v in lab.control.values[:-1]:
        assert not lab.reveals(v, seen)
        seen |= {v}
    assert lab.reveals(lab.control.values[-1], seen)
    assert lab.grade_evidence(["log_a", "log_b"]).verdict == "ok"
    assert lab.grade_evidence(["log_a", "log_b", "drawing_c"]).template_id == "ev_undated"
    assert lab.grade_variant("hh-p1-other-port", ["op_ship"]).verdict == "ok"
    assert lab.grade_variant("hh-p1-other-port", ["op_dock"]).verdict == "wrong"


def test_08a_every_card_and_key_has_source(harbor):
    """SPEC-ACT §3：每張卡、判準、更正、變式、迷思與重點都有出處，並註明虛構練習資料。"""
    (c, a), = harbor.activities()
    srcs = [card.source for card in a.parameters.cards] + [a.source]
    r = harbor.rubric(a.rubric_id)
    srcs += [r.predict.source] + [k.source for k in r.variants.values()] + [v.source for v in harbor.variants]
    srcs += [m.source for m in c.misconceptions] + [p.source for p in c.points] + [f.source for f in c.fog]
    srcs += [q.source for q in c.quiz] + [s.source for s in c.scenarios]
    assert srcs and all(s == SRC for s in srcs)
    assert "不作史實引用" in c.primer


def test_08a_variant_is_transfer(harbor):
    """遷移：另一港口、不同日期、相反順序（variant_kind 含 reverse）。"""
    v = harbor.variant("hh-p1-other-port")
    assert "reverse" in v.variant_kind and v.context_id != harbor.activity("hh-p1-harbor").context_id


def test_08b_two_packs_side_by_side(tmp_path, harbor):
    """AC-EXT-08b（資料面）：兩包同時載入；同名重點 p1、p2 各屬不同 (pack_id, concept_id)；題號、情境、成果不衝突；
    季節包內容不變。"""
    shutil.copy("content/packs/jh-science-seasons.json", tmp_path)
    shutil.copy(f"{DEV}/harbor-history.json", tmp_path)
    packs = load_packs(str(tmp_path))
    assert sorted(packs) == ["harbor-history", "jh-science-seasons"]
    seasons = packs["jh-science-seasons"]
    assert seasons.model_dump() == load_packs("content/packs")["jh-science-seasons"].model_dump()
    keys = {(pid, c.concept_id, p.point_id) for pid, pk in packs.items() for c in pk.concepts for p in c.points}
    assert ("harbor-history", "harbor-chronology", "p1") in keys and ("jh-science-seasons", "solar-altitude", "p1") in keys
    def ids(pk):
        out = set()
        for _, a in pk.activities():
            out |= {a.item_id, a.evidence.item_id, a.context_id, a.effect_id, a.npc_id}
        return out | {v.variant_id for v in pk.variants} | {r.rubric_id for r in pk.rubrics}
    assert not ids(seasons) & ids(packs["harbor-history"])


def test_harbor_general_room_works(harbor):
    """港史包在一般房也能建島與出關主題（迷霧段落 pending，不上島）。"""
    w = build_world(harbor, 3)
    assert w.public()["encounters"]
    for qtype in BOSS_TYPES:
        if qtype == "fog":
            with pytest.raises(ValueError):
                make_question(harbor, qtype, "harbor-chronology", {}, 0, random.Random(0))
            continue
        public, key = make_question(harbor, qtype, "harbor-chronology", {}, 0, random.Random(0))
        assert key["item_id"].startswith(f"{qtype}:harbor-chronology:")
        assert public["type"] == qtype
