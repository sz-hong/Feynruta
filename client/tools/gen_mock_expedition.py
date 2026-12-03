"""產生瀏覽器預覽（?mock&mode=explore）用的探險島資料：client/web/js/mock_expedition.js。

用真正的 Server 程式（build_world、make_question、boss_question）產生，預覽看到的島與題目和實際遊戲一致。
每張地圖範本各產生一座島；預覽每次隨機挑一座（網址加 &map=twinlakes 可以指定）。
用法（在專案根目錄）：python -m client.tools.gen_mock_expedition
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from backend.game.expedition.game import KIND_QTYPE
from backend.game.expedition.questions import LINES, boss_question, make_question
from backend.game.expedition.world import MAPS, build_world
from backend.packs.loader import load_packs

ROOT = Path(__file__).resolve().parents[2]
PACK_ID = "jh-science-seasons"
MOCK_SEEDS = [i + len(MAPS) * 7 for i in range(len(MAPS))]     # 種子 mod 地圖數 = 第幾張地圖


def island(pack, seed: int, table: dict) -> dict:
    """一座島：島的配置，加上每個遭遇的對白與題目（題目放在共用的 questions 表，只存索引）。"""
    world = build_world(pack, seed)

    def qid(question: dict, key: dict) -> int:
        text = json.dumps({"question": question, "key": key}, ensure_ascii=False, sort_keys=True)
        return table.setdefault(text, len(table))

    encounters: dict[str, dict] = {}
    for e in world.encounters.values():
        rng = random.Random(f"{e.kind}/{e.concept_id}/{json.dumps(e.ref, sort_keys=True)}")   # 同樣的題目來源 → 同樣的題目
        if e.kind == "boss":
            name = world.zones[e.zone].boss_name if e.zone >= 0 else "守塔者"
            ids = e.ref.get("concept_ids") or [e.concept_id]
            rounds, last = [], None
            for r in range(8):
                qtype, q, key = boss_question(pack, ids, r, last, rng)
                last = qtype
                rounds.append(qid(q, key))
            encounters[e.encounter_id] = {"line": LINES["boss"].format(boss=name), "boss_name": name,
                                          "hp": e.ref.get("hp", 3), "rounds": rounds}
            continue
        if e.kind == "scholar":
            c = pack.concepts[0]
            q, key = make_question(pack, "talk", c.concept_id, {"point_id": c.points[0].point_id}, 0, rng,
                                   {"original": "夏天比較熱，是因為地球離太陽比較近。"})
            encounters[e.encounter_id] = {"line": LINES["scholar"], "attempts": [qid(q, key)]}
            continue
        attempts, name = [], ""
        for a in range(2):
            q, key = make_question(pack, KIND_QTYPE[e.kind], e.concept_id, e.ref, a, rng)
            name = name or q.get("point_name", "")
            attempts.append(qid(q, key))
        encounters[e.encounter_id] = {"line": LINES[e.kind].format(name=name), "attempts": attempts}
    return {"world": world.public(), "encounters": encounters}


def main() -> None:
    pack = load_packs(str(ROOT / "content" / "packs"))[PACK_ID]
    table: dict[str, int] = {}
    worlds = [island(pack, seed, table) for seed in MOCK_SEEDS]          # 每張地圖範本一座
    points = {c.concept_id: [{"point_id": pt.point_id, "name": pt.name, "content": pt.content} for pt in c.points]
              for c in pack.concepts}
    questions = [json.loads(t) for t, _ in sorted(table.items(), key=lambda kv: kv[1])]
    data = {"worlds": worlds, "questions": questions, "points": points}
    out = ROOT / "client" / "web" / "js" / "mock_expedition.js"
    out.write_text("/* 由 client/tools/gen_mock_expedition.py 產生，請勿手動修改。瀏覽器預覽（?mock）用的探險島與題目。 */\n"
                   "window.FEYN_MOCK_EXP = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB, {len(worlds)} islands, {len(questions)} questions)")


if __name__ == "__main__":
    main()
