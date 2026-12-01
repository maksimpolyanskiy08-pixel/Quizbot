"""
Сквозной автотест бота: поднимает заглушку Telegram API + сам бот в режиме
polling и прогоняет реальный диалог (старт -> тема -> ответы -> прогресс).

Запуск: python tools/e2e_test.py
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import sqlite3

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import mock_telegram as mt  # noqa: E402

MOCK_PORT = 8799
UID = 777
FAILS: list[str] = []


def ok(cond, msg):
    if cond:
        print("  ✓", msg)
    else:
        print("  ✗", msg)
        FAILS.append(msg)


async def start_mock():
    app = mt.make_app()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", MOCK_PORT)
    await site.start()
    return runner


async def main():
    runner = await start_mock()
    db_path = Path(tempfile.mkdtemp()) / "e2e.db"
    env = {**os.environ, "BOT_TOKEN": "1:TEST", "API_BASE": f"http://127.0.0.1:{MOCK_PORT}",
           "MODE": "polling", "DB_PATH": str(db_path), "ADMIN_IDS": str(UID),
           "QUESTIONS_PATH": str(ROOT / "data" / "questions.json")}
    proc = subprocess.Popen([sys.executable, str(ROOT / "bot.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        await asyncio.sleep(4)          # старт бота + getMe
        bank = json.loads((ROOT / "data" / "questions.json").read_text(encoding="utf-8"))
        by_id = {q["id"]: q for q in bank["questions"]}

        async def wait_new(n_before, timeout=12):
            t0 = time.time()
            while time.time() - t0 < timeout:
                if len(mt.CALLS) > n_before:
                    texts = [c for c in mt.CALLS[n_before:]
                             if c["method"] in ("sendMessage", "editMessageText")]
                    if texts:
                        return texts
                await asyncio.sleep(0.15)
            return []

        def current_msg_id():
            con = sqlite3.connect(db_path)
            row = con.execute("SELECT current FROM sessions WHERE user_id=?", (UID,)).fetchone()
            return int(row[0]) if row and row[0] else None

        async def upd(kind, payload, delay=0.9):
            n = len(mt.CALLS)
            if kind == "msg":
                mt.push_message(UID, payload)
            else:
                mt.push_callback(UID, payload, message_id=current_msg_id())
            await asyncio.sleep(delay)
            return [c for c in mt.CALLS[n:] if c["method"] in ("sendMessage", "editMessageText")]

        print("1) /start")
        res = await upd("msg", "/start")
        ok(any("тренажёр" in str(c["data"].get("text", "")).lower() for c in res), "приветствие отправлено")
        ok(any("reply_markup" in c["data"] for c in res), "показана клавиатура")

        print("2) /topics")
        res = await upd("msg", "📚 Темы")
        markup = res[-1]["data"].get("reply_markup") if res else None
        ok(markup is not None, "меню тем отправлено")
        btns = [b for row in (markup or {}).get("inline_keyboard", []) for b in row]
        ok(any(b.get("callback_data") == "t:7" for b in btns), "тема 7 в списке")

        print("3) выбор темы 7 (15 вопросов)")
        res = await upd("cb", "t:7")
        last = res[-1]["data"]
        ok("Вопрос 1/15" in last.get("text", ""), "показан вопрос 1/15")
        kb = last.get("reply_markup", {}).get("inline_keyboard", [])
        ok(kb and len(kb[0]) == 5, "5 кнопок-вариантов")
        ok(all(b["text"] in "абвгде" for b in kb[0]), "подписи кнопок — буквы")

        # текущий вопрос: id первого в очереди -> восстановим из БД
        con = sqlite3.connect(db_path)
        queue = json.loads(con.execute("SELECT queue FROM sessions WHERE user_id=?", (UID,)).fetchone()[0])
        shown = json.loads(con.execute("SELECT shown FROM sessions WHERE user_id=?", (UID,)).fetchone()[0])
        q = by_id[queue[0]]
        wrong_idx = next(i for i, (k, _) in enumerate(shown) if k != q["answer"])

        print("4) неверный ответ -> разбор + возврат в очередь")
        res = await upd("cb", f"a:{wrong_idx}")
        ok(any("Неверно" in c["data"].get("text", "") for c in res), "показан вердикт «Неверно»")
        ok(any("Верный ответ" in c["data"].get("text", "") for c in res), "показан верный ответ")
        con2 = sqlite3.connect(db_path)
        queue2 = json.loads(con2.execute("SELECT queue FROM sessions WHERE user_id=?", (UID,)).fetchone()[0])
        ok(queue2[0] != q["id"], "ошибочный вопрос не остался текущим")
        ok(q["id"] in queue2, "ошибочный вопрос вернулся в очередь")

        print("5) верный ответ на следующий вопрос")
        shown = json.loads(con2.execute("SELECT shown FROM sessions WHERE user_id=?", (UID,)).fetchone()[0])
        q2 = by_id[queue2[0]]
        idx = next(i for i, (k, _) in enumerate(shown) if k == q2["answer"])
        res = await upd("cb", f"a:{idx}")
        ok(any("Верно" in c["data"].get("text", "") for c in res), "показан вердикт «Верно»")

        print("6) /progress")
        res = await upd("msg", "/progress")
        ok(any("Ваш прогресс" in c["data"].get("text", "") for c in res), "статистика отправлена")

        print("7) /admin + экспорт CSV")
        res = await upd("msg", "/admin")
        ok(any("Админ-панель" in c["data"].get("text", "") for c in res), "админ-панель открыта")
        n = len(mt.CALLS)
        mt.push_callback(UID, "adm:csv")
        await asyncio.sleep(1.2)
        ok(any(c["method"] == "sendDocument" for c in mt.CALLS[n:]), "CSV отправлен документом")

        print("8) /stop")
        res = await upd("msg", "/stop")
        ok(any("прерван" in c["data"].get("text", "") for c in res), "тест прерван")

        print("9) доступ к /admin для постороннего")
        mt.push_message(999, "/admin", full_name="Чужой", username="stranger")
        await asyncio.sleep(1.0)
        ok(any("только для администратора" in str(c["data"].get("text", ""))
               for c in mt.CALLS if c["method"] == "sendMessage"), "посторонний получил отказ")

        def session_row():
            con = sqlite3.connect(db_path)
            con.row_factory = sqlite3.Row
            r = con.execute("SELECT * FROM sessions WHERE user_id=?", (UID,)).fetchone()
            return dict(r) if r else None

        print("10) пройти тему 10 целиком (9 вопросов) -> итог")
        await upd("cb", "t:10")
        for step in range(9):
            row = session_row()
            queue = json.loads(row["queue"])
            shown = json.loads(row["shown"])
            q = by_id[queue[0]]
            idx = next(i for i, (k, _) in enumerate(shown) if k == q["answer"])
            res = await upd("cb", f"a:{idx}", delay=1.1)
        texts = [c["data"].get("text", "") for c in res]
        summary = next((t for t in texts if "пройдена" in t.lower() or "пройден" in t.lower()), "")
        if not summary:
            print("   [debug] тексты:", [t[:80] for t in texts])
        ok(bool(summary), "показан итог темы")
        ok("с первой попытки" in summary.lower(), "итог считает ответы с первой попытки")
        ok("Вопросов в теме: <b>9</b>" in summary, "в итоге 9 вопросов темы")
        ok(session_row()["closed"] == 1, "сессия закрыта")
        final_markup = [c for c in mt.CALLS if c["method"] == "sendMessage"][-1]["data"].get("reply_markup", {})
        flat = [b.get("callback_data") for row_ in final_markup.get("inline_keyboard", []) for b in row_]
        ok("menu" in flat and any(str(x).startswith("again:") for x in flat), "кнопки «другая тема»/«заново»")

        print("11) нажать «🔁 Эта тема заново»")
        again = next(x for x in flat if str(x).startswith("again:"))
        await upd("cb", again, delay=1.2)
        row = session_row()
        ok(row and row["closed"] == 0 and row["asked"] == 0, "тема стартовала заново")
        ok(len(json.loads(row["queue"])) == 9, "в очереди снова 9 вопросов")

        print("12) защита от устаревшей кнопки (двойной клик)")
        mt.push_callback(UID, "a:0", message_id=1)     # чужой/старый message_id
        await asyncio.sleep(0.8)
        ok(any("неактуально" in str(c["data"].get("text", "")) or
               (c["method"] == "answerCallbackQuery" and "неактуально" in str(c["data"].get("text", "")))
               for c in mt.CALLS), "старая кнопка отклонена")

        print("12b) пагинация тем (всего 20 тем => 3 страницы)")
        res = await upd("msg", "/topics")
        pages = 0
        for _ in range(4):
            markup = [c for c in mt.CALLS if c["method"] in ("sendMessage", "editMessageText")
                      and isinstance(c["data"].get("reply_markup"), dict)][-1]["data"]["reply_markup"]
            flat = [b.get("callback_data") for row_ in markup.get("inline_keyboard", []) for b in row_]
            nxt = next((x for x in flat if str(x).startswith("pg:") and x != "pg:0"), None)
            if not flat or not any(str(x).startswith("t:") for x in flat):
                break
            pages += 1
            if not nxt:
                break
            await upd("cb", nxt, delay=0.8)
        ok(pages >= 2, "тренажёр листает темы страницами")

        print("13) содержимое CSV")
        csv_call = next(c for c in reversed(mt.CALLS) if c["method"] == "sendDocument")
        ok(csv_call is not None, "документ сформирован")
        import io as _io, csv as _csv
        # перехватываем файл через тот же Storage, что и бот
        sys.path.insert(0, str(ROOT))
        from db import Storage
        from quizbank import Bank
        b = Bank(ROOT / "data" / "questions.json")
        rows = list(_csv.reader(_io.StringIO(Storage(db_path).export_csv(b).decode("utf-8-sig")),
                                delimiter=";"))
        ok(rows[0][0] == "дата и время" and "верный ответ" in rows[0], "CSV с человеческими колонками")
        ok(len(rows) > 10 and rows[1][8].count(")") == 1, "в CSV есть текст выбранного ответа")
    finally:
        proc.terminate()
        try:
            out = proc.communicate(timeout=10)[0]
        except Exception:
            proc.kill()
            out = ""
        await runner.cleanup()
        if FAILS:
            print("\n--- лог бота (хвост) ---")
            print("\n".join(out.splitlines()[-25:]))
    print("\nИТОГ:", "ВСЁ ОК" if not FAILS else f"ПРОВАЛЕНО {len(FAILS)}: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
