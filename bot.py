"""
Telegram-тренажёр по тестам «Травматология и ортопедия» (КрасГМУ).

Логика: выбор темы -> все вопросы темы в случайном порядке -> после каждого
ответа сразу показывается верный вариант; вопросы, в которых ошибся,
возвращаются в конец очереди и повторяются, пока не будут отвечены правильно.

Запуск: см. README.md
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import random
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)

from config import cfg
from db import Storage
from quizbank import Bank

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("quizbot")

bank = Bank(cfg.questions_path)
db = Storage(cfg.db_path)
router = Router()

LETTER_KEYS = "абвгде"


# ---------------------------------------------------------------- утилиты
def kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
    ])


def main_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📚 Темы"), KeyboardButton(text="📊 Мой прогресс")]],
        resize_keyboard=True,
    )


async def safe_edit(msg: Message, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """edit_text, который не падает на «message is not modified» и на удалённых сообщениях."""
    try:
        await msg.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            log.warning("edit_text: %s", e)


def esc(t: str) -> str:
    return html.escape(t, quote=False)


def shard(text: str, size: int = 4000) -> list[str]:
    """Режем длинные сообщения по границам строк, чтобы не превысить лимит 4096."""
    if len(text) <= size:
        return [text]
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            out.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


async def send_long(bot: Bot, chat_id: int, text: str, **kw) -> Message | None:
    """Отправляет текст, при необходимости несколькими сообщениями. Возвращает последнее."""
    parts = shard(text)
    last = None
    for i, part in enumerate(parts):
        is_last = i == len(parts) - 1
        last = await bot.send_message(chat_id, part, **(kw if is_last else {}))
    return last


# --------------------------------------------------- меню: темы и прогресс
WELCOME = (
    "<b>{title}</b>\n\n"
    "Тренажёр по тестовым заданиям кафедры травматологии, ортопедии и нейрохирургии.\n"
    "В банке <b>{n}</b> вопросов, <b>{t}</b> тем.\n\n"
    "Как это работает:\n"
    "1. Выбираете тему (или «Микс по всем темам»).\n"
    "2. Отвечаете на все вопросы темы в случайном порядке.\n"
    "3. После каждого ответа сразу видно верный вариант.\n"
    "4. Вопросы, где ошиблись, попадают в конец очереди и повторяются, "
    "пока не ответите на всё правильно.\n\n"
    "Команды: /topics — темы, /progress — прогресс, /restart — начать заново, /help — помощь."
)


def topics_kb(page: int = 0) -> InlineKeyboardMarkup:
    per_page = 8
    items = bank.topics
    chunk = items[page * per_page:(page + 1) * per_page]
    rows = [[(f"{t['no']}. {t['title']} — {t['count']}", f"t:{t['no']}")] for t in chunk]
    nav = []
    if page > 0:
        nav.append(("← Назад", f"pg:{page-1}"))
    if (page + 1) * per_page < len(items):
        nav.append(("Ещё →", f"pg:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([("🎲 Микс по всем темам", "mix")])
    return kb(rows)


async def show_topics(bot: Bot, chat_id: int, page: int = 0, edit: CallbackQuery | None = None,
                      chat_id_override: int | None = None):
    text = ("<b>Выберите тему</b>\n\nВнутри темы вопросы идут в случайном порядке.\n"
            "Ошибки будут возвращаться, пока не ответите на всё верно.")
    markup = topics_kb(page)
    if edit is not None:
        try:
            await edit.message.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest:
            pass
    await bot.send_message(chat_id, text, reply_markup=markup)


# ------------------------------------------------------------ старт теста
async def start_quiz(bot: Bot, chat_id: int, user_id: int, topic_no: int | None):
    if topic_no is None:
        pool = bank.all_questions()
        title = "Микс по всем темам"
    else:
        pool = bank.topic_questions(topic_no)
        title = f"{topic_no}. {bank.topic(topic_no)['title']}"
    if not pool:
        await bot.send_message(chat_id, "В этой теме нет вопросов.")
        return
    queue = [q.id for q in pool]
    random.shuffle(queue)
    db.new_session(user_id, topic_no, queue)
    await bot.send_message(
        chat_id,
        f"<b>{esc(title)}</b>\n\nВопросов в теме: <b>{len(queue)}</b>.\n"
        "Отвечайте кнопками. Ошибки вернутся к вам позже — так вы выучите всё.",
        reply_markup=main_reply_kb(),
    )
    await send_question(bot, chat_id, user_id)


async def send_question(bot: Bot, chat_id: int, user_id: int):
    s = db.get_session(user_id)
    if not s:
        await bot.send_message(chat_id, "Нет активного теста. /topics — выбрать тему.")
        return
    queue = json.loads(s["queue"])
    if not queue:
        await finish(bot, chat_id, user_id)
        return
    q = bank.by_id[queue[0]]
    total = s["asked"] + len(queue)
    idx = s["asked"] + 1

    opts = list(q.options)
    random.shuffle(opts)
    # буквы ставим прямо в текст, чтобы варианты не сливались
    lines = "\n".join(f"<b>{LETTER_KEYS[i]})</b> {esc(t)}" for i, (_, t) in enumerate(opts))
    head = f"<b>Вопрос {idx}/{total}</b>"
    if s["topic_no"] is None:
        head += f" · тема {q.topic_no}"
    text = f"{head}\n\n<b>{esc(q.text)}</b>\n\n{lines}"
    # буквы на кнопках — в том же порядке, в каком перемешаны варианты
    markup = kb([[(LETTER_KEYS[i], f"a:{i}") for i in range(len(opts))]])
    db.save_state(user_id, shown=[[k, t] for k, t in opts])
    sent = await send_long(bot, chat_id, text, reply_markup=markup)
    if sent is not None:
        db.save_state(user_id, current=str(sent.message_id))


def verdict_line(ok: bool) -> str:
    return "✅ <b>Верно!</b>" if ok else "❌ <b>Неверно.</b>"


async def on_answer(cb: CallbackQuery):
    user_id = cb.from_user.id
    s = db.get_session(user_id)
    if not s or not s["queue"]:
        await cb.answer("Тест не активен. /topics — выбрать тему.", show_alert=False)
        return
    chat_id = cb.message.chat.id if cb.message else user_id
    # защита от двойного клика/старой кнопки: отвечаем только на последнее показанное сообщение
    last_msg = s["current"]
    if last_msg and str(cb.message.message_id if cb.message else "") != str(last_msg):
        await cb.answer("Это сообщение уже неактуально", show_alert=False)
        return
    queue = json.loads(s["queue"])
    shown = json.loads(s["shown"] or "[]")
    try:
        idx = int(cb.data.split(":")[1])
    except (ValueError, IndexError):
        await cb.answer("Кнопка устарела", show_alert=False)
        return
    if idx >= len(shown):
        await cb.answer("Кнопка устарела", show_alert=False)
        return
    q = bank.by_id.get(queue[0]) if queue else None
    if q is None:
        await cb.answer("Тест не активен", show_alert=False)
        return
    chosen_key, chosen_text = shown[idx]
    # буква, под которой вариант показан в тексте вопроса, и буква верного варианта
    # (варианты перемешиваются, поэтому буквы берём из порядка отображения, а не из файла)
    shown_letter = LETTER_KEYS[idx] if idx < len(LETTER_KEYS) else "?"
    right_idx = next(i for i, (k, _) in enumerate(shown) if k == q.answer)
    right_letter = LETTER_KEYS[right_idx] if right_idx < len(LETTER_KEYS) else "?"
    right_text = shown[right_idx][1]
    correct = chosen_key == q.answer
    db.log_attempt(user_id, q, correct, chosen_key)
    errors_before = json.loads(s["first_try_errors"])

    if correct:
        queue.pop(0)
        # «с первой попытки» = вопрос ни разу не был отвечен неверно
        first = 0 if q.id in errors_before else 1
        db.save_state(user_id, queue=queue, asked=s["asked"] + 1,
                      correct=s["correct"] + 1, first_ok=s["first_ok"] + first, current=None)
        text = (f"{verdict_line(True)}\n\n<b>{esc(q.text)}</b>\n\n"
                f"Верный ответ: <b>{right_letter}) {esc(right_text)}</b>")
        if queue:
            text += f"\n\nОсталось в очереди: <b>{len(queue)}</b>"
            await safe_edit(cb.message, text)
            await asyncio.sleep(0.6)
            await send_question(cb.bot, chat_id, user_id)
        else:
            await safe_edit(cb.message, text)
            await finish(cb.bot, chat_id, user_id)
    else:
        # вопрос уходит в конец очереди
        queue.pop(0)
        inserted_at = min(len(queue), cfg.retry_chunk)
        queue.insert(inserted_at, q.id)
        errors = errors_before
        if q.id not in errors:
            errors.append(q.id)
        db.save_state(user_id, queue=queue, asked=s["asked"] + 1, wrong=s["wrong"] + 1,
                      first_try_errors=errors, current=None)
        text = (f"{verdict_line(False)}\n\n<b>{esc(q.text)}</b>\n\n"
                f"Вы ответили: <b>{shown_letter})</b> {esc(chosen_text)}\n"
                f"Верный ответ: <b>{right_letter}) {esc(right_text)}</b>\n\n"
                f"❓ Этот вопрос вернётся через {inserted_at} вопрос(а/ов).")
        try:
            await safe_edit(cb.message, text)
        except Exception:  # сообщение могло быть удалено — не критично
            pass
        await asyncio.sleep(1.2)
        await send_question(cb.bot, chat_id, user_id)
    await cb.answer()


async def finish(bot: Bot, chat_id: int, user_id: int):
    s = db.get_session(user_id)
    if not s:
        return
    errors = json.loads(s["first_try_errors"])
    asked = s["asked"] or 0
    unique = asked - s["wrong"]          # сколько разных вопросов темы пройдено
    first_ok = s["first_ok"] or 0
    pct = round(100 * first_ok / unique) if unique else 0
    progress = db.user_stats(user_id)

    text = ["🏁 <b>Тема пройдена!</b>" if s["topic_no"] else "🏁 <b>Микс пройден!</b>", ""]
    if asked and not errors:
        text.append("💎 <b>Идеально: ни одной ошибки за весь прогон!</b>\n")
    text.append(f"Вопросов в теме: <b>{unique}</b>")
    text.append(f"Верно с первой попытки: <b>{first_ok}</b> из {unique} ({pct}%)")
    text.append(f"Неверных нажатий всего: <b>{s['wrong']}</b> (вопросов с ошибками: {len(errors)})")
    text.append(f"Освоено в банке: <b>{progress['mastered']}</b> из {len(bank.questions)}")
    if errors:
        text.append("\n<b>Вопросы, где были ошибки:</b>")
        for qid in errors[:40]:
            q = bank.by_id.get(qid)
            if q:
                text.append(f"• №{q.num} — {esc(q.text)} → <b>{q.answer}) {esc(q.answer_text)}</b>")
        if len(errors) > 40:
            text.append(f"… и ещё {len(errors)-40}")
    text.append("\n/topics — другая тема, /progress — прогресс, /restart — эта тема заново")
    db.finish_session(user_id)
    await send_long(bot, chat_id, "\n".join(text))
    await bot.send_message(chat_id, "Что дальше?",
                           reply_markup=kb([[("📚 Другая тема", "menu"), ("🔁 Эта тема заново", f"again:{s['topic_no'] or 0}")]]))


# ------------------------------------------------------------- команды
@router.message(CommandStart())
async def cmd_start(m: Message):
    db.touch_user(m.from_user.id, m.from_user.username, m.from_user.full_name)
    await m.answer(
        WELCOME.format(title=esc(cfg.title), n=len(bank.questions), t=len(bank.topics)),
        reply_markup=main_reply_kb(),
    )


@router.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(
        "<b>Команды</b>\n"
        "/topics — список тем\n"
        "/progress — личная статистика\n"
        "/restart — начать текущую тему заново\n"
        "/stop — прервать тест\n"
        "/admin — панель администратора (только для админов)\n\n"
        "Отвечать можно только кнопками под вопросом — это защищает от случайных нажатий.",
        reply_markup=main_reply_kb(),
    )


@router.message(Command("topics"))
@router.message(F.text == "📚 Темы")
async def cmd_topics(m: Message):
    db.touch_user(m.from_user.id, m.from_user.username, m.from_user.full_name)
    await show_topics(m.bot, m.chat.id, 0)


@router.callback_query(F.data.startswith("pg:"))
async def cb_page(cb: CallbackQuery):
    page = int(cb.data.split(":")[1])
    # нажатие на «устаревшей» кнопке из другого сообщения может прийти с message=None
    if cb.message is not None:
        await show_topics(cb.bot, cb.message.chat.id, page, edit=cb)
    else:
        await show_topics(cb.bot, cb.from_user.id, page)
    await cb.answer()


@router.callback_query(F.data == "mix")
async def cb_mix(cb: CallbackQuery):
    chat_id = cb.message.chat.id if cb.message else cb.from_user.id
    if cb.message:
        await safe_edit(cb.message, "🎲 Микс по всем темам — поехали!")
    await cb.answer("Поехали!")
    await start_quiz(cb.bot, chat_id, cb.from_user.id, None)


@router.callback_query(F.data.startswith("t:"))
async def cb_topic(cb: CallbackQuery):
    no = int(cb.data.split(":")[1])
    t = bank.topic(no)
    chat_id = cb.message.chat.id if cb.message else cb.from_user.id
    if cb.message:
        await safe_edit(cb.message, f"Тема {no}. {esc(t['title'])} — {t['count']} вопросов. Поехали!")
    await cb.answer("Поехали!")
    # старт всегда отдельным сообщением: у меню остаются кнопки для другой темы
    await start_quiz(cb.bot, chat_id, cb.from_user.id, no)


@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery):
    chat_id = cb.message.chat.id if cb.message else cb.from_user.id
    await show_topics(cb.bot, chat_id, 0)
    await cb.answer()


@router.callback_query(F.data.startswith("again:"))
async def cb_again(cb: CallbackQuery):
    no = int(cb.data.split(":")[1])
    chat_id = cb.message.chat.id if cb.message else cb.from_user.id
    await cb.answer("Заново!")
    await start_quiz(cb.bot, chat_id, cb.from_user.id, no or None)


@router.callback_query(F.data.startswith("a:"))
async def cb_answer(cb: CallbackQuery):
    await on_answer(cb)


@router.message(Command("stop"))
async def cmd_stop(m: Message):
    db.finish_session(m.from_user.id)
    await m.answer("Тест прерван. /topics — выбрать тему заново.", reply_markup=main_reply_kb())


@router.message(Command("restart"))
async def cmd_restart(m: Message):
    s = db.get_session(m.from_user.id)
    if not s:
        await m.answer("Нет активного теста — выберите тему: /topics")
        return
    await start_quiz(m.bot, m.chat.id, m.from_user.id, s["topic_no"])


@router.message(Command("progress"))
@router.message(F.text == "📊 Мой прогресс")
async def cmd_progress(m: Message):
    st = db.user_stats(m.from_user.id)
    lines = ["<b>Ваш прогресс</b>", "",
             f"Ответов дано: <b>{st['answers']}</b>",
             f"Из них верных: <b>{st['correct']}</b>"
             + (f" ({round(100*st['correct']/st['answers'])}%)" if st['answers'] else ""),
             f"Вопросов освоено (был верный ответ): <b>{st['mastered']}</b> из {len(bank.questions)}"]
    pct_bank = round(100 * st["mastered"] / len(bank.questions)) if bank.questions else 0
    filled = round(pct_bank / 10)
    lines.append("Прогресс: " + "▓" * filled + "░" * (10 - filled) + f" {pct_bank}%")
    rows = db.by_topic(m.from_user.id)
    if rows:
        lines += ["", "<b>По темам:</b>"]
        for r in rows:
            t = next((x for x in bank.topics if x["no"] == r["topic_no"]), None)
            if not t:
                continue
            lines.append(f"• {t['no']}. {esc(t['title'][:34])} — освоено "
                         f"{r['mastered']}/{t['count']}")
    await send_long(m.bot, m.chat.id, "\n".join(lines), reply_markup=main_reply_kb())


# ------------------------------------------------------------- админка
def is_admin(user_id: int) -> bool:
    return user_id in cfg.admin_ids


@router.message(Command("admin"))
async def cmd_admin(m: Message):
    if not is_admin(m.from_user.id):
        await m.answer("Команда только для администратора.")
        return
    g = db.global_stats()
    acc = round(100 * g["correct"] / g["answers"]) if g["answers"] else 0
    text = (f"<b>Админ-панель</b>\n\n"
            f"Пользователей: <b>{g['users']}</b>\n"
            f"Ответов всего: <b>{g['answers']}</b> (верных {acc}%)\n"
            f"Завершённых тестов: <b>{g['sessions']}</b>\n"
            f"Банк вопросов: <b>{len(bank.questions)}</b> в {len(bank.topics)} темах")
    await m.answer(text, reply_markup=kb([
        [("👥 Пользователи", "adm:users"), ("🔥 Сложные вопросы", "adm:hard")],
        [("📥 Экспорт CSV", "adm:csv")],
    ]))


@router.callback_query(F.data == "adm:users")
async def adm_users(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Не админ", show_alert=True)
        return
    if cb.message is None:
        await cb.answer()
        return
    rows = db.users_table(60)
    lines = ["<b>Пользователи</b> (освоено / ответов)", ""]
    for r in rows:
        name = r["full_name"] or "—"
        uname = f" @{r['username']}" if r["username"] else ""
        lines.append(f"• {esc(name)}{esc(uname)} — <b>{r['mastered']}</b> / {r['answers']} "
                     f"(<code>{r['user_id']}</code>)")
    await cb.message.answer("\n".join(lines))
    await cb.answer()


@router.callback_query(F.data == "adm:hard")
async def adm_hard(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Не админ", show_alert=True)
        return
    if cb.message is None:
        await cb.answer()
        return
    rows = db.hardest(20)
    if not rows:
        await cb.message.answer("Пока нет данных: никто не ошибался.")
        await cb.answer()
        return
    lines = ["<b>Самые сложные вопросы</b> (ошибок / всего ответов)", ""]
    for r in rows:
        q = bank.by_id.get(r["question_id"])
        head = f"№{r['question_no']}" + (f" [{q.topic_no} тема]" if q else "")
        lines.append(f"• {head} — <b>{r['errors']}</b>/{r['answers']} · {esc((q.text if q else '')[:70])}")
    await cb.message.answer("\n".join(lines))
    await cb.answer()


@router.callback_query(F.data == "adm:csv")
async def adm_csv(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Не админ", show_alert=True)
        return
    from aiogram.types import BufferedInputFile
    chat_id = cb.message.chat.id if cb.message else cb.from_user.id
    data = db.export_csv(bank)
    name = datetime.now(timezone.utc).strftime("quiz_results_%Y%m%d_%H%M.csv")
    await cb.bot.send_document(chat_id, BufferedInputFile(data, filename=name),
                               caption="Экспорт всех ответов (открывается в Excel)")
    await cb.answer()


@router.message()
async def fallback(m: Message):
    await m.answer("Не понял. /topics — выбрать тему, /help — помощь.", reply_markup=main_reply_kb())


# ------------------------------------------------------------- запуск
async def main():
    cfg.validate()
    log.info("Вопросов: %d, тем: %d, режим: %s", len(bank.questions), len(bank.topics), cfg.mode)
    session = None
    if cfg.api_base:                       # используется в автотестах (см. tools/mock_telegram.py)
        from aiogram.client.session.aiohttp import AiohttpSession
        from aiogram.client.telegram import TelegramAPIServer
        session = AiohttpSession(api=TelegramAPIServer.from_base(cfg.api_base))
    bot = Bot(cfg.token, session=session,
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=True)
    if cfg.mode == "webhook":
        from aiohttp import web
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

        app = web.Application()

        async def healthz(request):
            return web.Response(text=f"ok: {len(bank.questions)} questions")

        app.router.add_get("/healthz", healthz)
        app.router.add_get("/", healthz)
        SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=cfg.webhook_path)
        setup_application(app, dp, bot=bot)
        await bot.set_webhook(f"{cfg.webhook_base}{cfg.webhook_path}", drop_pending_updates=True)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", cfg.port)
        await site.start()
        log.info("Webhook запущен на порту %s, URL %s%s", cfg.port, cfg.webhook_base, cfg.webhook_path)
        await asyncio.Event().wait()
    else:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
