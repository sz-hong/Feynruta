"""PM-3：虛構練習標示與審稿紀錄（docs/plans/w4-rulings.md §3 PM-3；docs/content-review/harbor-history.md）。

- 包層 `practice_notice {kind: fictional_practice, label: 虛構練習, text}`：Client 在進場、卡片與回顧顯示。
- 包內任何出處寫「虛構」即視為宣告虛構內容，必須帶這個標示。
- 帶標示的包要以 `status: reviewed` 載入，必須有 `review_record {reviewer, reviewed_on, scope}`。
- 未用時兩欄不序列化（季節包 pack_revision 不變）。"""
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
    assert pack.practice_notice is None and pack.review_record is None
    assert pack_revision(pack) == SEASONS_REVISION
    lab = default_registry().build(pack, "sa-p2-flagpole")
    assert "notice" not in lab.public_item(True) and "notice" not in lab.view("revealed", "a60")


def test_pm3_fictional_sources_require_notice(tmp_path):
    d = harbor()
    del d["practice_notice"]
    msg = load_err(tmp_path, d)
    assert "practice_notice" in msg and "虛構" in msg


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
