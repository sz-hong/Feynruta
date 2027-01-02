"""G08 組句判準（docs/plans/w5-g08-contract.md §A.4、§G.2；SPEC-PACK §1.13）與精英迷霧怪（§C）。

- 重點可選填 `compose {goal, evidence[{evidence_id, text, source, distractor_reason?}], answers[[…]…],
  examples {ok, wrong}, status, reviewer?}`。
- 只有 `status: approved`（有 reviewer、包為 reviewed）才算有等價判準；pending 驗證後視為不存在（同 PM-8），
  不序列化，季節包 pack_revision 不變。
- `Pack.compose_for(concept_id, point_id)` 是 lab-engine 與免打字檢查共用的唯一閘門。
- 判定：任一 answers → ok；選對全部證據、沒選干擾卡但順序不在 answers → partial；其餘 wrong。
- 迷霧段落 `elite: true` 追問上限 2，未標 1。"""
from __future__ import annotations

import copy
import json

import pytest

from backend.packs.loader import PackError, load_packs, pack_revision
from backend.packs.schema import Compose

TEST_DIR = "content/packs/test"
TEST_FILE = "content/packs/test/compose-test.json"
SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"


def raw() -> dict:
    return json.loads(open(TEST_FILE, encoding="utf-8").read())


def compose_of(d) -> dict:
    return d["concepts"][0]["points"][0]["compose"]


def load_err(tmp_path, d) -> str:
    (tmp_path / "t.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    return str(exc.value)


def load_ok(tmp_path, d):
    (tmp_path / "t.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return load_packs(str(tmp_path))[d["pack_id"]]


# ------------------------------------------------------------------ 測試包與閘門

def test_g2_test_pack_has_approved_compose():
    pack = load_packs(TEST_DIR)["dev-compose-test"]
    cp = pack.compose_for("lamp", "p1")
    assert isinstance(cp, Compose) and cp.status == "approved"
    assert cp.slots == 4 and len(cp.answers) == 2
    assert {e.evidence_id for e in cp.distractors()} == {"bell"}
    assert pack.compose_for("lamp", "p2") is None
    assert pack.compose_for("lamp", "nope") is None and pack.compose_for("nope", "p1") is None


def test_g2_test_pack_not_loaded_by_default_loaders():
    assert "dev-compose-test" not in load_packs("content/packs")
    assert "dev-compose-test" not in load_packs("content/packs/dev")


@pytest.mark.parametrize("answer,verdict", [
    (["oil", "wick", "fire", "shutter"], "ok"),
    (["wick", "oil", "fire", "shutter"], "ok"),          # 等價順序
    (["fire", "oil", "wick", "shutter"], "partial"),     # 證據選對、順序錯
    (["oil", "wick", "fire", "bell"], "wrong"),          # 含干擾卡
    (["oil", "wick", "fire"], "wrong"),                  # 張數不對
    (["oil", "oil", "fire", "shutter"], "wrong"),
    ("oil", "wrong"), (None, "wrong"), ([1, 2, 3, 4], "wrong"),
])
def test_g2_grade(answer, verdict):
    cp = load_packs(TEST_DIR)["dev-compose-test"].compose_for("lamp", "p1")
    assert cp.grade(answer) == verdict


def test_g2_examples_agree_with_grade():
    cp = load_packs(TEST_DIR)["dev-compose-test"].compose_for("lamp", "p1")
    assert all(cp.grade(x) == "ok" for x in cp.examples.ok)
    assert all(cp.grade(x) != "ok" for x in cp.examples.wrong)


def test_g2_pending_compose_absent_and_revision_unchanged(tmp_path):
    d = raw()
    compose_of(d)["status"] = "pending"
    del compose_of(d)["reviewer"]
    pack = load_ok(tmp_path, d)
    assert pack.compose_for("lamp", "p1") is None
    assert all("compose" not in pt for pt in pack.model_dump(mode="json")["concepts"][0]["points"])
    d2 = raw()
    del d2["concepts"][0]["points"][0]["compose"]
    assert pack_revision(pack) == pack_revision(load_ok(tmp_path, d2))


def test_g2_seasons_revision_unchanged_and_no_approved_compose():
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack_revision(pack) == SEASONS_REVISION
    assert all(pack.compose_for(c.concept_id, p.point_id) is None for c in pack.concepts for p in c.points)


# ------------------------------------------------------------------ 嚴格驗證

def _mut(fn):
    d = raw()
    fn(compose_of(d))
    return d


BAD = {
    "unknown_id": (lambda c: c["answers"][0].__setitem__(0, "ghost"), "answers[0][0]", "unknown evidence_id"),
    "distractor_in_answer": (lambda c: c["answers"][1].__setitem__(3, "bell"), "answers[1]", "distractor"),
    "unequal_length": (lambda c: c["answers"][1].pop(), "answers[1]", "same length"),
    "duplicate_answer": (lambda c: c["answers"].append(list(c["answers"][0])), "answers[2]", "duplicate"),
    "repeat_in_answer": (lambda c: c["answers"][0].__setitem__(1, "oil"), "answers[0]", "more than once"),
    "missing_source": (lambda c: c["evidence"][2].__setitem__("source", ""), "evidence", "source"),
    "no_source_key": (lambda c: c["evidence"][2].pop("source"), "evidence", "source"),
    "dup_evidence": (lambda c: c["evidence"][1].__setitem__("evidence_id", "oil"), "evidence", "duplicate"),
    "no_distractor": (lambda c: (c["evidence"].pop(), c["examples"]["wrong"].pop()), "evidence", "distractor"),
    "unused_card": (lambda c: c["evidence"].append({"evidence_id": "spare", "text": "擦亮玻璃", "source": "x"}),
                    "evidence", "spare"),
    "ok_example_not_answer": (lambda c: c["examples"]["ok"].append(["fire", "oil", "wick", "shutter"]),
                              "examples.ok[1]", "not one of the answers"),
    "wrong_example_is_answer": (lambda c: c["examples"]["wrong"].append(["wick", "oil", "fire", "shutter"]),
                                "examples.wrong[2]", "is one of the answers"),
    "wrong_example_unknown": (lambda c: c["examples"]["wrong"].append(["oil", "zzz", "fire", "shutter"]),
                              "examples.wrong[2]", "unknown evidence_id"),
    "approved_without_reviewer": (lambda c: c.pop("reviewer"), "reviewer", "reviewer"),
    "placeholder_text": (lambda c: c["evidence"][0].__setitem__("text", "加 {油}"), "evidence[0].text", "plain"),
    "bad_status": (lambda c: c.__setitem__("status", "maybe"), "status", ""),
    "extra_key": (lambda c: c.__setitem__("hint", "x"), "hint", ""),
    "no_answers": (lambda c: c.__setitem__("answers", []), "answers", ""),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_g2_compose_rejected_with_path(tmp_path, name):
    fn, path, words = BAD[name]
    msg = load_err(tmp_path, _mut(fn))
    assert f"concepts[0].points[0].compose.{path}" in msg, msg
    assert words in msg, msg


def test_g2_approved_compose_needs_reviewed_pack(tmp_path):
    d = raw()
    d["status"] = "pending"
    msg = load_err(tmp_path, d)
    assert "concepts[0].points[0].compose.status" in msg and "reviewed" in msg


def test_g2_pending_compose_still_validated(tmp_path):
    """pending 也要先通過驗證才當作不存在（同 PM-8）。"""
    d = _mut(lambda c: (c.__setitem__("status", "pending"), c["answers"][0].__setitem__(0, "ghost")))
    assert "unknown evidence_id" in load_err(tmp_path, d)


# ------------------------------------------------------------------ 精英迷霧怪（§C）

def test_c_elite_followup_limit():
    pack = load_packs(TEST_DIR)["dev-compose-test"]
    assert pack.fog_followup_limit("lamp", "f1") == 2
    assert pack.fog_followup_limit("lamp", "f2") == 1
    seasons = load_packs("content/packs")["jh-science-seasons"]
    assert all(seasons.fog_followup_limit(c.concept_id, f.fog_id) == 1 for c in seasons.concepts for f in c.fog)
    with pytest.raises(KeyError):
        pack.fog_followup_limit("lamp", "nope")


def test_c_elite_must_be_boolean(tmp_path):
    d = raw()
    d["concepts"][0]["fog"][0]["elite"] = "yes"
    assert "elite" in load_err(tmp_path, d)


def test_compose_is_deep_copy_safe():
    """Compose 物件不可被呼叫端改到（frozen）。"""
    cp = load_packs(TEST_DIR)["dev-compose-test"].compose_for("lamp", "p1")
    with pytest.raises(Exception):
        cp.status = "pending"
    assert copy.deepcopy(cp) == cp
