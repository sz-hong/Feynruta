"""tools/loadtest.py 的命令列契約（SPEC-EXP-SYNC §11.4）。

§11.4：`--faults`（關閉故障注入用 `none`）；AC-SYNC-41：「同上並加 `--fake-ai saturate`」。FakeAI 只能在自架
Server 以環境變數設定（§11.4 第 2 點）：由本工具啟動 tools/loadserver.py 時帶成 FEYNRUTA_FAKE_AI；對外部
Server 只能警告。不連 Server：假連線、random 固定回 0（每個故障都會觸發）、sleep 不等。
"""
from __future__ import annotations

import asyncio

import pytest

from tools import loadtest


def _args(*argv: str):
    return loadtest.build_parser().parse_args(["--scenario", "lab", *argv])


# ------------------------------------------------------------------ 參數

def test_faults_defaults_to_all_and_accepts_none_only_otherwise():
    """§11.4：--faults，預設全開（§11.2 的五項），none 關閉。"""
    assert _args().faults == "all"
    assert _args("--faults", "none").faults == "none"
    with pytest.raises(SystemExit):
        _args("--faults", "some")


def test_fake_ai_flag_choices():
    """AC-SYNC-41：--fake-ai saturate。沒給 = 不指定（外部 Server 用它自己的設定）。"""
    assert _args().fake_ai is None
    assert _args("--fake-ai", "saturate").fake_ai == "saturate"
    assert _args("--fake-ai", "off").fake_ai == "off"
    with pytest.raises(SystemExit):
        _args("--fake-ai", "real")


def test_launched_server_gets_fake_ai_as_env():
    """§11.4 第 2 點：工具啟動 tools/loadserver.py 時，--fake-ai 以 FEYNRUTA_FAKE_AI 帶入；接縫旗標與權杖也帶入。"""
    a = _args("--launch-server", "--fake-ai", "saturate", "--seam-token", "s" * 20, "--stats-token", "t" * 20)
    env = loadtest.server_env(a, base={"PATH": "/bin"}, db_path="/tmp/x/feynruta.db")
    assert env["FEYNRUTA_FAKE_AI"] == "saturate"
    assert env["FEYNRUTA_LOADTEST_SEAM"] == "1"
    assert env["FEYNRUTA_LOADTEST_TOKEN"] == "s" * 20
    assert env["FEYNRUTA_STATS_TOKEN"] == "t" * 20
    assert env["FEYNRUTA_DB_PATH"] == "/tmp/x/feynruta.db"
    assert env["PATH"] == "/bin"
    off = loadtest.server_env(_args("--launch-server"), base={}, db_path="/tmp/y.db")
    assert off["FEYNRUTA_FAKE_AI"] == "off"                     # 沒給 → 關閉（AC-SYNC-40）


def test_launch_command_is_the_seam_launcher_with_product_flags():
    """啟動的是 tools.loadserver（不是 backend.main），用產品映像的 uvicorn 參數，埠取自 --server。"""
    cmd = loadtest.server_cmd(_args("--launch-server", "--server", "http://127.0.0.1:8123"))
    assert "tools.loadserver:app" in cmd and "--factory" in cmd
    assert cmd[cmd.index("--port") + 1] == "8123"
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"
    assert "--ws-max-size" in cmd and cmd[cmd.index("--ws-per-message-deflate") + 1] == "false"


def test_fake_ai_against_external_server_warns():
    """外部 Server：--fake-ai 套不上，要警告；沒給 --fake-ai 或由工具啟動時不警告。"""
    w = loadtest.fake_ai_warning(_args("--fake-ai", "saturate"))
    assert w and "saturate" in w and "FEYNRUTA_FAKE_AI" in w
    assert loadtest.fake_ai_warning(_args()) is None
    assert loadtest.fake_ai_warning(_args("--launch-server", "--fake-ai", "saturate")) is None


def test_main_lab_prints_the_warning_for_external_server(monkeypatch, capsys):
    a = _args("--fake-ai", "saturate", "--seam-token", "s" * 20, "--stats-token", "t" * 20)

    async def fake_run(args):
        return {"ai_mode": "off"}
    monkeypatch.setattr(loadtest, "run_lab", fake_run)
    asyncio.run(loadtest.main_lab(a))
    err = capsys.readouterr().err
    assert "WARNING" in err and "saturate" in err


# ------------------------------------------------------------------ --faults none

class FakeLabClient(loadtest.LabClient):
    """不連網：每個 EXP_LAB 都回 RESULT，帶著目前的 lab（sun 由自己持有，rev 遞增）。"""

    def __init__(self, name: str, st: loadtest.LabStats) -> None:
        super().__init__(name, st, None, "ws://unused", "pw")
        self.sent: list[dict] = []
        self.drops = 0
        self.rev = 0

    async def req(self, t, payload, kind=None, timeout=30):
        self.sent.append(payload)
        self.rev += 1
        lab = {"lab_id": "L", "phase": "operate",
               "controls": {"sun": {"holder": self.name, "rev": self.rev, "value_id": payload.get("value_id")}}}
        self.labs["L"] = lab
        return {"type": "RESULT", "payload": {"lab": lab, "duplicate": True}}

    async def drop(self, code: int = 1000) -> None:
        self.drops += 1
        self.expect_injected_close(code)


@pytest.fixture
def always_inject(monkeypatch):
    """random.random() 一律 0：每一個依機率的故障都會觸發；sleep 不等。"""
    monkeypatch.setattr(loadtest.random, "random", lambda: 0.0)

    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(loadtest.asyncio, "sleep", no_sleep)


def _operate(faults: str):
    st = loadtest.LabStats(faults=(faults == "all"))
    a, b = FakeLabClient("a", st), FakeLabClient("b", st)
    a.labs["L"] = {"lab_id": "L", "controls": {"sun": {"holder": "a", "rev": 0, "value_id": "dawn"}}}
    args = loadtest.build_parser().parse_args(["--scenario", "lab", "--faults", faults])
    room = loadtest.Room(0, [a, b, FakeLabClient("c", st), FakeLabClient("d", st)], st, args, seam=None)
    room.next_disconnect = 0                                        # 斷線重連已到期
    room._reconnect = lambda c, after: asyncio.sleep(0)

    async def wait_lab(c, lab_id, pred, timeout=40):
        return {"lab_id": "L", "controls": {"sun": {"holder": None, "rev": 1}}}
    room._wait_lab = wait_lab
    asyncio.run(room._operate(a, b, "L"))
    return st, a, b


def test_faults_none_injects_nothing_in_operate(always_inject):
    """--faults none：機率再高也不斷線、不送舊 rev、不換內容重送、不同內容重送；lab 照常跑到正午。"""
    st, a, b = _operate("none")
    assert st.injected == {}, st.injected
    assert a.drops == 0 and b.drops == 0
    sent = a.sent + b.sent
    assert sent, "lab still runs"
    assert sent[-1]["value_id"] == loadtest.NOON
    assert len({p["action_id"] for p in sent}) == len(sent)         # 沒有重送


def test_faults_all_still_injects_in_operate(always_inject):
    """對照：--faults all（預設）在同樣條件下會注入 §11.2 的故障。"""
    st, a, b = _operate("all")
    assert st.injected.get("disconnect_reconnect") == 1
    assert a.drops == 1
    assert any(k.startswith("stale_rev") for k in st.injected)
    assert any(k.startswith("dup_changed_payload") for k in st.injected)


def test_faults_none_disables_same_payload_resend(always_inject):
    for faults, resent in (("none", False), ("all", True)):
        st = loadtest.LabStats(faults=(faults == "all"))
        c = FakeLabClient("x", st)
        asyncio.run(c.lab("L", "observe"))
        assert (len(c.sent) == 2) is resent, (faults, c.sent)


def test_run_lab_sets_faults_on_stats_and_skips_kicks():
    """run_lab 由 --faults 決定 LabStats.faults，none 時不排全場踢除。"""
    assert loadtest.kicks_enabled(_args()) is True
    assert loadtest.kicks_enabled(_args("--faults", "none")) is False


def test_sure_wrong_share_makes_some_predicts_wrong_at_confidence_3():
    """W5v load (FR-EAI-07): boss picks need an unresolved first answer that is wrong at confidence 3
    (SPEC-EXP-LEARN §3.6; learning metrics `sure_wrong`). The traffic otherwise predicts at level 2 only, so the new
    path would not be measured. Only a formal first answer counts (is_first), and the pack has one lab item, so
    `--sure-wrong-share F` applies to a player's first predict only: that share goes wrong at level 3."""
    assert _args().sure_wrong_share == 0.0
    assert _args("--sure-wrong-share", "0.25").sure_wrong_share == 0.25
    seq = iter([0.1, 0.9])
    pick = lambda share: loadtest.predict_choice(share, rnd=lambda: next(seq), choice=lambda xs: xs[0])  # noqa: E731
    assert pick(0.25) == ("outside", 3)                 # PREDICT_WRONG of the shadow rubric, sure
    assert pick(0.25) == ("inside", 2)                  # otherwise as before: random choice, level 2
    assert loadtest.predict_choice(0.0, rnd=lambda: 0.0, choice=lambda xs: xs[1]) == ("outside", 2)
    assert loadtest.predict_choice(1.0, rnd=lambda: 0.0, choice=lambda xs: xs[0], first=False) == ("inside", 2)
    # a later independent ok predicted/answered/revised resolves it (director.build_director_view), so that player
    # keeps the misconception: always the wrong choice, and no variant (Room._evidence)
    assert loadtest.predict_choice(0.0, choice=lambda xs: xs[0], first=False, sure_wrong=True) == ("outside", 2)


def test_check_db_counts_boss_picks_by_reason(tmp_path):
    """Report how many boss picks with a reason occurred: suggested events with source boss, by reason_key."""
    import sqlite3
    db = tmp_path / "e.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE expedition_evidence (username TEXT, verb TEXT, confidence INTEGER, verdict TEXT, "
                "detail TEXT, attempt_id TEXT, session_id INTEGER, lab_id TEXT)")
    con.execute("CREATE TABLE exp_lab_actions (action TEXT, session_id INTEGER, username TEXT, lab_id TEXT)")
    con.execute("CREATE TABLE sessions (id INTEGER)")
    rows = [("a", "suggested", None, None, '{"source":"boss","reason_key":"boss.sure_wrong_new_item"}'),
            ("b", "suggested", None, None, '{"source":"boss","reason_key":"boss.sure_wrong_new_item"}'),
            ("a", "suggested", None, None, '{"source":"director","reason_key":"director.fallback"}'),
            ("a", "predicted", 3, "wrong", "{}"), ("b", "predicted", 2, "wrong", "{}")]
    con.executemany("INSERT INTO expedition_evidence (username, verb, confidence, verdict, detail) VALUES (?,?,?,?,?)", rows)
    con.commit(); con.close()
    out = loadtest.check_db(str(db), [])
    assert out["boss_picks"] == {"boss.sure_wrong_new_item": 2}
    assert out["boss_pick_users"] == 2
    assert out["predicted_wrong_conf3"] == 1
