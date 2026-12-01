"""
Мини-заглушка Telegram Bot API для автотестов (без реального токена).

Хранит все вызовы в памяти и отдаёт их тесту. Поддерживает методы, которые
использует бот: getMe, deleteWebhook, sendMessage, editMessageText,
answerCallbackQuery, getUpdates, setWebhook.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import time

from aiohttp import web

CALLS: list[dict] = []
UPDATES: asyncio.Queue = asyncio.Queue()
MSG_ID = itertools.count(1000)


def _msg(chat_id: int, text: str, extra: dict | None = None) -> dict:
    m = {"message_id": next(MSG_ID), "date": int(time.time()),
         "chat": {"id": chat_id, "type": "private"}, "text": text}
    # reply_markup намеренно не возвращаем: тест читает его из CALLS,
    # а aiogram пытается валидировать ответ как InlineKeyboardMarkup
    if extra:
        m.update({k: v for k, v in extra.items()
                  if k in ("parse_mode", "entities")})
    return m


async def handle(request: web.Request) -> web.Response:
    # aiogram зовёт /bot<token>/<method>, поэтому берём последний сегмент пути
    method = request.path.rstrip("/").rsplit("/", 1)[-1]
    if request.content_type.startswith("application/json"):
        data = await request.json()
    else:
        data = dict(await request.post())
    data = {k: (json.loads(v) if isinstance(v, str) and v[:1] in "[{" else v)
            for k, v in data.items()}
    CALLS.append({"method": method, "data": data})

    if method == "getMe":
        return web.json_response({"ok": True, "result": {
            "id": 1, "is_bot": True, "first_name": "QuizBot", "username": "quizbot",
            "can_join_groups": True, "can_read_all_group_messages": False,
            "supports_inline_queries": False, "can_connect_to_business": False,
            "has_main_web_app": False, "supports_join_request_queries": False,
            "supports_guest_queries": False, "needs_inline_query_location": False,
            "has_topics_enabled": False, "allows_users_to_create_topics": False,
            "has_topic_sidebar": False, "can_manage_bots": False}})
    if method in ("deleteWebhook", "setWebhook", "answerCallbackQuery", "setMyCommands"):
        return web.json_response({"ok": True, "result": True})
    if method == "sendMessage":
        return web.json_response({"ok": True, "result": _msg(int(data["chat_id"]), data.get("text", ""), data)})
    if method == "editMessageText":
        return web.json_response({"ok": True, "result": _msg(int(data["chat_id"]), data.get("text", ""), data)})
    if method == "sendDocument":
        return web.json_response({"ok": True, "result": _msg(int(data["chat_id"]), "document", data)})
    if method == "getUpdates":
        async def gen():
            try:
                u = await asyncio.wait_for(UPDATES.get(), timeout=0.5)
                return [u]
            except asyncio.TimeoutError:
                return []
        res = await gen()
        return web.json_response({"ok": True, "result": res})
    return web.json_response({"ok": True, "result": True})


def push_message(user_id: int, text: str, full_name="Тест Тестов", username="tester"):
    UPDATES.put_nowait({
        "update_id": next(MSG_ID),
        "message": {"message_id": next(MSG_ID), "date": int(time.time()),
                    "chat": {"id": user_id, "type": "private"},
                    "from": {"id": user_id, "is_bot": False, "first_name": full_name,
                             "username": username},
                    "text": text},
    })


def push_callback(user_id: int, data: str, message_text: str = "", message_id: int | None = None):
    UPDATES.put_nowait({
        "update_id": next(MSG_ID),
        "callback_query": {"id": str(next(MSG_ID)), "from": {"id": user_id, "is_bot": False,
                                                             "first_name": "Тест Тестов",
                                                             "username": "tester"},
                           "chat_instance": "1", "data": data,
                           "message": {"message_id": message_id or next(MSG_ID),
                                       "date": int(time.time()),
                                       "chat": {"id": user_id, "type": "private"},
                                       "text": message_text}},
    })


def last(method: str, **match) -> dict | None:
    for c in reversed(CALLS):
        if c["method"] == method and all(c["data"].get(k) == v for k, v in match.items()):
            return c
    return None


def texts_since(n: int) -> list[str]:
    return [c["data"].get("text", "") for c in CALLS[n:] if c["method"] == "sendMessage"]


def make_app() -> web.Application:
    app = web.Application()
    app.router.add_route("POST", "/{tail:.*}", handle)
    app.router.add_route("GET", "/{tail:.*}", handle)
    return app
