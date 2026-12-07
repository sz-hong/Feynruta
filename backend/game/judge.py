"""「用自己的話講」的自動判定：島嶼探險的講給村民聽與每日一橋，沒有 AI、或 AI 失敗時用（interfaces §11、§12）。

不再讓玩家看答案卡自評。依序檢查：
1. 太短或沒內容 → wrong。
2. 講成這個概念的常見迷思（和迷思比和重點更像）→ wrong。
3. 方向講反（越大↔越小、夏至↔冬至……換了奇數組；換偶數組等於整句反過來說，仍然是對的）→ wrong。
4. 數字和重點不一樣（重點有數字時）→ wrong。
5. 用字涵蓋重點內容與名稱的程度：夠多 ok、一部分 partial、太少 wrong。
"""
from __future__ import annotations

import difflib
import re
import unicodedata

from .fib import SWAPS

MIN_CHARS = 4
OK_SCORE = 0.6
PARTIAL_SCORE = 0.35
MISCONCEPTION_SIMILAR = 0.6
# 幾乎每句都會出現的字，不算「講到重點」
STOP = set("的了是在和與及或也就都而且所以因為因此這那個些一種會有被把對時候我你他們說")


def _norm(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch)[0] not in "ZPS")


def _chars(text: str) -> set[str]:
    return {ch for ch in _norm(text) if ch not in STOP}


def _numbers(text: str) -> set[str]:
    return {f"{float(n):g}" for n in re.findall(r"\d+(?:\.\d+)?", text)}


def _flips(text: str, truth: str) -> int:
    """重點裡的方向詞，學生講成相反詞的組數。"""
    n = 0
    for a, b in SWAPS:
        for x, y in ((a, b), (b, a)):
            if x in truth and y not in truth and y in text and x not in text:
                n += 1
    return n


FOLLOWUP_KEY_MIN = 2       # 反問（expedition §4.2）：至少要和答案卡共用幾組相連的兩個字，才算講到關鍵
FOLLOWUP_WRONG_MIN = 3     # 和某條迷思共用這麼多組、而且比和答案卡共用的多 → 講成迷思


def _bigrams(text: str) -> set[str]:
    t = _norm(text)
    return {t[i:i + 2] for i in range(len(t) - 1)} - {a + b for a in STOP for b in STOP}


def judge_followup(text: str, answer_card: dict, misconceptions: list[str]) -> tuple[str, str]:
    """村民反問的自動判定（比講給村民聽更嚴）：先照 judge_talk，再要求命中答案卡的關鍵詞、不能講成迷思。"""
    verdict, reason = judge_talk(text, answer_card, misconceptions)
    if verdict == "wrong":
        return verdict, reason
    tb = _bigrams(text)
    hit = len(tb & _bigrams(answer_card.get("content", "")))
    for wrong in misconceptions:
        w = len(tb & _bigrams(wrong))
        if w >= FOLLOWUP_WRONG_MIN and w > hit:
            return "wrong", "這比較像常見的誤解。"
    if hit < FOLLOWUP_KEY_MIN:
        return ("partial" if verdict == "ok" else "wrong"), "還沒講到答案卡的關鍵。"
    return verdict, reason


def coverage(text: str, name: str, content: str) -> float:
    """講到重點內容與名稱的程度（0–1）：內容的關鍵字佔六成、名稱佔四成。"""
    t, c, nm = _chars(text), _chars(content), _chars(name)
    cov = len(t & c) / len(c) if c else 0.0
    name_cov = len(t & nm) / len(nm) if nm else cov
    return 0.6 * cov + 0.4 * name_cov


def judge_talk(text: str, answer_card: dict, misconceptions: list[str]) -> tuple[str, str]:
    """回傳 (verdict, reason)。reason 是給玩家看的一句話。"""
    text = (text or "").strip()
    truth, name = answer_card.get("content", ""), answer_card.get("name", "")
    if len(_norm(text)) < MIN_CHARS:
        return "wrong", "說得太少了，村民還聽不懂。"
    t, tr = _norm(text), _norm(truth)
    to_truth = difflib.SequenceMatcher(None, t, tr).ratio()
    for wrong in misconceptions:
        w = _norm(wrong)
        if not w or t == tr:
            continue
        r = difflib.SequenceMatcher(None, t, w).ratio()
        if (w in t and tr not in t) or (r >= MISCONCEPTION_SIMILAR and r > to_truth):   # 比較像迷思、不像重點
            return "wrong", "這是常見的誤解。"
    if _flips(text, truth) % 2 == 1:
        return "wrong", "方向講反了。"
    nums_truth, nums_text = _numbers(truth), _numbers(text)
    if nums_truth and nums_text and not (nums_text & nums_truth):
        return "wrong", "數字不對。"
    score = coverage(text, name, truth)
    if score >= OK_SCORE:
        return "ok", "講到重點了。"
    if score >= PARTIAL_SCORE:
        return "partial", "講到一部分，還少了關鍵的地方。"
    return "wrong", "還沒講到這個重點。"
