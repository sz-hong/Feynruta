"""PM（PR #82）：變式的遷移卡邀請句 `invite`（SPEC-PACK §1.12）。

- 選填 `invite`（1–40 字純文字）＋ `invite_status`（approved／pending，預設 pending）＋ `invite_reviewer`。
- 只有 reviewed 包裡、approved 且有 reviewer 的邀請句會留下；pending 驗證後移除，不序列化、不改 pack_revision，
  **玩家拿不到**。
- 不得寫出該變式的正解選項文字；探針不得有邀請句。
- 遷移卡只用 reverse 變式（`sa-p2-two-poles` 只當練習，永不當遷移卡）；沒有核可邀請句時 `invite` 為空字串。"""
from __future__ import annotations

import json

import pytest

from backend.packs.loader import PackError, load_packs, pack_revision

SEASONS = "content/packs/jh-science-seasons.json"
SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"
BAMBOO = "換個地方量影子，哪一次最接近正午？"
TWO_POLES = "兩根桿子高度不同，能直接比較影長嗎？"


def raw() -> dict:
    return json.loads(open(SEASONS, encoding="utf-8").read())


def vidx(d, vid) -> int:
    return next(i for i, v in enumerate(d["variants"]) if v["variant_id"] == vid)


def load(tmp_path, d):
    (tmp_path / "s.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return load_packs(str(tmp_path))[d["pack_id"]]


def load_err(tmp_path, d) -> str:
    with pytest.raises(PackError) as exc:
        load(tmp_path, d)
    return str(exc.value)


def approve(d, *vids):
    for vid in vids:
        v = d["variants"][vidx(d, vid)]
        v["invite_status"], v["invite_reviewer"] = "approved", "測試審查者"
    return d


def test_pm_seasons_invites_are_pending_and_never_reach_players():
    d = raw()
    assert d["variants"][vidx(d, "sa-p2-bamboo")]["invite"] == BAMBOO
    assert d["variants"][vidx(d, "sa-p2-two-poles")]["invite"] == TWO_POLES
    assert all(v.get("invite_status", "pending") == "pending" for v in d["variants"])
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert all(v.invite is None for v in pack.variants)
    assert pack_revision(pack) == SEASONS_REVISION
    assert all("invite" not in v for v in pack.model_dump(mode="json")["variants"])
    assert [(t.variant_id, t.invite) for t in pack.transfer_contexts("solar-altitude", "p2")] == [("sa-p2-bamboo", "")]


def test_pm_approved_invite_kept_and_used_by_transfer_card(tmp_path):
    pack = load(tmp_path, approve(raw(), "sa-p2-bamboo", "sa-p2-two-poles"))
    assert pack.variant("sa-p2-bamboo").invite == BAMBOO
    assert pack.variant("sa-p2-two-poles").invite == TWO_POLES          # 練習用仍可帶邀請句
    out = pack.transfer_contexts("solar-altitude", "p2")
    assert [(t.variant_id, t.invite) for t in out] == [("sa-p2-bamboo", BAMBOO)]   # two-poles（control）永不當遷移卡
    assert pack_revision(pack) != SEASONS_REVISION


def test_pm_test_pack_has_approved_invite():
    pack = load_packs("content/packs/test")["dev-compose-test"]
    (t,) = pack.transfer_contexts("lamp", "p1")
    assert t.variant_id == "lamp-p1-other-night" and t.invite


def test_pm_control_variant_never_a_transfer_card(tmp_path):
    d = approve(raw(), "sa-p2-two-poles")
    out = load(tmp_path, d).transfer_contexts("solar-altitude", "p2", seen={"sa-p2-bamboo"})
    assert out == []


BAD = {
    "answer_text": (lambda v: v.__setitem__("invite", "0.9 公尺那次最接近正午嗎？"), "sa-p2-bamboo", "answer"),
    "placeholder": (lambda v: v.__setitem__("invite", "換個{地方}量影子"), "sa-p2-bamboo", "plain"),
    "too_long": (lambda v: v.__setitem__("invite", "換" * 41), "sa-p2-bamboo", "40"),
    "approved_no_reviewer": (lambda v: v.__setitem__("invite_status", "approved"), "sa-p2-bamboo", "invite_reviewer"),
    "status_without_invite": (lambda v: (v.pop("invite"), v.__setitem__("invite_status", "pending")),
                              "sa-p2-bamboo", "invite"),
    "probe": (lambda v: v.__setitem__("invite", "換個港口看看？"), "sa-p2-probe-mast", "probe"),
    "bad_status": (lambda v: v.__setitem__("invite_status", "maybe"), "sa-p2-bamboo", "invite_status"),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_pm_invite_rejected_with_path(tmp_path, name):
    fn, vid, words = BAD[name]
    d = raw()
    i = vidx(d, vid)
    fn(d["variants"][i])
    msg = load_err(tmp_path, d)
    assert f"variants[{i}]" in msg and words in msg, msg


def test_pm_approved_invite_needs_reviewed_pack(tmp_path):
    d = approve(raw(), "sa-p2-bamboo")
    d["status"] = "pending"
    msg = load_err(tmp_path, d)
    assert "invite_status" in msg and "reviewed" in msg


def test_pm_pending_invite_still_validated(tmp_path):
    d = raw()
    d["variants"][vidx(d, "sa-p2-bamboo")]["invite"] = "0.9 公尺那次嗎？"
    assert "answer" in load_err(tmp_path, d)
