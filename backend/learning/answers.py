"""圖書塔的作答統計（expedition §9.2）。"""

SKILLS = ("talk", "fog", "chain", "quiz", "scenario", "peer")
VERDICT_SCORE = {"ok": 1.0, "partial": 0.5}


def add_score(totals: dict, key, correct: float, answered: int = 1) -> None:
    row = totals.setdefault(key, {"answered": 0, "correct": 0.0})
    row["answered"] += answered
    row["correct"] += correct


def answer_summary(answers: list[dict]) -> dict:
    """統計整趟作答，舊報告也能用相同規則統計保留下來的日誌。"""
    concepts, skills = {}, {}
    for answer in answers:
        qtype = answer.get("qtype")
        if qtype in ("retell", "followup"):
            continue
        score = VERDICT_SCORE.get(answer.get("verdict"), 0.0)
        if qtype in SKILLS:
            add_score(skills, qtype, score)
        if answer.get("concept_id"):
            add_score(concepts, answer["concept_id"], score)
    return {"concepts": concepts, "skills": skills}
