"""
SQLite-хранилище: состояние текущей сессии, статистика, ответы.

Схема простая и переживает перезапуск бота: если пользователь закрыл чат
посреди теста, он вернётся к тому же вопросу.
"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    full_name   TEXT,
    first_seen  INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    user_id     INTEGER PRIMARY KEY,
    topic_no    INTEGER,            -- NULL = микс по всем темам
    queue       TEXT NOT NULL,      -- json: список id вопросов, ждущих ответа
    current     TEXT,               -- id текущего вопроса (None = пауза)
    shown       TEXT NOT NULL DEFAULT '[]',  -- варианты, показанные сейчас (json)
    asked       INTEGER NOT NULL DEFAULT 0,  -- сколько вопросов пройдено
    correct     INTEGER NOT NULL DEFAULT 0,  -- сколько верных нажатий

    first_ok    INTEGER NOT NULL DEFAULT 0,  -- верно с первой попытки
    wrong       INTEGER NOT NULL DEFAULT 0,  -- всего неверных нажатий
    first_try_errors TEXT NOT NULL DEFAULT '[]',
    started_at  INTEGER NOT NULL,
    finished_at INTEGER,
    closed      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    topic_no    INTEGER,
    question_id TEXT NOT NULL,
    question_no INTEGER NOT NULL,
    is_correct  INTEGER NOT NULL,
    chosen      TEXT,
    ts          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_attempts_q ON attempts(question_id);
"""


class Storage:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, check_same_thread=False, timeout=15)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA busy_timeout=5000")
        self.con.executescript(SCHEMA)
        self._migrate()
        self.con.commit()

    def _migrate(self) -> None:
        """Догоняем схему для баз, созданных предыдущей версией бота."""
        cols = {r["name"] for r in self.con.execute("PRAGMA table_info(sessions)")}
        for name, ddl in (("first_ok", "ALTER TABLE sessions ADD COLUMN first_ok INTEGER NOT NULL DEFAULT 0"),):
            if name not in cols:
                self.con.execute(ddl)

    # ---------- пользователи ----------
    def touch_user(self, user_id: int, username: str | None, full_name: str) -> None:
        now = int(time.time())
        self.con.execute(
            """INSERT INTO users(user_id, username, full_name, first_seen, last_seen)
               VALUES(?,?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET username=excluded.username,
                 full_name=excluded.full_name, last_seen=excluded.last_seen""",
            (user_id, username, full_name, now, now),
        )
        self.con.commit()

    # ---------- сессия ----------
    def get_session(self, user_id: int) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM sessions WHERE user_id=?", (user_id,)).fetchone()

    def new_session(self, user_id: int, topic_no: int | None, queue: list[str]) -> None:
        self.con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        self.con.execute(
            """INSERT INTO sessions(user_id, topic_no, queue, current, shown, asked,
                                    correct, wrong, first_ok, first_try_errors, started_at, closed)
               VALUES(?,?,?,NULL,'[]',0,0,0,0,'[]',?,0)""",
            (user_id, topic_no, json.dumps(queue), int(time.time())),
        )
        self.con.commit()

    def save_state(self, user_id: int, **kw) -> None:
        if not kw:
            return
        cols, vals = [], []
        for k, v in kw.items():
            cols.append(f"{k}=?")
            vals.append(json.dumps(v) if isinstance(v, (list, dict)) else v)
        vals.append(user_id)
        self.con.execute(f"UPDATE sessions SET {', '.join(cols)} WHERE user_id=?", vals)
        self.con.commit()

    def finish_session(self, user_id: int) -> None:
        self.con.execute(
            "UPDATE sessions SET current=NULL, finished_at=?, closed=1 WHERE user_id=?",
            (int(time.time()), user_id),
        )
        self.con.commit()

    def clear_session(self, user_id: int) -> None:
        self.con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        self.con.commit()

    # ---------- ответы ----------
    def log_attempt(self, user_id: int, question, is_correct: bool, chosen: str) -> None:
        self.con.execute(
            """INSERT INTO attempts(user_id, topic_no, question_id, question_no, is_correct, chosen, ts)
               VALUES(?,?,?,?,?,?,?)""",
            (user_id, question.topic_no, question.id, question.num, int(is_correct), chosen, int(time.time())),
        )
        self.con.commit()

    # ---------- статистика ----------
    def user_stats(self, user_id: int) -> dict:
        r = self.con.execute(
            """SELECT COUNT(*) AS answers,
                      COALESCE(SUM(is_correct),0) AS correct,
                      COUNT(DISTINCT question_id) AS distinct_q,
                      COUNT(DISTINCT CASE WHEN is_correct=1 THEN question_id END) AS mastered,
                      MAX(ts) AS last_ts
               FROM attempts WHERE user_id=?""",
            (user_id,),
        ).fetchone()
        total = self.con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        return {"answers": r["answers"], "correct": r["correct"], "distinct_q": r["distinct_q"],
                "mastered": r["mastered"], "last_ts": r["last_ts"], "users": total}

    def by_topic(self, user_id: int) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT topic_no,
                      SUM(is_correct) AS correct,
                      COUNT(*) AS answers,
                      COUNT(DISTINCT CASE WHEN is_correct=1 THEN question_id END) AS mastered
               FROM attempts WHERE user_id=? GROUP BY topic_no ORDER BY topic_no""",
            (user_id,),
        ).fetchall()

    def global_stats(self) -> dict:
        r = self.con.execute(
            "SELECT COUNT(*), COALESCE(SUM(is_correct),0) FROM attempts"
        ).fetchone()
        users = self.con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        sessions = self.con.execute(
            "SELECT COUNT(*), COALESCE(SUM(s.asked),0) FROM sessions s WHERE s.closed=1"
        ).fetchone()
        return {"answers": r[0], "correct": r[1], "users": users,
                "sessions": sessions[0], "asked": sessions[1]}

    def hardest(self, limit: int = 15) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT question_id, question_no, SUM(1-is_correct) AS errors, COUNT(*) AS answers
               FROM attempts GROUP BY question_id
               HAVING errors > 0 ORDER BY errors DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def users_table(self, limit: int = 100) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT u.user_id, u.username, u.full_name,
                      COUNT(a.id) AS answers,
                      COALESCE(SUM(a.is_correct),0) AS correct,
                      COUNT(DISTINCT CASE WHEN a.is_correct=1 THEN a.question_id END) AS mastered
               FROM users u LEFT JOIN attempts a ON a.user_id=u.user_id
               GROUP BY u.user_id ORDER BY mastered DESC, answers DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def export_csv(self, bank=None) -> bytes:
        """Полный лог ответов. bank (quizbank.Bank) добавляет тексты вопросов и тем."""
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["дата и время", "user_id", "username", "имя", "тема №", "тема",
                    "вопрос №", "вопрос", "ответил", "верно/неверно", "верный ответ", "верный вариант"])
        rows = self.con.execute(
            """SELECT a.user_id, u.username, u.full_name, a.topic_no, a.question_no,
                      a.question_id, a.is_correct, a.chosen, a.ts
               FROM attempts a LEFT JOIN users u ON u.user_id=a.user_id
               ORDER BY a.ts"""
        ).fetchall()
        for r in rows:
            q = bank.by_id.get(r["question_id"]) if bank else None
            opts = dict(q.options) if q else {}
            chosen_text = opts.get(r["chosen"], "")
            correct_text = opts.get(q.answer, "") if q else ""
            w.writerow([
                datetime.fromtimestamp(r["ts"]).strftime("%d.%m.%Y %H:%M:%S"),
                r["user_id"], r["username"] or "", r["full_name"] or "",
                r["topic_no"] or "", q.topic if q else "",
                r["question_no"], q.text if q else "",
                f"{r['chosen']}) {chosen_text}",
                "верно" if r["is_correct"] else "неверно",
                f"{q.answer}) {correct_text}" if q else "",
                correct_text,
            ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")
