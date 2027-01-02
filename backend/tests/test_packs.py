"""interfaces §2.5；FR-PACK-1、FR-PACK-2。"""
import json
import random
import re

import pytest
from pydantic import ValidationError

from backend.game.expedition.questions import auto_quiz
from backend.game.expedition.world import build_world
from backend.game.fib import bluff_pool
from backend.game.judge import judge_talk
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


BUILTIN = load_packs("content/packs")
BANK = {k: p for k, p in BUILTIN.items() if k != "jh-science-seasons"}   # 課綱題庫（data-model §3.1）
bank = pytest.mark.parametrize("p", BANK.values(), ids=BANK.keys())


def test_bank_covers_levels_and_subjects():
    for prefix, count in {"jh-science-": 6, "jh-social-": 7, "sh-": 7}.items():
        assert sum(1 for k in BANK if k.startswith(prefix)) >= count
    ids = [c.concept_id for p in BUILTIN.values() for c in p.concepts]
    assert len(ids) == len(set(ids)), "概念代號不可重複"
    assert next(iter(BUILTIN)) == "jh-science-seasons", "已審核的主題包排第一，當選單預設"


@bank
def test_bank_pack_is_complete(p):
    assert "：" in p.title, "選單用「：」前的文字分組"
    assert len(p.concepts) == 4      # 一座島最多用 4 個概念
    for c in p.concepts:
        _check_concept_rules(c)
        assert c.primer and len(c.points) >= 4 and len(c.misconceptions) >= 3
        assert len(c.quiz) >= 3 and len(c.scenarios) >= 2 and c.causal_steps
        assert all(pt.hint for pt in c.points)
        for item in [*c.points, *c.misconceptions, *c.quiz, *c.scenarios]:
            assert item.source.startswith("108 課綱 ")
        for q in [*c.quiz, *c.scenarios]:
            assert q.explain and len(set(q.choices)) == len(q.choices)
        for s in [*(x.content for x in c.points), *(m.wrong for m in c.misconceptions)]:
            assert not s.endswith("。"), "會自動加句號做成是非題"


@bank
def test_bank_has_no_calculation(p):
    """題庫只收觀念題：不要求計算、不出現算式。"""
    for c in p.concepts:
        for q in [*c.quiz, *c.scenarios]:
            assert not re.search(r"計算|求出|是多少|等於多少|幾(公尺|公斤|公克|牛頓|焦耳|卡|安培|伏特|歐姆|莫耳)", q.prompt), q.prompt
            assert not re.search(r"\d\s*[×÷*/=]\s*\d", q.prompt + "".join(q.choices)), q.prompt


@bank
def test_bank_works_in_games(p):
    assert build_world(p)
    for c in p.concepts:
        assert len(auto_quiz(c)) >= 10
        wrong = [m.wrong for m in c.misconceptions]
        for pt in c.points:
            card = {"content": pt.content, "name": pt.name}
            assert judge_talk(pt.content, card, wrong)[0] == "ok", pt.content
            pool = bluff_pool(c, pt, random.Random(1))
            assert len(pool) >= 2 and pt.content not in pool
        for w in wrong:
            assert all(judge_talk(w, {"content": pt.content, "name": pt.name}, wrong)[0] != "ok" for pt in c.points), w


def test_bank_answers_cannot_be_guessed():
    """正解的位置平均分布，也不能靠「選最長的」猜中。"""
    quiz = [(q.choices, q.answer) for p in BANK.values() for c in p.concepts for q in [*c.quiz, *c.scenarios]]
    fog = [(f.reason_choices, f.correct_choice) for p in BANK.values() for c in p.concepts
           for f in c.fog if f.stage == "novice"]
    four = [a for ch, a in quiz if len(ch) == 4]
    assert all(0.18 < four.count(i) / len(four) < 0.32 for i in range(4))
    for items, limit in ((quiz, 0.4), (fog, 0.45)):
        longest = sum(all(len(ch[a]) > len(x) for i, x in enumerate(ch) if i != a) for ch, a in items)
        assert longest / len(items) < limit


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
