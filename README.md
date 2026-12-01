# Telegram-бот «Травматология и ортопедия — тренажёр»

Бот-тестировщик по файлу `Тесты.xml` (974 задания кафедры травматологии, ортопедии
и нейрохирургии КрасГМУ, 20 тем). В банк загружено **972 вопроса** — 2 вопроса
пришлось выкинуть, в самом документе у них нет эталона ответа (см. «Что внутри»).

## Как это работает для студента

1. `/start` → «📚 Темы».
2. Выбирает тему из 20 (или «🎲 Микс по всем темам»).
3. Вопросы темы идут **в случайном порядке**, варианты ответов тоже перемешиваются
   (буквы на кнопках соответствуют перемешанным вариантам).
4. Ответ нажимается **инлайн-кнопкой** `а б в г д` → бот **сразу** пишет «Верно/Неверно»
   и показывает правильный вариант.
5. Если ошибся — вопрос **возвращается в очередь** (через ~10 вопросов) и будет
   повторяться, пока не ответишь правильно. Так что прогон закрывается только тогда,
   когда все вопросы темы отвечены верно.
6. В конце — сводка: сколько пройдено, сколько верно с первой попытки, список
   вопросов, где были ошибки, с правильными ответами.
7. `/progress` — личная статистика по темам, освоенные вопросы, прогресс-бар.
8. `/admin` (только для `ADMIN_IDS`) — пользователи, самые сложные вопросы,
   **экспорт всех ответов в CSV** (открывается в Excel, разделитель `;`, UTF-8 BOM).

Если студент закрыл чат посреди теста — сессия хранится в SQLite, вопрос не теряется.

## Команды

| Команда | Что делает |
|---|---|
| `/start` | приветствие, клавиатура |
| `/topics` (кнопка «📚 Темы») | список тем |
| `/progress` (кнопка «📊 Мой прогресс») | личная статистика |
| `/restart` | начать текущую тему заново |
| `/stop` | прервать тест |
| `/help` | справка |
| `/admin` | панель администратора (по `ADMIN_IDS`) |

---

# Установка

## Шаг 0. Получить токен и свой Telegram ID

1. В Telegram: **@BotFather** → `/newbot` → имя → юзернейм (должен кончаться на `bot`).
   BotFather выдаст токен вида `123456789:AAE...` — это `BOT_TOKEN`.
2. Свой ID: напишите **@userinfobot** — он ответит числом (`id: 123456789`).
   Это `ADMIN_IDS`. Два ID можно через запятую: `123,456`.

> 📘 **Никогда не выкладывали код на GitHub?** Пошаговая инструкция с картинками-словами
> («какую галочку ставить», «что делать, если папка попала не туда») — в файле
> **[GITHUB.md](GITHUB.md)**. Ниже — краткая версия.

## Вариант A. Бесплатный хостинг (Render.com) — рекомендую

Бесплатный веб-сервис Render засыпает после 15 минут простоя и просыпается от
первого сообщения (первый ответ будет через ~30–50 секунд). Для тренажёра это нормально.
Бот в этом режиме работает через **webhook**.

### A1. Выложить код на GitHub

```bash
cd quizbot
git init
git add .
git commit -m "quiz bot"
git branch -M main
git remote add origin https://github.com/ВАШ_ЛОГИН/quizbot.git
git push -u origin main
```

(файл `.env` в репозиторий не попадёт — он в `.gitignore`, токен не утечёт).

### A2. Создать сервис в Render

1. Зарегистрируйтесь на [render.com](https://render.com) через GitHub.
2. **New → Blueprint**, выберите репозиторий. Render прочитает `render.yaml` и создаст сервис.
   Если Blueprint не предлагается — **New → Web Service** → тот же репозиторий,
   Runtime: **Docker**.
3. В разделе **Environment** добавьте переменные:
   - `BOT_TOKEN` — токен из BotFather;
   - `ADMIN_IDS` — ваш Telegram ID;
   - `MODE` = `webhook`;
   - `WEBHOOK_PATH` = `/webhook`;
   - `DB_PATH` = `/data/quizbot.db`;
   - `WEBHOOK_BASE` — **не обязательно**: если не задать, бот возьмёт публичный адрес
     из переменной `RENDER_EXTERNAL_URL`, которую Render подставляет сам.
4. **Create Web Service**. Ждите статус **Live** — это 1–3 минуты на сборку.
5. Напишите своему боту `/start` в Telegram.

Проверка, что сервис жив: откройте в браузере `https://ваш-сервис.onrender.com/healthz`
— должно прийти `ok: 972 questions`.

> **Про сохранность статистики.** На бесплатном плане Render диск эфемерный: при
> передеплое база `/data/quizbot.db` обнулится. Варианты: (1) регулярно делать
> `/admin → 📥 Экспорт CSV`; (2) подключить платный persistent disk (в `render.yaml`
> он уже описан); (3) вынести базу на бесплатный Postgres — скажите, переделаю.

### A3. Обновление кода

```bash
git add . && git commit -m "fix" && git push
```
Render пересоберёт сервис автоматически. Webhook переустанавливается при старте.

## Вариант B. Railway.app

1. [railway.app](https://railway.app) → **New Project → Deploy from GitHub repo** →
   выберите репозиторий (Railway сам увидит `Dockerfile`).
2. **Variables**: `BOT_TOKEN`, `ADMIN_IDS`, `MODE=webhook`, `DB_PATH=/data/quizbot.db`.
3. **Settings → Networking → Generate Domain** — получите `https://xxx.up.railway.app`,
   впишите его в `WEBHOOK_BASE` (без слэша в конце) и передеплойте.
4. `PORT` подставляется Railway автоматически.

## Вариант C. Fly.io

```bash
fly launch --no-deploy        # согласиться с Dockerfile, регион — ближе к вам
fly secrets set BOT_TOKEN=... ADMIN_IDS=...
fly volumes create quizbot_data --size 1     # постоянный диск
fly deploy
fly status                    # узнать hostname: xxx.fly.dev
fly secrets set MODE=webhook WEBHOOK_BASE=https://xxx.fly.dev DB_PATH=/data/quizbot.db
fly deploy
```
В `fly.toml` убедитесь, что есть том: `[mounts] source="quizbot_data" destination="/data"`.

## Вариант D. Свой ПК / VPS (режим polling, без домена)

Windows (PowerShell):

```powershell
cd quizbot
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # откройте .env и впишите BOT_TOKEN и ADMIN_IDS, MODE=polling
python bot.py
```

Linux / macOS:

```bash
cd quizbot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && nano .env     # BOT_TOKEN, ADMIN_IDS, MODE=polling
python bot.py
```

Пока окно открыто — бот работает. Автозапуск на VPS через systemd:

```ini
# /etc/systemd/system/quizbot.service
[Unit]
Description=Quiz bot
After=network.target

[Service]
WorkingDirectory=/opt/quizbot
ExecStart=/opt/quizbot/.venv/bin/python /opt/quizbot/bot.py
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now quizbot
journalctl -u quizbot -f        # логи
```

Docker (локально или на VPS):

```bash
docker build -t quizbot .
docker run -d --name quizbot --env-file .env -p 8080:8080 -v quizbot_data:/data quizbot
```
В `.env` для Docker поставьте `MODE=webhook` **только** если у сервера есть публичный
HTTPS-адрес; иначе оставьте `MODE=polling` (порт тогда не нужен).

---

## Файлы проекта

```
quizbot/
├── bot.py                 # весь бот: меню, тест, разбор ошибок, админка
├── quizbank.py            # загрузка банка вопросов
├── db.py                  # SQLite: сессии, попытки, статистика, CSV
├── config.py              # чтение .env
├── data/questions.json    # 972 вопроса (генерируется парсером)
├── tools/parse_docx.py    # парсер Тесты.xml -> questions.json
├── tools/selftest.py      # оффлайн-проверка логики очереди и статистики
├── tools/e2e_test.py      # сквозной тест бота с заглушкой Telegram API
├── Dockerfile, render.yaml, Procfile
├── GITHUB.md              # пошагово: как выложить код на GitHub
├── START.md               # быстрый старт на своём ПК
└── .env.example
```

## Если изменится файл с тестами

```bash
python tools/parse_docx.py путь/к/Тесты.xml data/questions.json
```
Парсер сам чистит типичный мусор документа: сбитую нумерацию (в файле шло
183 → 187 → 185 → 186), дубли номеров, варианты без буквы (`а)`), ответы с опечатками
(`Правильный ответ:)`). Вопросы, у которых нет эталона ответа, пропускаются и
печатаются в отчёте — их надо будет дописать вручную в `questions.json`.

## Проверить перед запуском

```bash
python tools/selftest.py     # логика очереди ошибок и статистики
python tools/e2e_test.py     # полный диалог бота на заглушке Telegram (токен не нужен)
```

## Что внутри банка вопросов

| | |
|---|---|
| Вопросов в банке | **972** |
| Тем | 20 (от 9 до 102 вопросов) |
| Вариантов ответа | 5 (у 2 вопросов в документе их 3 и 4) |
| Пропущено | №536 и №836 — в документе `Правильный ответ:)`, эталона нет |
| Исправлено | №184 — в документе нумерация прыгала (183→187→185→186) |

## Частые проблемы

| Симптом | Причина / решение |
|---|---|
| `TelegramUnauthorizedError: Unauthorized` | неверный `BOT_TOKEN` |
| Бот молчит на Render | сервис ещё собирается / уснул: откройте `/healthz`, подождите 30–50 с |
| `MODE=webhook, но не задан WEBHOOK_BASE` | впишите `WEBHOOK_BASE=https://...` без слэша на конце |
| В Telegram: «Conflict: terminated by other getUpdates» | запущено два экземпляра polling — остановите лишний |
| Статистика обнулилась после деплоя | эфемерный диск: см. «Про сохранность статистики» |
| `/admin` пишет «только для администратора» | проверьте `ADMIN_IDS` (это ID, а не @username) |
