"""W4 步驟 3：lab-engine 只透過 `registry.build` 得到的 ActivityLab 認識活動（docs/plans/w4-content.md §1.3）。

測試模型 `_PageLab` 沿用日影的投影與判準，但換掉控制項：control_id 是 page、起點 a15、
揭曉要「轉到 a60 且這一輪看過 a30」（`reveals(value, seen)`）。lab-engine 若仍寫死 sun／早晨／正午，
這裡的行為就會不同。AC-EXT-05（模型抽象的前置）；日影本身的 AC-LAB／AC-SYNC 測試不變。
"""
from __future__ import annotations

from backend.game.expedition import solar
from backend.packs.registry import ControlInfo, ModelSpec, Registry
from shared.protocol import ErrorCode

from .test_lab_kit import Box


class _PageLab(solar.Lab):
    @property
    def control(self) -> ControlInfo:
        return ControlInfo("page", self.model.path, "a15", "a60")

    def initial_value(self) -> str:
        return "a15"

    def reveals(self, value_id: str, seen: frozenset = frozenset()) -> bool:
        return value_id == "a60" and "a30" in seen


def _registry() -> Registry:
    reg = Registry()
    reg.register(ModelSpec(**{**solar.SPEC.__dict__, "build": lambda pack, item: _PageLab.from_pack(pack, item)}))
    reg.freeze()
    return reg


def _box(users=("alice",)) -> Box:
    return Box(users=users, registry=_registry())


def _move(b: Box, user: str, value: str, cid: str = "page"):
    return b.lab(user, "move", control_id=cid, value_id=value, rev=b.rev(user))


def _to_operate(b: Box, user="alice"):
    b.interact(user)
    b.lab(user, "predict", choice_id="inside", level=2)
    assert b.g.labs[b.lab_id(user)].phase == "operate"


def test_ac_ext05_model_control_comes_from_activity_lab():
    """AC-EXT-05 前置：EXP_LAB.lab.controls 的鍵與起點取自 ActivityLab.control／initial_value。"""
    b = _box()
    _to_operate(b)
    pub = b.g._lab_public(b.g.labs[b.lab_id("alice")])
    assert list(pub["controls"]) == ["page"]
    assert pub["controls"]["page"]["value_id"] == "a15"


def test_ac_ext05_reveal_uses_reveals_with_seen_values():
    """AC-EXT-05 前置：揭曉由 reveals(value, seen) 決定；seen 是這一輪 operate 轉過的值。"""
    b = _box()
    _to_operate(b)
    _move(b, "alice", "a45")
    _move(b, "alice", "a60")
    assert b.g.labs[b.lab_id("alice")].phase == "operate"          # 沒看過 a30，不揭曉
    _move(b, "alice", "a30")
    _move(b, "alice", "a60")
    assert b.g.labs[b.lab_id("alice")].phase == "revealed"
    assert [e["control_id"] for e in b.events("manipulated")] == ["page"] * 4


def test_ac_ext05_wrong_control_and_stale_rev_name_the_model_control():
    """AC-EXT-05 前置：別的控制項的 move 被拒；STALE_REVISION 的 detail 帶模型的 control_id。"""
    b = _box()
    _to_operate(b)
    e = b.err(_move, b, "alice", "a45", "sun")
    assert e.code == ErrorCode.INVALID_MESSAGE
    e = b.err(b.lab, "alice", "move", control_id="page", value_id="a45", rev=99)
    assert e.code == ErrorCode.STALE_REVISION and e.detail["control_id"] == "page"


def test_ac_ext05_solar_projection_unchanged_without_view():
    """日影（P0）的 EXP_LAB.lab 不帶 view，仍是 shadows／observations（protocol LabView 白名單不收日影投影）。"""
    b = Box()
    _to_operate(b)
    pub = b.g._lab_public(b.g.labs[b.lab_id("alice")])
    assert "view" not in pub and pub["shadows"] and list(pub["controls"]) == ["sun"]


def test_ac_ext05_evidence_cards_view_goes_into_lab_view_whitelist():
    """G02 史料卡模型（dev 包 harbor-history）經 lab-engine：卡片投影進 EXP_LAB.lab.view（model、cards、seen），
    通過 protocol 的 LabView 白名單；控制項是 page。"""
    from pathlib import Path

    from backend.packs.loader import load_packs
    from shared.protocol import server_message
    root = Path(__file__).resolve().parents[2]
    pack = load_packs(str(root / "content" / "packs" / "dev"))["harbor-history"]
    b = Box(("amy",), pack=pack)
    pub = b.interact("amy", "solo_lab")["lab"]
    assert list(pub["controls"]) == ["page"]
    assert pub["view"]["model"] == "evidence_cards" and pub["view"]["cards"]
    assert "cards" not in pub
    server_message("EXP_LAB", {"lab": pub})


def test_ac_ext05_initial_card_counts_as_seen_when_operate_starts():
    """史料卡：operate 開始時顯示的起始卡算已看過（view 也把目前這張當翻過）；翻完其餘兩張即揭曉。"""
    from pathlib import Path

    from backend.packs.loader import load_packs
    root = Path(__file__).resolve().parents[2]
    pack = load_packs(str(root / "content" / "packs" / "dev"))["harbor-history"]
    b = Box(("amy",), pack=pack)
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="a_first", level=1)
    for v in ("log_b", "drawing_c"):
        b.lab("amy", "move", control_id="page", value_id=v, rev=b.rev("amy"))
    assert b.g.labs[b.lab_id("amy")].phase == "revealed"
