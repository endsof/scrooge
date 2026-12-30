#!/usr/bin/env python3
"""Подмена DeepSeek и pdftotext для тестов. Банки, люди и суммы вымышлены."""

import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALPHA = """Демо Альфа          Выписка по счёту дебетовой карты
Владелец: ТЕСТОВ ТЕСТ ТЕСТОВИЧ
Адрес регистрации: 101000, г. Город, ул. Тестовая, д. 1
Номер счёта 40817 810 0 1234 5671111
Период 01.11.2026 — 30.11.2026
Остаток на 01.11.2026        100 000,00
Поступления        250,50
Списания        15 730,50
Остаток на 30.11.2026        84 520,00
02.11.2026 10:00   Супермаркеты      PRODUKTY 24 MOSKVA      -1 250,50
03.11.2026 12:00   Перевод СБП      Перевод для Тест Тестович Т.  +7 912 000-11-22      -5 000,00
04.11.2026 09:00   Перевод на карту      Перевод на карту ****2222      -7 000,00
05.11.2026 18:30   Рестораны и кафе      KOFE DOMA MOSKVA      -480,00
\f06.11.2026 11:00   Перевод СБП      Перевод для Мария Сергеевна К.      -2 000,00
07.11.2026 13:00   Прочие операции      Возврат PRODUKTY 24      +250,50
"""
BETA = """Демо Бета          Справка о движении средств
Тестов Тест Тестович
Номер счёта 40817810099998882222
Период 01.11.2026 — 30.11.2026
Остаток на 01.11.2026        0,00
Поступления        12 000,00
Списания        3 000,00
Остаток на 30.11.2026        9 000,00
03.11.2026 14:30   Пополнение      Перевод от Тест Тестович Т.      +5 000,00
05.11.2026 08:00   Пополнение      Перевод с карты другого банка      +7 000,00
08.11.2026 20:00   Оплата      OZON.RU MOSCOW      -3 000,00
"""
SHOPS = {
    "PRODUKTY": ("Продукты 24", "Продукты"),
    "KOFE": ("Кофе Дома", "Кафе и рестораны"),
    "OZON": ("Ozon", "Маркетплейсы и техника"),
}
ROW = re.compile(
    r"(\d\d)\.(\d\d)\.(\d{4}) (\d\d:\d\d)\s{2,}(.+?)\s{2,}(.+)\s{2,}([+-])([\d ]+,\d\d)$"
)


def meta(lines):
    text = "\n".join(lines.values())

    def after(word):
        return re.search(word + r".*?\s{2,}([\d ]+,\d\d)$", text, re.M)[1]

    return {
        "sections": [
            {
                "first_line": min(lines),
                "last_line": max(lines),
                "bank": "Демо Альфа" if "Альфа" in text else "Демо Бета",
                "account_type": "debit",
                "own_numbers": re.findall(r"счёта (\[СЧЁТ\d+\])", text),
                "owner": re.search(r"\[ЛИЦО\d+\]", text)[0],
                "currency": "",
                "period_start": "2026-11-01",
                "period_end": "2026-11-30",
                "printed_count": "",
                "credits": after("Поступления"),
                "debits": after("Списания"),
                "opening": after("Остаток на 01"),
                "closing": after("Остаток на 30"),
                "balance_basis": "ledger",
            }
        ]
    }


def rows(lines, first, last):
    result = []
    for n, text in lines.items():
        m = ROW.match(text)
        if not m or not first <= n <= last:
            continue
        day, month, year, time, raw, description, sign, amount = m.groups()
        shop = next((v for k, v in SHOPS.items() if k in description), ("", ""))
        person = re.search(r"\[ЛИЦО\d+\]", description)
        hint = "transfer" if not shop[0] else "refund" if sign == "+" else "expense"
        result.append(
            {
                "line": n,
                "date": f"{year}-{month}-{day}",
                "date_basis": "operation",
                "time": time,
                "posted_date": "",
                "direction": "in" if sign == "+" else "out",
                "amount": amount,
                "balance": "",
                "bank_tx_id": "",
                "raw_type": raw,
                "description": description,
                "hint": hint,
                "merchant": shop[0] or (person[0] if person else ""),
                "category": shop[1],
                "city": "",
            }
        )
    return {"rows": result}


def insights(facts):
    def ref(title):
        """Первая ссылка в строке с этим названием."""
        return re.search(rf"^- {title}.*?({{F\d+}})", facts, re.M)[1]

    def item(section, title, text, facts=("Расходы",)):
        numbers = [n if isinstance(n, int) else int(ref(n)[2:-1]) for n in facts]
        return dict(section=section, title=title, text=text, facts=numbers)

    person = re.search(r"\[ЛИЦО\d+\]", facts)
    items = [
        item(
            "Привычки",
            "Продукты 24 — главный магазин",
            f"Ушло {ref('Продукты 24')} ₽ за период.",
            ["Продукты 24", 9999],
        ),
        item("Крупные траты", "Число из головы", f"Вместо {ref('Расходы')} было 100500 ₽."),
        item("Крупные траты", "Нет такого факта", "Потрачено много.", [9999]),
        item("Обратить внимание", "Без чисел", "Расходы высокие.", []),
    ]
    if person:
        items.append(item("Обратить внимание", "Человек", f"{person[0]} и {ref('Расходы')}."))
    return dict(summary=f"Расходы составили {ref('Расходы')}.", items=items)


def reply(prompt, schema):
    if "summary" in schema:
        return insights(prompt.split("\nФакты\n")[1])
    lines = {int(n): text for n, text in re.findall(r"^(\d+)\| (.*?)\s*$", prompt, re.M)}
    if "sections" in schema:
        return meta(lines)
    return rows(lines, *map(int, re.search(r"в строках с (\d+) по (\d+)", prompt).groups()))


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.headers["Authorization"], body))
        queue = self.server.queue
        code, text, status = queue.pop(0) if queue else (200, None, "completed")
        if text is None:
            text = json.dumps(reply(body["input"], json.dumps(body["text"])))
        data = dict(
            status=status,
            output=[
                dict(type="reasoning", content=[dict(type="output_text", text="мысли")]),
                dict(type="message", content=[dict(type="output_text", text=text)]),
            ],
            usage=dict(input_tokens=1000, output_tokens=50),
        )
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def log_message(self, *args):
        pass


def server():
    """Местный сервер вместо DeepSeek. Сначала отдаёт ответы из queue, затем правильные."""
    fake = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.queue, fake.seen = [], []
    threading.Thread(target=fake.serve_forever, args=(0.02,), daemon=True).start()
    return fake


# Этот же файл под именем pdftotext заменяет программу, которая читает PDF.
if __name__ == "__main__":
    data = sys.stdin.buffer.read()
    sys.stdout.write((BETA if b"beta" in data else ALPHA) + "\f")
