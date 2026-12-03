"""主題包 JSON 格式（specs/data-model.md §3）。"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Chapter(_Model):
    chapter_id: str
    title: str
    order: int = 1


class Point(_Model):
    point_id: str
    name: str
    content: str
    source: str = ""
    hint: str = ""


class Misconception(_Model):
    id: str
    wrong: str
    correct: str
    why: str
    source: str = ""


class FogSentence(_Model):
    id: str
    text: str
    is_error: bool = False
    misconception: Optional[str] = None


class FogSegment(_Model):
    fog_id: str
    stage: str = "novice"
    sentences: list[FogSentence] = Field(min_length=3, max_length=4)
    reason_choices: list[str] = Field(default_factory=list)
    correct_choice: Optional[int] = None

    @model_validator(mode="after")
    def _check(self):
        errors = [s for s in self.sentences if s.is_error]
        if self.stage == "novice":
            if len(errors) != 1:
                raise ValueError(f"fog {self.fog_id}: novice segment must have exactly 1 error sentence")
            if not self.reason_choices or self.correct_choice is None:
                raise ValueError(f"fog {self.fog_id}: novice segment needs reason_choices and correct_choice")
        if self.correct_choice is not None and not (0 <= self.correct_choice < len(self.reason_choices)):
            raise ValueError(f"fog {self.fog_id}: correct_choice out of range")
        if len(errors) > 2:
            raise ValueError(f"fog {self.fog_id}: at most 2 error sentences")
        return self


class QuizItem(_Model):
    """奇花：是非題或選擇題（specs/expedition.md §12）。"""
    quiz_id: str
    prompt: str
    choices: list[str] = Field(min_length=2, max_length=4)
    answer: int
    explain: str = ""
    source: str = ""

    @model_validator(mode="after")
    def _check(self):
        if not 0 <= self.answer < len(self.choices):
            raise ValueError(f"quiz {self.quiz_id}: answer out of range")
        return self


class Scenario(_Model):
    """寶箱：新情境的應用題（specs/expedition.md §12）。"""
    scenario_id: str
    prompt: str
    choices: list[str] = Field(min_length=2, max_length=4)
    answer: int
    explain: str = ""
    source: str = ""

    @model_validator(mode="after")
    def _check(self):
        if not 0 <= self.answer < len(self.choices):
            raise ValueError(f"scenario {self.scenario_id}: answer out of range")
        return self


class InterleaveItem(_Model):
    item_id: str
    prompt: str


class Concept(_Model):
    concept_id: str
    chapter_id: str
    title: str
    primer: str = ""
    points: list[Point] = Field(min_length=3, max_length=6)
    chain: list[tuple[str, str]] = Field(default_factory=list)
    acceptable: list[str] = Field(default_factory=list)
    misconceptions: list[Misconception] = Field(default_factory=list)
    fog: list[FogSegment] = Field(min_length=1)
    interleave: list[InterleaveItem] = Field(min_length=2)
    # 島嶼探險（選填；沒有時由程式自動產生，specs/expedition.md §12）
    causal_steps: list[list[str]] = Field(default_factory=list)      # 遺跡（因果鏈）：每組是正確順序的 3–5 句
    quiz: list[QuizItem] = Field(default_factory=list)
    scenarios: list[Scenario] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self):
        ids = {p.point_id for p in self.points}
        if len(ids) != len(self.points):
            raise ValueError(f"concept {self.concept_id}: duplicate point ids")
        for a, b in self.chain:
            if a not in ids or b not in ids:
                raise ValueError(f"concept {self.concept_id}: chain refers to unknown point")
        for steps in self.causal_steps:
            if not 3 <= len(steps) <= 5 or len(set(steps)) != len(steps):
                raise ValueError(f"concept {self.concept_id}: causal_steps need 3-5 distinct steps")
        return self

    def point(self, point_id: str) -> Point:
        for p in self.points:
            if p.point_id == point_id:
                return p
        raise KeyError(point_id)


class Pack(_Model):
    pack_id: str
    title: str
    status: str = "reviewed"
    chapters: list[Chapter] = Field(default_factory=list)
    concepts: list[Concept] = Field(min_length=1)

    def concept(self, concept_id: str) -> Concept:
        for c in self.concepts:
            if c.concept_id == concept_id:
                return c
        raise KeyError(concept_id)
