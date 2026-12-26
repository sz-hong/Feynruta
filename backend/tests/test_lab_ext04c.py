"""w4-rulings X-4、AC-EXT-04c（SPEC-EVENT §4、§6）：`peer_result_seen` 與遊戲層整合。

組員收到本組成員造成的共享變化（SPEC-EXP-LAB §2.5「觀摩者的線索」所指的燈火、開門；P0 揭曉畫面不顯示
隊友落點，這是 P0 唯一把隊友結果送到組員面前的時刻）時，對當下在線、在組內的其他成員各寫一筆
`peer_result_seen`（covers 本題）。鎖定之後的曝光不回頭改寫 assistance（SPEC-EVENT §4）。"""
from __future__ import annotations

from backend.tests.test_lab_kit import Box
from shared.protocol import ExpUseItemPayload


def test_ac_ext_04c_hint_peer_and_offline_reveal_integration():
    """AC-EXT-04c（SPEC-EVENT §6）：甲在 predicting 用提示卷後鎖定 → predicted.assistance = [hint]；
    乙鎖定後才收到隊友造成的結果（甲 P30 的共享變化，在預測關閉時發布）→ 乙 assistance = []，
    peer_result_seen 的 occurred_at 晚於乙的鎖定時刻；丙鎖定後斷線，揭曉發生在離線期間，10 秒後重連 →
    丙的 predicted 在揭曉時寫入，revealed 在重連時才寫、occurred_at 等於重連時刻。"""
    b = Box(("amy", "ben", "cal"))
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    for u in ("ben", "cal"):
        b.lab(u, "join", lab_id=lab_id)
    b.lab("amy", "start")
    b.clock.advance(1)
    b.p("amy").items["hint"] = 1
    b.run(b.g.handle("amy", "EXP_USE_ITEM", ExpUseItemPayload(item="hint")))
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.leave("amy")
    b.interact("amy", None)                                   # P24：個人續做實例
    assert b.noon("amy")["result"]["verdict"] == "ok"         # P30：共享變化暫緩（乙、丙仍 predicting）
    b.leave("amy")
    b.clock.advance(2)
    b.lab("ben", "predict", choice_id="inside", level=1)
    ben_locked_at = b.rec("ben")["locked_at"]
    b.clock.advance(2)
    b.lab("cal", "predict", choice_id="outside", level=1)     # 預測關閉：發布閘門放行甲的 +2
    assert b.g.labs[lab_id].phase == "operate"
    b.tick(0)
    seen = [e for e in b.events("peer_result_seen") if e["username"] == "ben"]
    assert seen and all(e["occurred_at"] > ben_locked_at for e in seen)
    assert all(e["covers_item_ids"] == [b.item] for e in seen)
    assert not [e for e in b.events("peer_result_seen") if e["username"] == "amy"]
    b.deliver(b.g.on_disconnect("cal"))
    b.clock.advance(1)
    if b.g.labs[lab_id].holder != "ben":
        b.lab("ben", "take", control_id="sun", rev=b.rev("ben"))
    b.noon("ben")
    b.tick(0)
    reveal_iso = b.g._iso()
    b.clock.advance(10)
    b.deliver(b.g.on_reconnect("cal"))
    reconnect_iso = b.g._iso()
    b.tick(0)
    pred = {e["username"]: e for e in b.events("predicted") if e["item_id"] == b.item}
    assert pred["amy"]["assistance"] == ["hint"]
    assert pred["ben"]["assistance"] == []
    assert pred["cal"]["settled_at"] == reveal_iso
    rev = {e["username"]: e for e in b.events("revealed")}
    assert rev["cal"]["occurred_at"] == reconnect_iso
    assert rev["ben"]["occurred_at"] == reveal_iso
