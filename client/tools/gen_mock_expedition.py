"""產生瀏覽器預覽（?mock&mode=explore）用的探險島資料：client/web/js/mock_expedition.js。

用真正的 Server 程式（build_world、make_question、boss_question）產生，預覽看到的島與題目和實際遊戲一致。
用法（在專案根目錄）：python -m client.tools.gen_mock_expedition
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from backend.game.expedition.game import KIND_QTYPE
from backend.game.expedition.questions import LINES, boss_question, make_question
from backend.game.expedition.world import build_world
from backend.packs.loader import load_packs

ROOT = Path(__file__).resolve().parents[2]
PACK_ID = "jh-science-seasons"


def main() -> None:
    pack = load_packs(str(ROOT / "content" / "packs"))[PACK_ID]
    world = build_world(pack)
    rng = random.Random(7)
    encounters: dict[str, dict] = {}
    for e in world.encounters.values():
        if e.kind == "boss":
            name = world.zones[e.zone].boss_name if e.zone >= 0 else "守塔者"
            ids = e.ref.get("concept_ids") or [e.concept_id]
            rounds, last = [], None
            for r in range(8):
                qtype, q, key = boss_question(pack, ids, r, last, rng)
                last = qtype
                rounds.append({"question": q, "key": key})
            encounters[e.encounter_id] = {"line": LINES["boss"].format(boss=name), "boss_name": name,
                                          "hp": e.ref.get("hp", 3), "rounds": rounds}
            continue
        if e.kind == "scholar":
            c = pack.concepts[0]
            q, key = make_question(pack, "talk", c.concept_id, {"point_id": c.points[0].point_id}, 0, rng,
                                   {"original": "夏天比較熱，是因為地球離太陽比較近。"})
            encounters[e.encounter_id] = {"line": LINES["scholar"], "attempts": [{"question": q, "key": key}]}
            continue
        attempts = []
        for a in range(2):
            q, key = make_question(pack, KIND_QTYPE[e.kind], e.concept_id, e.ref, a, rng)
            attempts.append({"question": q, "key": key})
        name = attempts[0]["question"].get("point_name", "")
        encounters[e.encounter_id] = {"line": LINES[e.kind].format(name=name), "attempts": attempts}
    points = {c.concept_id: [{"point_id": pt.point_id, "name": pt.name, "content": pt.content} for pt in c.points]
              for c in pack.concepts}
    data = {"world": world.public(), "encounters": encounters, "points": points}
    out = ROOT / "client" / "web" / "js" / "mock_expedition.js"
    out.write_text("/* 由 client/tools/gen_mock_expedition.py 產生，請勿手動修改。瀏覽器預覽（?mock）用的探險島與題目。 */\n"
                   "window.FEYN_MOCK_EXP = " + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB, {len(encounters)} encounters)")


if __name__ == "__main__":
    main()
