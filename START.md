# Быстрый старт (3 шага)

1. **@BotFather** в Telegram → `/newbot` → получите токен.
   **@userinfobot** → узнайте свой числовой ID.
2. Откройте файл `.env` в этой папке и впишите:
   ```
   BOT_TOKEN=ваш_токен
   ADMIN_IDS=ваш_id
   MODE=polling
   ```
3. Запустите:
   ```
   pip install -r requirements.txt
   python bot.py
   ```
   Напишите боту `/start` → «📚 Темы» → выберите тему.

Подробная инструкция (в т.ч. бесплатный хостинг Render/Railway/Fly.io) — в README.md
