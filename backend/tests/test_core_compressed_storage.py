"""G01 W3perf2 R-2：exp_lab_actions.result_json 與 session_results.report_json 存 zlib 壓縮的 BLOB（SYNC §2.1、§2.3）。

新列是 BLOB、比 JSON 文字小；讀回的內容與寫入前相同（重送的 RESULT 編碼後逐位元組相同）；
本規則之前的 TEXT 舊列照樣讀得到；退版用的 decompress_rows 把 BLOB 改回同內容的 TEXT。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from backend.store import db as dbmod
from backend.store.db import Database

main = pytest.importorskip("backend.main")

RESULT = {"lab": {"lab_id": "lab_1", "phase": "operate", "members": [{"user": "amy", "status": "locked"}]},
          "private": {"stage": "locked", "item": {"prompt": "正午時，影子的尖端會在哪裡？" * 20,
                                                   "choices": [{"choice_id": c, "text": "晨線" + c} for c in "abc"]}}}
REPORT = {"mode": "expedition", "stars": 2, "xp": 5, "expedition": {"lines": ["影子變短了"] * 30}, "visit_id": "v_1"}
ENDED = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "c.db"))
    await d.init()
    yield d
    await d.close()


def raw(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


async def _record(db, action_id="a1", result=RESULT):
    async with db.transaction() as tx:
        tx.record_lab_action(7, "amy", action_id, "lab_1", "predict", "h" * 64, result)


async def test_lab_action_result_is_stored_compressed_and_reads_back_identically(db):
    await _record(db)
    (kind, size), = raw(db.path, "SELECT typeof(result_json), length(result_json) FROM exp_lab_actions")
    text = json.dumps(RESULT, ensure_ascii=False, separators=(",", ":"))
    assert kind == "blob" and size < len(text.encode("utf-8")) / 2
    got = await db.get_lab_action(7, "amy", "a1")
    assert got["result"] == RESULT
    assert main.encode(main.result(9, got["result"])) == main.encode(main.result(9, RESULT))   # 重送的 RESULT 逐位元組相同


async def test_an_uncompressed_row_from_before_the_change_still_reads(db):
    text = json.dumps(RESULT, ensure_ascii=False, separators=(",", ":"))
    await db._run(lambda c: c.execute(
        "INSERT INTO exp_lab_actions VALUES (7,'amy','old','lab_1','predict',?,?,1.0)", ("h" * 64, text)))
    assert (await db.get_lab_action(7, "amy", "old"))["result"] == RESULT


async def test_the_8kb_limit_is_on_the_uncompressed_json(db):
    big = {"private": {"text": "x" * (dbmod.RESULT_MAX_BYTES + 1)}}          # 壓縮後很小，仍然超過
    with pytest.raises(ValueError):
        await _record(db, "big", big)


async def test_report_is_stored_compressed_and_old_text_rows_still_read(db):
    async with db.transaction() as tx:
        tx.save_session_result(7, "amy", "expedition", REPORT, 2, 5, ENDED, visit_id="v_1")
    await db.save_session_result(8, "amy", "naval", {"mode": "naval", "stars": 1}, 1, 3, ENDED)
    await db._run(lambda c: c.execute(
        "INSERT INTO session_results (session_id, username, mode, report_json, stars, xp, ended_at) "
        "VALUES (6,'amy','daily',?,0,0,'2026-11-30T00:00:00+00:00')", (json.dumps({"mode": "daily"}),)))
    kinds = raw(db.path, "SELECT session_id, typeof(report_json) FROM session_results ORDER BY session_id")
    assert kinds == [(6, "text"), (7, "blob"), (8, "blob")]
    got = {r["session_id"]: r for r in await db.reports("amy")}
    assert {k: v for k, v in got[7].items() if k not in ("session_id", "ended_at")} == REPORT
    assert got[8]["mode"] == "naval" and got[6]["mode"] == "daily"


async def test_decompress_rows_rewrites_blobs_as_the_same_text_for_a_rollback(db):
    await _record(db)
    async with db.transaction() as tx:
        tx.save_session_result(7, "amy", "expedition", REPORT, 2, 5, ENDED, visit_id="v_1")
    await db.close()
    assert dbmod.decompress_rows(db.path) == {"exp_lab_actions": 1, "session_results": 1}
    assert dbmod.decompress_rows(db.path) == {"exp_lab_actions": 0, "session_results": 0}   # 可重跑
    (kind, text), = raw(db.path, "SELECT typeof(result_json), result_json FROM exp_lab_actions")
    assert kind == "text" and json.loads(text) == RESULT                     # 舊版 json.loads 讀得懂
    (kind, text), = raw(db.path, "SELECT typeof(report_json), report_json FROM session_results")
    assert kind == "text" and json.loads(text) == REPORT
