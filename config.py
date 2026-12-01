"""
Конфигурация бота. Все значения берутся из переменных окружения (файл .env).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _ids(raw: str) -> set[int]:
    out = set()
    for part in raw.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


@dataclass
class Config:
    token: str = os.getenv("BOT_TOKEN", "").strip()
    admin_ids: set[int] = field(default_factory=lambda: _ids(os.getenv("ADMIN_IDS", "")))
    # режим работы: polling (локально) или webhook (бесплатный хостинг)
    mode: str = os.getenv("MODE", "polling").strip().lower()
    # Render подставляет публичный адрес сам — берём его, если WEBHOOK_BASE пуст
    webhook_base: str = (os.getenv("WEBHOOK_BASE") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
    webhook_path: str = os.getenv("WEBHOOK_PATH", "/webhook").strip()
    # Render/Railway отдают порт в $PORT
    port: int = int(os.getenv("PORT", "8080") or 8080)
    # sqlite-файл. На бесплатных хостингах диск эфемерный — можно подключить
    # постоянный диск и указать путь вида /data/quizbot.db
    db_path: Path = Path(os.getenv("DB_PATH", str(BASE_DIR / "data" / "quizbot.db")))
    questions_path: Path = Path(os.getenv("QUESTIONS_PATH", str(BASE_DIR / "data" / "questions.json")))
    # сколько вопросов давать в одной «порции» при повторе ошибок
    retry_chunk: int = int(os.getenv("RETRY_CHUNK", "10") or 10)
    # адрес Telegram Bot API (нужно только для автотестов с локальной заглушкой)
    api_base: str = os.getenv("API_BASE", "").strip()
    # название зачёта в сообщениях
    title: str = os.getenv("BOT_TITLE", "Травматология и ортопедия — тренажёр")

    def validate(self) -> None:
        if not self.token:
            raise SystemExit(
                "Не задан BOT_TOKEN. Создайте файл .env (см. .env.example) "
                "и впишите токен из @BotFather."
            )
        if self.mode == "webhook" and not self.webhook_base:
            raise SystemExit("MODE=webhook, но не задан WEBHOOK_BASE (например https://mybot.onrender.com)")


cfg = Config()
