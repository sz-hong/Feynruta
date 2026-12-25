"""AC-SYNC-06d on the real FlowServer, both W4 flag sides: bluff only, and naval only (with the old v0 database
of AC-FLOW-04). The naval → bluff → daily sequence is test_flow_ac_flow_04's main journey."""
from __future__ import annotations

import pytest

from backend.game import fib as fib_mod
from backend.tests import flow_acceptance as fa
from backend.tests.flow_w4 import SIDES
from backend.tests.test_flow_ac_flow_04 import AMY, LESSON, SIDE_IDS, _in_harbour, _leave, _old_database, _review, _step


@pytest.mark.parametrize("side", SIDE_IDS)
def test_bluff_only_pays_the_round_once_with_source_bluff(tmp_path, monkeypatch, side):
    real = fib_mod.FibGame.__init__

    def lesson_first(self, *a, **kw):                    # the lesson's point is round 1 (the rest stay random)
        real(self, *a, **kw)
        n = len(self.questions)
        point = self.pack.concept(LESSON[0]).point(LESSON[1])
        self.questions = [(LESSON[0], point)] + [q for q in self.questions if q[1].point_id != LESSON[1]][:n - 1]
    monkeypatch.setattr(fib_mod.FibGame, "__init__", lesson_first)
    fa.packs(tmp_path, monkeypatch, villagers=False)
    _old_database(str(tmp_path / f"bluff-{side}.db"))
    srv = fa.server(tmp_path, f"bluff-{side}", wall=fa.Wall(), **SIDES[side])
    try:
        (lid,), = srv.rows("SELECT id FROM lesson_book WHERE username = ?", AMY)
        amy = srv.user(AMY)
        _in_harbour(srv, amy)
        _fib_truth(srv, amy)                             # three rounds, amy picks the truth each time
        att, xp = _review(srv, lid)
        assert att == [(1, "d1", 1, "bluff")] and xp == 4, (att, xp)
        (key,), = srv.rows("SELECT source_key FROM lesson_attempts WHERE lesson_id = ?", lid)
        assert key.endswith(f":{AMY}:{LESSON[0]}:{LESSON[1]}")
        for path in ("/me/history", "/me/profile"):
            r = srv.get(AMY, path)
            assert r.status_code == 200 and "lesson_checks" not in r.text and "ago_s" not in r.text, path
    finally:
        srv.close()


def _fib_truth(srv, amy) -> None:
    """Bluff with AI captains; amy votes the truth (read from the server's room, the client cannot tell)."""
    m = amy.mark()
    amy.ok("CREATE_ROOM", {"mode": "fib", "pack_id": fa.SEASONS, "concept_ids": [LESSON[0]], "team_size": 2})
    amy.ok("START_GAME", {})
    for n in (1, 2, 3):
        _step(amy, "FIB_WRITE", m)
        amy.ok("FIB_WRITE", {"round": n, "text": "影子其實是月亮照出來的"})
        amy.wait(lambda f: f.get("type") == "FIB_OPTIONS" and f["payload"]["round"] == n, since=m)
        truth = next(o for o in srv.room_of(AMY).game.options if o["is_truth"])
        amy.ok("FIB_VOTE", {"round": n, "option_id": truth["option_id"]})
        res = amy.wait(lambda f: f.get("type") == "FIB_RESULT" and f["payload"]["round"] == n, since=m, timeout=15)
        assert res["payload"]["my_vote"] == res["payload"]["truth_option_id"]
    amy.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=m, timeout=15)
    _leave(srv, amy)
