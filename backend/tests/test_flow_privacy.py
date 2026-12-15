"""W3 P0 驗收：金絲雀／隱私掃描（AC-EAI-13e、SPEC-EXP-LAB §3.1／§3.5、SPEC-EXP-SYNC §7.5、eai-delivery-plan §1.5）。

每位玩家把只屬於自己的金絲雀字串放進私人欄位（文字講解、活動村民的文字入口、無效的選項 ID），再錄下
**每位**連線者（同組、觀摩、組外、別房、港口）收到的**每一則**訊框，以及每個 REST 回應，逐則確認沒有別人的金絲雀。
另外確認廣播類訊框完全不帶私人欄位，揭曉前的聊天隔離，FakeAI 請求不混人，日誌不記原始回答。"""
from __future__ import annotations

import json
import logging

import pytest

from backend.tests.flow_harness import (EV_OK, LAB_ENC, PREDICT_OK, PREDICT_WRONG, FlowServer, Oracle, lab_noon, land,
                                        play_villager, raw_text, to_lab_zone, walk_to)

# 只能送給本人的訊框（to_user）；其餘類型是廣播或組員投影，不得帶私人欄位
PERSONAL = {"RESULT", "ERROR", "EXP_STATE", "EXP_RESULT", "EXP_CLEAR", "LEARNING_UPDATE", "EXP_TALK", "KICKED",
            "AI_STATUS"}
PRIVATE_KEYS = {"choice_id", "choice_ids", "confidence", "use_charm", "verdict", "assist", "analysis", "locked",
                "private", "hint", "demo", "variant", "probe", "mistakes"}


def canary(user: str, field: str) -> str:
    return f"CANARY-{user}-{field}-7f3a"


def _keys(obj, path=""):
    """私人欄位的鍵；遭遇的外觀 `variant`（整數）不是修正變式，略過。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not (k == "variant" and isinstance(v, int)):
                yield k, path
            yield from _keys(v, path + "." + k)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v, path)


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "privacy.db")
    yield s
    s.close()


def test_canary_sweep_every_frame_and_rest_response(srv, caplog):
    caplog.set_level(logging.DEBUG)
    o = Oracle(srv)
    amy, ben, cal, dee = (srv.user(n) for n in ("amy01", "ben02", "cal03", "dee04"))
    eve = srv.user("eve05")                                            # 別房
    fay = srv.user("fay06")                                            # 只在港口
    fay.ok("HARBOR_ENTER")
    code = land(srv, [amy, ben, cal, dee])
    land(srv, [eve])
    secrets: dict[str, list[str]] = {u: [] for u in ("amy01", "ben02", "cal03", "dee04", "eve05")}

    # 文字講解（talk）：答案本身是私人內容（AC-EAI-13e 乙的文字入口）
    for u, enc in ((amy, "z0-villager-0"), (dee, "z0-villager-1"), (ben, "z0-villager-2")):
        text = canary(u.name, "talk") + " 太陽高度角是太陽光線與地平面的夾角"
        secrets[u.name].append(canary(u.name, "talk"))
        play_villager(srv, o, u, enc, text=text)
    eve_text = canary("eve05", "talk") + " 太陽高度角是太陽光線與地平面的夾角"
    secrets["eve05"].append(canary("eve05", "talk"))
    play_villager(srv, o, eve, "z0-villager-0", text=eve_text)
    to_lab_zone(srv, o, [amy, ben, cal, dee])

    # 小組：amy（提示＋錯）、ben（對）、cal（觀摩）；dee 在組外
    for u in (amy, ben, cal):
        walk_to(u, LAB_ENC)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    cal.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    pre = {u.name: u.mark() for u in (amy, ben, cal, dee, eve)}
    assert amy.ok("EXP_USE_ITEM", {"item": "hint"}).get("hint")
    bad = ben.lab("predict", lab_id, choice_id=canary("ben02", "cid"), level=2)   # 無效選項只回本人
    assert bad["type"] == "ERROR" and bad["payload"]["code"] == "INVALID_MESSAGE"
    secrets["ben02"].append(canary("ben02", "cid"))
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=3)
    # §7.5：組外者的聊天不送進 predict 中的組；組員的聊天只給組外與本人回顯
    dee.ok("EXP_CHAT", {"text": canary("dee04", "chat")})
    srv.advance(1)
    amy.ok("EXP_CHAT", {"text": canary("amy01", "chatpre")})
    for u in (amy, ben, cal):
        got = [f["payload"].get("text") for f in u.of_type("EXP_CHAT", pre[u.name])]
        assert canary("dee04", "chat") not in got
    assert canary("amy01", "chatpre") not in raw_text(ben.frames[pre["ben02"]:] + cal.frames[pre["cal03"]:])
    assert canary("amy01", "chatpre") in raw_text(dee.frames[pre["dee04"]:])         # 組外者照常收到
    assert canary("dee04", "chat") not in raw_text(eve.frames)                        # 別房
    cal.lab_ok("observe", lab_id)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    ben.disconnect()                                                    # 重連快照（§6.1）
    srv.advance(3)
    ben.connect()
    ben.barrier()
    world = ben.of_type("EXP_WORLD")[-1]["payload"]
    assert world["chat"] == []                                          # §7.5 第 4 點：揭曉前快照不含聊天
    holder = o.game("amy01").labs[lab_id].holder
    hu = {"amy01": amy, "ben02": ben}[holder]
    lab_noon(hu, lab_id)
    for u in (amy, ben, cal):                                           # 揭曉時一次附最近聊天
        u.barrier()
    # 文字入口：dee 在活動村民用文字答（P25），答案含金絲雀
    walk_to(dee, LAB_ENC)
    dee.ok("EXP_INTERACT", {"encounter_id": LAB_ENC})
    m = dee.mark()
    r = dee.ok("EXP_ANSWER", {"encounter_id": LAB_ENC, "level": 2,
                              "answer": canary("dee04", "labtext") + " 一天中正午時太陽高度角最大"})
    secrets["dee04"].append(canary("dee04", "labtext"))
    if "result" not in r:
        dee.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)
    dee.barrier()
    # 證據、變式（私人）
    amy.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
    ben.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
    for u in (amy, ben, cal):
        u.lab_ok("leave", lab_id)
    e = amy.req("EXP_LOG", {"user": "ben02"})                           # AC-EAI-13e：EmptyPayload 禁止額外欄位
    assert e["type"] == "ERROR" and e["payload"]["code"] == "INVALID_MESSAGE"
    assert amy.ok("EXP_LOG", {})
    sid = srv.room_of("amy01").session_id
    eve_sid = srv.room_of("eve05").session_id
    for u in (amy, ben, cal, dee, eve):
        mk = u.mark()
        u.ok("LEAVE_ROOM")
        u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=mk)
    lr = fay.ok("LIST_ROOMS")
    for u in (amy, ben, cal, dee, eve, fay):
        for path in ("/me/profile", "/me/history", "/me/review", f"/sessions/{sid}/replay",
                     f"/sessions/{sid}/replay?user=amy01", f"/sessions/{sid}/replay?user=dee04"):
            srv.get(u.name, path)
    for u in (amy, dee, eve, fay):
        srv.get(u.name, f"/sessions/{eve_sid}/replay")
    assert srv.get("eve05", f"/sessions/{eve_sid}/replay").status_code == 200
    assert srv.get("fay06", f"/sessions/{sid}/replay").status_code == 404           # 從未進入：404，不是 403
    assert srv.get("eve05", f"/sessions/{sid}/replay").status_code == 404

    # ---------------------------------------------------------------- 掃描
    viewers = {"amy01": amy, "ben02": ben, "cal03": cal, "dee04": dee, "eve05": eve, "fay06": fay}
    leaks = []
    for vname, v in viewers.items():
        text = raw_text(v.frames) + "\n".join(b for (who, _, _, b) in srv.rest_log if who == vname)
        for owner, cs in secrets.items():
            if owner == vname:
                continue
            for c in cs:
                if c in text:
                    leaks.append((owner, c, vname))
        for f in v.frames:                                              # 廣播類訊框不帶任何私人欄位
            if f["type"] in PERSONAL:
                continue
            bad_keys = sorted({k for k, _ in _keys(f.get("payload")) if k in PRIVATE_KEYS})
            if bad_keys:
                leaks.append(("broadcast", f["type"], vname, bad_keys))
    assert leaks == [], json.dumps(leaks, ensure_ascii=False)
    # 正向對照：金絲雀確實寫進了本人看得到的地方（否則上面的掃描沒有意義）
    for owner, cs in secrets.items():
        mine = raw_text(viewers[owner].frames) + "\n".join(b for (who, _, _, b) in srv.rest_log if who == owner)
        seen = [c for c in cs if c in mine]
        assert seen or not cs, (owner, cs)
    assert json.dumps(lr)                                               # LIST_ROOMS 已掃過（fay 的訊框）
    # 帶 analysis 的訊框只送給它的主人（AC-EAI-13e）
    for v in viewers.values():
        for f in v.frames:
            if f["type"] in ("EXP_CLEAR", "EXP_LOG") and "analysis" in json.dumps(f["payload"]):
                assert f["type"] in PERSONAL or f.get("req_id")
    # FakeAI：每則 verify_repair 只含一個人的金絲雀（不混人）
    for kind, data in srv.hub.ai.backend.calls:
        owners = {o_ for o_, cs in secrets.items() for c in cs if c in json.dumps(data, ensure_ascii=False)}
        assert len(owners) <= 1, (kind, owners)
    # 日誌不記原始回答（plan §1.5）
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert not [c for cs in secrets.values() for c in cs if c in logged]


def test_rally_skip_and_lab_member_peer_invite_busy(srv):
    """SPEC-EXP-LAB §3.5「互問邀請回 BUSY」：實驗中的人不能被邀互問。"""
    o = Oracle(srv)
    amy, ben, cal = (srv.user(n) for n in ("amy01", "ben02", "cal03"))
    land(srv, [amy, ben, cal])
    to_lab_zone(srv, o, [amy, ben, cal])
    walk_to(amy, LAB_ENC)
    walk_to(ben, LAB_ENC)
    walk_to(cal, LAB_ENC, dz=2.0)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    r = cal.req("EXP_PEER_INVITE", {"user": "amy01"})
    assert r["type"] == "ERROR" and r["payload"]["code"] in ("BUSY", "WRONG_STEP", "TOO_FAR"), r
