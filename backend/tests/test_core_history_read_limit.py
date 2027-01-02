"""G01：讀個人歷程的 GET（/me/profile、/me/history、/me/review、/sessions/{id}/replay）每位玩家各自限次。

依帳號、不依 IP（同一班共用一個 IP）；每個路由各自一個桶；設定鍵 history_reads_per_min（0 = 不限，正式啟動 30）；
超過回與其他限次相同的 429 {code: RATE_LIMITED, message}；時間走注入的時鐘。"""
from __future__ import annotations

import pytest

from backend.config import PRODUCTION_LIMITS, Settings, get_settings
from backend.tests.flow_harness import FlowServer

ROUTES = ["/me/profile", "/me/history", "/me/review"]


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**kw):
        s = FlowServer(tmp_path / f"hr{len(made)}.db", **kw)
        made.append(s)
        return s
    yield build
    for s in reversed(made):                 # 後建的先關：FlowServer.close 還原的是建它之前的 new_seed
        s.close()


def test_setting_defaults(monkeypatch):
    monkeypatch.delenv("FEYNRUTA_HISTORY_READS_PER_MIN", raising=False)
    assert Settings().history_reads_per_min == 0
    assert PRODUCTION_LIMITS["history_reads_per_min"] == 30 and get_settings().history_reads_per_min == 30
    monkeypatch.setenv("FEYNRUTA_HISTORY_READS_PER_MIN", "12")
    assert get_settings().history_reads_per_min == 12


@pytest.mark.parametrize("route", ROUTES)
def test_per_user_limit_with_the_usual_429(make, route):
    srv = make(history_reads_per_min=3)
    srv.user("amy01", connect=False)
    srv.user("ben01", connect=False)
    for _ in range(3):
        assert srv.get("amy01", route).status_code == 200
    r = srv.get("amy01", route)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED" and "retry after" in r.json()["message"]
    assert srv.get("ben01", route).status_code == 200                  # 同一 IP 的另一位玩家不受影響
    other = next(x for x in ROUTES if x != route)
    assert srv.get("amy01", other).status_code == 200                 # 每個路由各自一個桶
    srv.advance(20)                                                    # 每 20 秒補 1 次（注入的時鐘）
    assert srv.get("amy01", route).status_code == 200
    assert srv.get("amy01", route).status_code == 429


def test_replay_is_limited_too(make):
    srv = make(history_reads_per_min=1)
    srv.user("amy01", connect=False)
    assert srv.get("amy01", "/sessions/1/replay").status_code == 404     # 先算一次（沒有這個場次）
    r = srv.get("amy01", "/sessions/1/replay")
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"


def test_unauthenticated_is_still_401_and_costs_nothing(make):
    srv = make(history_reads_per_min=1)
    srv.user("amy01", connect=False)
    assert srv.get("amy01", "/me/profile", token="nope").status_code == 401
    assert srv.get("amy01", "/me/profile").status_code == 200


def test_off_by_default_in_tests(make):
    srv = make()
    srv.user("amy01", connect=False)
    assert all(srv.get("amy01", "/me/profile").status_code == 200 for _ in range(40))
