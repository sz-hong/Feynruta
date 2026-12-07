"""吹牛大會補上學習（docs uxredesign C5、AC5；protocol FIB_ROUND.primer、FIB_RESULT.why_wrong）。

計分與 AI 船長的投票不變；primer、錯在哪、概念紀錄只是多帶的資訊。
"""
from __future__ import annotations


from backend.game.fib import primer_lines
from backend.tests.test_fib import FAKES, TEAMS_2, Fib



def test_primer_is_at_most_two_sentences():
    assert primer_lines("第一句。第二句！第三句？") == "第一句。第二句！"
    assert primer_lines("只有一句") == "只有一句"
    assert primer_lines("") == ""


def test_round_starts_with_the_concept_primer():
    d = Fib().d
    d["concepts"][0]["primer"] = "地軸是斜的。所以有四季。其他細節。"
    g = Fib(d=d)
    g.start()
    assert g.round()["primer"] == "地軸是斜的。所以有四季。"


def test_every_fake_says_what_is_wrong():
    g = Fib(teams=TEAMS_2)
    g.start()
    g.write("a1", "這其實是錯誤一的說法喔")                 # 像迷思 m1「錯誤一」
    g.write("b1")
    for u in ("a1", "b1"):
        g.vote(u, g.truth_id(u))
    res = g.result("a1")
    for o in res["options"]:
        if o["is_truth"]:
            assert o["why_wrong"] is None
        else:
            assert o["why_wrong"]
    near = next(o for o in res["options"] if "錯誤一" in o["text"])
    other = next(o for o in res["options"] if o["text"] == FAKES["b1"])
    assert near["why_wrong"] == "正確一（原因一）"
    assert other["why_wrong"].startswith("正確說法是：") and res["correction"]["content"] in other["why_wrong"]


def test_scores_are_unchanged_and_the_report_records_each_round():
    g = Fib(teams=TEAMS_2, rounds=2)
    g.start()
    g.play_round(lambda g, u: g.truth_id(u) if u == "a1" else g.fake_id(u, "a1"))
    g.play_round(lambda g, u: g.truth_id(u))
    assert g.score("a1")["truth_hits"] == 2 and g.score("a1")["fooled"] == 1
    rep = g.m.learning_report()
    assert rep["a1"]["xp"] == g.m.final_xp()["a1"] and rep["a1"]["concepts"] == []
    log_a, log_b = rep["a1"]["log"], rep["b1"]["log"]
    assert [v["verdict"] for v in log_a] == ["ok", "ok"] and [v["verdict"] for v in log_b] == ["wrong", "ok"]
    assert all(v["qtype"] == "fib" and v["concept_id"] == "c1" and v["point_id"] for v in log_a + log_b)
