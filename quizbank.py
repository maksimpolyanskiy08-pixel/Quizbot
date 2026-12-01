"""
Загрузка банка вопросов (data/questions.json) и вспомогательные функции.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

EGO_LETTERS = "абвгде"


@dataclass(frozen=True)
class Question:
    id: str
    num: int
    topic_no: int
    topic: str
    text: str
    options: tuple[tuple[str, str], ...]  # (буква, текст)
    answer: str                            # какая буква (в исходной нумерации) верна

    @property
    def answer_text(self) -> str:
        return dict(self.options).get(self.answer, "")


class Bank:
    def __init__(self, path: Path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.topics: list[dict] = data["topics"]
        self.questions = [
            Question(id=q["id"], num=q["num"], topic_no=q["topic_no"], topic=q["topic"],
                     text=q["question"], options=tuple((o["key"], o["text"]) for o in q["options"]),
                     answer=q["answer"])
            for q in data["questions"]
        ]
        self.by_id = {q.id: q for q in self.questions}
        self.by_topic: dict[int, list[Question]] = {}
        for q in self.questions:
            self.by_topic.setdefault(q.topic_no, []).append(q)

    def topic(self, no: int) -> dict:
        return next(t for t in self.topics if t["no"] == no)

    def topic_questions(self, no: int) -> list[Question]:
        return list(self.by_topic.get(no, []))

    def all_questions(self) -> list[Question]:
        return list(self.questions)
