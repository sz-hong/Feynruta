"""FlowServer's map-seed patch (flow_harness: world.new_seed → fixed sequence) is undone whatever order servers close in.

A fixture with several servers that closed oldest-first left the newer server's sequence installed, which leaked into
later tests (test_lab_villagers). Tests own this harness; no spec clause — the property is: after every FlowServer is
closed, game.new_seed is the production function again, and while some are open the newest open one's sequence is used.
"""
import itertools

import pytest

from backend.game.expedition import game as game_mod
from backend.tests.flow_harness import FlowServer

ORDERS = list(itertools.permutations(range(3)))


@pytest.mark.parametrize("order", ORDERS, ids=["-".join(map(str, o)) for o in ORDERS])
def test_seed_patch_restored_in_any_close_order(tmp_path, order):
    orig = game_mod.new_seed
    srvs = [FlowServer(tmp_path / f"s{i}.db", map_seed=1000 * (i + 1)) for i in range(3)]
    open_ = list(range(3))
    try:
        for i in order:
            srvs[i].close()
            open_.remove(i)
            if open_:
                assert game_mod.new_seed is srvs[max(open_)]._new_seed, (order, i)   # newest still-open server
            else:
                assert game_mod.new_seed is orig, order
    finally:
        for i in open_:
            srvs[i].close()
        game_mod.new_seed = orig


def test_close_twice_is_harmless(tmp_path):
    orig = game_mod.new_seed
    a = FlowServer(tmp_path / "a.db")
    b = FlowServer(tmp_path / "b.db")
    a.close()
    a.close()
    assert game_mod.new_seed is b._new_seed
    b.close()
    assert game_mod.new_seed is orig


def test_failed_construction_keeps_open_servers_patch(tmp_path):
    orig = game_mod.new_seed
    a = FlowServer(tmp_path / "a.db")
    try:
        with pytest.raises(Exception):
            FlowServer(tmp_path / "bad.db", no_such_setting=1)
        assert game_mod.new_seed is a._new_seed
    finally:
        a.close()
    assert game_mod.new_seed is orig
