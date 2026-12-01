"""
Парсер «Тесты.xml» (Word 2003 XML / Flat OPC) -> data/questions.json

Запуск:
    python tools/parse_docx.py /path/to/Тесты.xml data/questions.json

Что делает:
  * достаёт из Word-XML текстовые абзацы (/word/document.xml), картинки не нужны;
  * находит заголовки тем («11. Травматический шок»), вопросы («001. ...»),
    варианты ответов (с префиксом «а)» или без — оба формата в файле есть)
    и строку «Правильный ответ: X»;
  * чистит мусор: дубли номеров, отсутствующий №184, опечатки в букве ответа,
    нестандартное число вариантов, отсутствующие эталоны (выкидываются).
"""
from __future__ import annotations

import html
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
LETTERS = "абвгдежзик"

# Заголовки тем в документе идут с нумерацией, но нумерация сбита
# (две темы «14.», тема 4 без полного названия). Приводим к каноническому списку.
CANON_TOPICS = {
    1: "Переломы диафизов длинных трубчатых костей",
    2: "Внутрисуставные переломы, переломы лодыжек",
    3: "Переломы диафиза и проксимального отдела бедра",
    4: "Переломы плеча и надплечья",
    5: "Закрытые и открытые повреждения кисти и предплечья",
    6: "Переломы позвоночника и таза",
    7: "Оперативное лечение переломов",
    8: "Амбулаторная травма",
    9: "Осложнения переломов",
    10: "Множественные переломы, сочетанные повреждения",
    11: "Травматический шок",
    12: "Синдром длительного сдавления",
    13: "Огнестрельные ранения",
    14: "Кровотечения и кровопотеря",
    15: "Термические поражения",
    16: "Раневая инфекция",
    17: "Сколиоз, полиомиелит",
    18: "Диспластические заболевания",
    19: "Дегенеративно-дистрофические заболевания",
    20: "Костные опухоли",
}


def paragraphs(flat_xml: Path) -> list[str]:
    raw = flat_xml.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'pkg:name="/word/document\.xml".*?<pkg:xmlData>(.*?)</pkg:xmlData>', raw, re.S)
    if not m:
        raise SystemExit("В файле нет /word/document.xml — это не Word 2003 XML?")
    root = ET.fromstring(m.group(1))
    out = []
    for p in root.iter(W + "p"):
        txt = "".join(t.text or "" for t in p.iter(W + "t"))
        txt = unicodedata.normalize("NFC", html.unescape(txt)).replace("\u00a0", " ")
        out.append(re.sub(r"\s+", " ", txt).strip())
    return out


def parse(paras: list[str]):
    # номер вопроса + содержательный текст (иначе строки вида «100 мм» ложно
    # распознавались как вопрос №100 с текстом «мм»)
    Q_RE = re.compile(r"^(\d{3})\s*[.)]?\s+(.{5,})$")
    A_RE = re.compile(r"^Правильный ответ\s*:?\s*(.*)$")
    HEAD_RE = re.compile(r"^(\d{1,2})\.\s+([А-ЯЁ].{3,})$")
    OPT_RE = re.compile(r"^([а-яё])\s*[).]\s*(.+)$")

    blocks, cur, head_no, head_title = [], None, 0, ""
    for line in paras:
        if not line:
            continue
        if cur is not None and A_RE.match(line):
            cur["ans_raw"] = A_RE.match(line).group(1).strip()
            continue
        if HEAD_RE.match(line) and len(line) < 120 and "ответ" not in line.lower():
            head_no = int(HEAD_RE.match(line).group(1))
            head_title = HEAD_RE.match(line).group(2).strip()
            continue
        if Q_RE.match(line) and not A_RE.match(line):
            if cur:
                blocks.append(cur)
            cur = {"num": int(Q_RE.match(line).group(1)), "head_no": head_no,
                   "head_title": head_title, "lines": [Q_RE.match(line).group(2).strip()],
                   "ans_raw": ""}
            continue
        if cur is not None:
            cur["lines"].append(line)
    if cur:
        blocks.append(cur)

    # починка сбитой нумерации: в файле встречается «183, 187, 185, 186» —
    # если номер «перепрыгнул» вперёд, а такой же номер ниже ещё раз, ставим пропущенный
    for i, b in enumerate(blocks):
        later = {x["num"] for x in blocks[i + 1:]}
        while (i > 0 and b["num"] != blocks[i - 1]["num"] + 1
               and b["num"] in later and b["num"] - (blocks[i - 1]["num"] + 1) <= 5):
            b["num"] = blocks[i - 1]["num"] + 1 if i > 0 else b["num"]
            break

    # каноническая нумерация тем: считаем по порядку первого появления заголовка
    seen_order = []
    for b in blocks:
        key = (b["head_no"], b["head_title"])
        if not seen_order or seen_order[-1] != key:
            seen_order.append(key)
    topic_of_head = {h: i + 1 for i, h in enumerate(seen_order)}

    questions, stats = [], {"skipped_no_answer": [], "skipped_broken": [], "fixed_letter": []}
    seen_titles: dict[str, int] = {}

    for b in blocks:
        lines = [x for x in b["lines"] if x]
        if not lines:
            continue
        pref = [x for x in lines if OPT_RE.match(x)]
        qtext, opts = "", []

        if len(pref) >= 2:                                    # вариант «а) текст»
            body = []
            for x in lines:
                m = OPT_RE.match(x)
                if m:
                    opts.append([m.group(1), m.group(2).strip()])
                elif opts:
                    opts[-1][1] += " " + x
                else:
                    body.append(x)
            qtext = " ".join(body)
        else:                                                  # вариант «текст без буквы»
            qtext, rest = lines[0], lines[1:]
            if len(rest) > 7:                                  # похоже, часть — продолжение вопроса
                qtext = lines[0]
                rest = lines[1:]
            opts = [[LETTERS[i], t] for i, t in enumerate(rest)]

        qtext = re.sub(r"\s+", " ", qtext).strip()
        if not qtext or len(opts) < 3:
            stats["skipped_broken"].append(b["num"])
            continue

        # нормализуем буквы вариантов по порядку (в файле бывает «г)» и «)» в ответе)
        for i, o in enumerate(opts):
            o[0] = LETTERS[i]

        ans_raw = b["ans_raw"].strip()
        letter = re.match(r"^([а-яё])", ans_raw.lower())
        if letter:
            letter = letter.group(1)
        else:                                                  # «г)», «)», пусто — пробуем угадать
            letter = ans_raw.strip(" )(").lower()[:1] or ""

        if letter not in [o[0] for o in opts]:
            # опечатка в букве: если ответ — просто буква вне диапазона, пропускаем вопрос
            if not letter:
                stats["skipped_no_answer"].append(b["num"])
            else:
                stats["fixed_letter"].append((b["num"], ans_raw))
            continue
        if letter != (ans_raw.strip(" )(").lower()[:1] or ""):
            stats["fixed_letter"].append((b["num"], ans_raw))
        if b["num"] in (100, 150, 187):
            pass  # дубли номеров в файле — оставляем оба, id делаем составным
        if qtext.lower() in seen_titles:
            pass
        seen_titles[qtext.lower()] = b["num"]

        questions.append({
            "id": f"q{b['num']:03d}_{len(questions)}",
            "num": b["num"],
            "topic_no": topic_of_head.get((b["head_no"], b["head_title"]), 1),
            "topic": CANON_TOPICS.get(topic_of_head.get((b["head_no"], b["head_title"]), 1), b["head_title"]),
            "question": qtext,
            "options": [{"key": o[0], "text": o[1]} for o in opts],
            "answer": letter,
        })

    # темы: пересобираем по фактическому порядку
    topics = {}
    for q in questions:
        topics.setdefault(q["topic_no"], {"no": q["topic_no"], "title": q["topic"], "count": 0})
        topics[q["topic_no"]]["count"] += 1
    return questions, [topics[k] for k in sorted(topics)], stats


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "uploads/Тесты.xml")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "data/questions.json")
    paras = paragraphs(src)
    questions, topics, stats = parse(paras)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps({"topics": topics, "questions": questions}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"вопросов: {len(questions)}   тем: {len(topics)}")
    for t in topics:
        print(f"  {t['no']:>2}. {t['title']} — {t['count']}")
    print("пропущено без эталона:", stats["skipped_no_answer"])
    print("пропущено битых:", stats["skipped_broken"])
    print("исправлено букв:", len(stats["fixed_letter"]))
    print("->", dst)


if __name__ == "__main__":
    main()
