"""interfaces §2.5；FR-PACK-1、FR-PACK-2。"""
import json

import pytest
from pydantic import ValidationError

from backend.packs.loader import PackError, load_packs
from backend.packs.schema import Pack


def _check_concept_rules(c):
    assert 3 <= len(c.points) <= 6
    assert len(c.interleave) >= 2
    ids = {p.point_id for p in c.points}
    for seg in c.chain:
        for pid in seg:
            assert pid in ids
    novice = [f for f in c.fog if f.stage == "novice"]
    assert len(novice) >= 2
    for f in novice:
        assert sum(1 for s in f.sentences if s.is_error) == 1
        assert 0 <= f.correct_choice < len(f.reason_choices)


def test_builtin_pack_loads():
    packs = load_packs("content/packs")
    assert "jh-science-seasons" in packs
    p = packs["jh-science-seasons"]
    assert isinstance(p, Pack)
    assert len(p.concepts) == 3
    for c in p.concepts:
        _check_concept_rules(c)
        assert all(pt.hint for pt in c.points), "每個重點需有提示（燈塔）"
        assert len(c.misconceptions) >= 2


def test_test_pack_valid(pack):
    assert len(pack.concepts) == 3


def test_load_from_dir(packs_dir):
    packs = load_packs(str(packs_dir))
    assert set(packs) == {"test-pack"}


def _mutations():
    def few_points(d): d["concepts"][0]["points"] = d["concepts"][0]["points"][:2]
    def many_points(d):
        pts = d["concepts"][0]["points"]
        d["concepts"][0]["points"] = pts + [dict(pts[0], point_id=f"x{i}") for i in range(4)]
    def one_interleave(d): d["concepts"][0]["interleave"] = d["concepts"][0]["interleave"][:1]
    def fog_no_error(d):
        for s in d["concepts"][0]["fog"][0]["sentences"]:
            s["is_error"] = False
    def fog_two_errors(d):
        for s in d["concepts"][0]["fog"][0]["sentences"][:2]:
            s["is_error"] = True
    def chain_unknown(d): d["concepts"][0]["chain"] = [["p1", "zz"]]
    def bad_choice(d): d["concepts"][0]["fog"][0]["correct_choice"] = 3
    def missing_title(d): del d["title"]
    return [few_points, many_points, one_interleave, fog_no_error, fog_two_errors, chain_unknown,
            bad_choice, missing_title]


@pytest.mark.parametrize("mutate", _mutations(), ids=lambda f: f.__name__)
def test_schema_rejects(pack_dict, mutate):
    mutate(pack_dict)
    with pytest.raises(ValidationError):
        Pack.model_validate(pack_dict)


@pytest.mark.parametrize("mutate", _mutations(), ids=lambda f: f.__name__)
def test_loader_raises_pack_error(tmp_path, pack_dict, mutate):
    mutate(pack_dict)
    (tmp_path / "bad.json").write_text(json.dumps(pack_dict, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError):
        load_packs(str(tmp_path))


def test_loader_raises_on_broken_json(tmp_path):
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(PackError):
        load_packs(str(tmp_path))
