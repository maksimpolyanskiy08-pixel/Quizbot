"""
Оффлайн-проверка логики без Telegram: гоняем сессию напрямую через SQLite
и проверяем, что очередь ошибок работает, а статистика считается.

Запуск: python tools/selftest.py
"""
from __future__ import annotations

import json
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "test")

from db import Storage          # noqa: E402
from quizbank import Bank       # noqa: E402

bank = Bank(Path(__file__).resolve().parents[1] / "data" / "questions.json")
tmp = Path(tempfile.mkdtemp()) / "t.db"
db = Storage(tmp)
UID = 42

db.touch_user(UID, "tester", "Тест Тестов")


def enqueue(topic_no):
    qs = bank.all_questions() if topic_no is None else bank.topic_questions(topic_no)
    ids = [q.id for q in qs]
    random.shuffle(ids)
    db.new_session(UID, topic_no, ids)


def simulate(topic_no=11, error_every=7, seed=1):
    """Проходим тему, ошибаясь на каждом error_every-м новом вопросе (один раз)."""
    random.seed(seed)
    enqueue(topic_no)
    errored_once = set()
    guard = 0
    clicks = 0
    while guard < 100000:
        guard += 1
        s = db.get_session(UID)
        queue = json.loads(s["queue"])
        if not queue:
            break
        q = bank.by_id[queue[0]]
        opts = [(o[0], o[1]) for o in q.options]
        random.shuffle(opts)
        should_err = (q.id not in errored_once) and (guard % error_every == 0)
        chosen = next(o for o in opts if (o[0] != q.answer) == should_err)
        ok = chosen[0] == q.answer
        db.log_attempt(UID, q, ok, chosen[0])
        clicks += 1
        if ok:
            queue.pop(0)
            db.save_state(UID, queue=queue, asked=s["asked"] + 1, correct=s["correct"] + 1)
        else:
            errored_once.add(q.id)
            queue.pop(0)
            queue.insert(min(len(queue), 10), q.id)
            errs = json.loads(s["first_try_errors"])
            if q.id not in errs:
                errs.append(q.id)
            db.save_state(UID, queue=queue, asked=s["asked"] + 1, wrong=s["wrong"] + 1,
                          first_try_errors=errs)
    db.finish_session(UID)
    s = db.get_session(UID)
    total_q = len(bank.all_questions()) if topic_no is None else len(bank.topic_questions(topic_no))
    errs = json.loads(s["first_try_errors"])
    print(f"тема {topic_no}: вопросов {total_q}, нажатий {clicks}, "
          f"спрошено {s['asked']}, ошибок {len(errs)}, неверных нажатий {s['wrong']}")
    assert s["asked"] == total_q + len(errs), "число показов = вопросов + повторы"
    assert len(errs) <= total_q
    assert s["wrong"] == len(errs), "в симуляции каждый ошибочный вопрос ошибается один раз"
    return len(errs)


bad = 0
for t in (11, 7, 1, None):
    try:
        simulate(t)
    except AssertionError as e:
        bad += 1
        print("FAIL", t, e)

st = db.user_stats(UID)
print("статистика:", st)
print("по темам:", [dict(r) for r in db.by_topic(UID)][:3])
hard = db.hardest(3)
print("сложные:", [(r["question_no"], r["errors"], r["answers"]) for r in hard])
csv_bytes = db.export_csv()
print("csv строк:", csv_bytes.decode("utf-8").count("\n"))
assert st["answers"] > 0 and csv_bytes
print("OK" if bad == 0 else "ЕСТЬ ОШИБКИ")
