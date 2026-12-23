"""PM-3：虛構練習標示與審稿紀錄（docs/plans/w4-rulings.md §3 PM-3；docs/content-review/harbor-history.md）。

- 包層明確宣告 `fictional: true`（技術主管 I-9：不從出處文字猜）。宣告後一定有
  `practice_notice {kind: fictional_practice, label: 虛構練習, text}`：沒寫就補預設文字；Client 在進場、卡片與回顧顯示。
- 沒有 `fictional: true` 不得寫 `practice_notice`。
- 宣告虛構的包要以 `status: reviewed` 載入，必須有 `review_record {reviewer, reviewed_on, scope}`。
- 未用時各欄不序列化（季節包 pack_revision 不變）。"""
from __future__ import annotations

import json

import pytest

from backend.packs.loader import PackError, load_packs, pack_revision
from backend.packs.registry import default_registry

SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"
HARBOR = "content/packs/dev/harbor-history.json"


def harbor() -> dict:
    return json.loads(open(HARBOR, encoding="utf-8").read())


def load_err(tmp_path, d) -> str:
    (tmp_path / "h.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    return str(exc.value)


def test_pm3_harbor_carries_notice():
    pack = load_packs("content/packs/dev")["harbor-history"]
    assert pack.fictional is True
    n = pack.practice_notice
    assert (n.kind, n.label) == ("fictional_practice", "虛構練習") and "不作史實引用" in n.text
    assert pack.review_record is None and pack.status == "pending"


def test_pm3_notice_reaches_entry_cards_and_review():
    """進場（public_item）、卡片（view 各階段）與回顧（revealed／closed view）都帶標示。"""
    pack = load_packs("content/packs/dev")["harbor-history"]
    lab = default_registry().build(pack, "hh-p1-harbor")
    want = {"label": "虛構練習", "text": pack.practice_notice.text}
    assert lab.public_item(False)["notice"] == want and lab.public_item(True)["notice"] == want
    for phase in ("forming", "predict", "operate", "revealed", "closed"):
        assert lab.view(phase)["notice"] == want


def test_pm3_seasons_unchanged():
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack.fictional is False and pack.practice_notice is None and pack.review_record is None
    assert pack_revision(pack) == SEASONS_REVISION
    assert "fictional" not in json.dumps(pack.model_dump(mode="json"))
    lab = default_registry().build(pack, "sa-p2-flagpole")
    assert "notice" not in lab.public_item(True) and "notice" not in lab.view("revealed", "a60")


def test_i9_fictional_flag_fills_default_notice(tmp_path):
    """I-9：fictional: true 沒寫標示時補預設的虛構練習標示。"""
    d = harbor()
    del d["practice_notice"]
    (tmp_path / "h.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    n = load_packs(str(tmp_path))["harbor-history"].practice_notice
    assert (n.kind, n.label) == ("fictional_practice", "虛構練習") and "虛構" in n.text


def test_i9_notice_without_flag_rejected(tmp_path):
    """I-9：沒有 fictional: true 不得寫 practice_notice。"""
    d = harbor()
    del d["fictional"]
    msg = load_err(tmp_path, d)
    assert "fictional" in msg and "practice_notice" in msg


def test_i9_no_substring_detection(tmp_path):
    """I-9：不再從出處文字猜。出處寫「虛構」但沒宣告 fictional 的包照常載入、沒有標示。"""
    d = harbor()
    del d["fictional"], d["practice_notice"]
    (tmp_path / "h.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    pack = load_packs(str(tmp_path))["harbor-history"]
    assert pack.fictional is False and pack.practice_notice is None


def test_i9_fictional_must_be_boolean(tmp_path):
    d = harbor()
    d["fictional"] = "yes"
    assert "fictional" in load_err(tmp_path, d)


def test_pm3_reviewed_needs_record(tmp_path):
    d = harbor()
    d["status"] = "reviewed"
    msg = load_err(tmp_path, d)
    assert "review_record" in msg
    d["review_record"] = {"reviewer": "歷史科審稿人", "reviewed_on": "2026-12-20", "scope": "卡片、答案與理由、虛構段落標示"}
    (tmp_path / "h.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    pack = load_packs(str(tmp_path))["harbor-history"]
    assert pack.status == "reviewed" and pack.review_record.reviewer == "歷史科審稿人"


@pytest.mark.parametrize("mutate, where", [
    (lambda d: d["practice_notice"].update(label="練習"), "practice_notice.label"),
    (lambda d: d["practice_notice"].update(kind="fiction"), "practice_notice.kind"),
    (lambda d: d["practice_notice"].update(text=""), "practice_notice.text"),
    (lambda d: d.update(status="reviewed", review_record={"reviewer": "", "reviewed_on": "2026-12-20", "scope": "全部"}),
     "review_record.reviewer"),
    (lambda d: d.update(status="reviewed", review_record={"reviewer": "甲", "reviewed_on": "20261220", "scope": "全部"}),
     "review_record.reviewed_on"),
])
def test_pm3_field_validation(tmp_path, mutate, where):
    d = harbor()
    mutate(d)
    assert where in load_err(tmp_path, d)
