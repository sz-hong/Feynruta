"""共用 fixture：測試用主題包（依 data-model §3 的 JSON 格式建立）。"""
from __future__ import annotations

import copy
import json

import pytest


def _concept(cid: str, title: str, n_points: int) -> dict:
    points = [
        {
            "point_id": f"p{i}",
            "name": f"{title}重點{i}",
            "content": f"{title}的第 {i} 條重點內容",
            "source": "課本 p.1",
            "hint": f"{title}第 {i} 條的提示",
        }
        for i in range(1, n_points + 1)
    ]
    return {
        "concept_id": cid,
        "chapter_id": "ch1",
        "title": title,
        "primer": "短文",
        "points": points,
        "chain": [["p1", "p2"], ["p2", "p3"]],
        "acceptable": ["補充"],
        "misconceptions": [
            {"id": "m1", "wrong": "錯誤一", "correct": "正確一", "why": "原因一", "source": "p.2"},
            {"id": "m2", "wrong": "錯誤二", "correct": "正確二", "why": "原因二", "source": "p.3"},
        ],
        "fog": [
            {
                "fog_id": f"{cid}-f{k}",
                "stage": "novice",
                "sentences": [
                    {"id": "s1", "text": f"{title}迷霧對句一（{k}）", "is_error": False},
                    {"id": "s2", "text": f"{title}迷霧錯句（{k}）", "is_error": True, "misconception": "m1"},
                    {"id": "s3", "text": f"{title}迷霧對句二（{k}）", "is_error": False},
                ],
                "reason_choices": ["原因甲", "原因乙", "原因丙"],
                "correct_choice": 0,
            }
            for k in (1, 2)
        ],
        "interleave": [
            {"item_id": f"{cid}-i1", "prompt": "交錯題一"},
            {"item_id": f"{cid}-i2", "prompt": "交錯題二"},
        ],
    }


def make_pack_dict() -> dict:
    return {
        "pack_id": "test-pack",
        "title": "測試主題包",
        "status": "reviewed",
        "chapters": [{"chapter_id": "ch1", "title": "第一章", "order": 1}],
        "concepts": [
            _concept("c1", "概念一", 3),
            _concept("c2", "概念二", 4),
            _concept("c3", "概念三", 3),
        ],
    }


@pytest.fixture
def pack_dict() -> dict:
    return copy.deepcopy(make_pack_dict())


@pytest.fixture
def pack(pack_dict):
    from backend.packs.schema import Pack

    return Pack.model_validate(pack_dict)


@pytest.fixture
def packs(pack):
    return {pack.pack_id: pack}


@pytest.fixture
def packs_dir(tmp_path, pack_dict):
    d = tmp_path / "packs"
    d.mkdir()
    (d / f"{pack_dict['pack_id']}.json").write_text(json.dumps(pack_dict, ensure_ascii=False), encoding="utf-8")
    return d
