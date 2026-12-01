FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MODE=webhook \
    PORT=8080 \
    DB_PATH=/data/quizbot.db

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# каталог для SQLite (на хостинге сюда монтируется постоянный диск)
RUN mkdir -p /data data

EXPOSE 8080

CMD ["python", "bot.py"]
