"""Текст PDF и поиск напечатанных сумм и дат. Всё выполняется локально."""

import re
import subprocess
from datetime import date
from decimal import Decimal, InvalidOperation

SPACES = dict.fromkeys(map(ord, "\u00a0\u2007\u2009\u202f\t"), " ")
MONTHS = "янв фев мар апр ма[йя] июн июл авг сен окт ноя дек".split()


class PdfError(ValueError):
    """Причина для владельца. Текст выписки сюда не попадает."""


def read(data):
    """Возвращает непустые строки с номером страницы. PDF не записывается на диск."""
    if not data.startswith(b"%PDF-"):
        raise PdfError("Это не PDF")
    try:
        done = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"],
            input=data,
            capture_output=True,
            timeout=60,
        )
    except FileNotFoundError:
        raise PdfError("Не установлен pdftotext из пакета poppler-utils") from None
    except subprocess.TimeoutExpired:
        raise PdfError("PDF читается слишком долго") from None
    if done.returncode:
        raise PdfError("PDF не читается. Возможно, он повреждён или защищён паролем")
    pages = done.stdout.decode("utf8", "replace").split("\f")[:-1]
    lines = [
        (page, line.translate(SPACES).rstrip())
        for page, text in enumerate(pages, 1)
        for line in text.splitlines()
        if line.strip()
    ]
    if sum(len(line) for _, line in lines) < 100:
        raise PdfError("В PDF нет текста. Похоже на скан, такие файлы не поддерживаются")
    return len(pages), lines


def minor(text):
    """Напечатанная сумма → копейки без знака. None, если это не сумма."""
    value = re.sub(r"[^\d.,]", "", text.translate(SPACES)).strip(".,")
    m = re.fullmatch(r"(\d[\d.,]*?)(?:[.,](\d{1,2}))?", value)
    if not m:
        return None
    try:
        rubles = Decimal(re.sub(r"\D", "", m[1]))
    except InvalidOperation:
        return None
    return int(rubles * 100 + Decimal((m[2] or "0").ljust(2, "0")))


MONEY = re.compile(r"(?<![\d.,])\d[\d  ']*[.,]\d{2}(?!\d|[.,]\d)")
# Сумма без копеек. От кода операции или телефона её отличает валюта либо знак в конце колонки.
GROUPS = r"(?:\d{1,3}(?:[ ']\d{3})+|\d{1,7})"
WHOLE = re.compile(
    rf"(?<![\d.,/]){GROUPS} ?(?:₽|RUB|RUR|руб|р\.)|(?<!\S)[-+−–] ?{GROUPS}(?= {{2}}| *$)"
)


def has_money(line):
    """Похоже ли что-нибудь в строке на сумму."""
    return bool(MONEY.search(line) or WHOLE.search(line))


def signs(lines):
    """Какие знаки банк печатает у операций. Остаток правее бывает со своим минусом."""
    found = set()
    for text in lines:
        if re.match(r"\W{0,3}\d{1,2}[./]\d{2}", text) and (m := MONEY.search(text)):
            before = text[: m.start()].rstrip()[-1:]
            if before and before in "+-−–":
                found.add("+" if before == "+" else "-")
    return found


def has_amount(line, amount):
    """Есть ли сумма в строке целиком, а не как хвост более длинного числа."""
    return sign(line, amount) is not None


def places(line, amount):
    """Текст перед каждым местом строки, где напечатана эта сумма."""
    rubles, kopecks = divmod(amount, 100)
    groups = f"{rubles:,}".split(",")
    tail = rf"[.,]{kopecks:02}" if kopecks else r"(?:[.,]00?)?"
    if kopecks and kopecks % 10 == 0:
        tail = rf"[.,]{kopecks // 10}0?"
    body = r"[ .,']?".join(groups)
    for m in re.finditer(rf"(?<![\d.,]){body}{tail}(?!\d|[.,]\d)", line):
        # «1 540,50» не подтверждает 540,50, а «01.03.2026 120,00» подтверждает 120,00.
        if len(groups[0]) < 3 or not re.search(r"(?<![\d:.,/-])\d{1,3}[ ']$", line[: m.start()]):
            yield line[: m.start()]


def sign(line, amount):
    """Знак перед напечатанной суммой, пустая строка без знака, None без суммы."""
    for before in places(line, amount):
        mark = before.rstrip()[-1:]
        return "+" if mark == "+" else "-" if mark and mark in "-−–" else ""
    return None


def minus(lines, amount):
    """Есть ли минус у остатка. Два ответа сразу значат, что по тексту этого не решить."""
    found = set()
    for text in lines:
        for before in places(text, amount):
            mark = before.rstrip()[-1:]
            dash = bool(mark) and mark in "-−–"
            # Отдельно стоящее тире бывает и минусом, и знаком препинания.
            found |= {True, False} if dash and before[-1:] == " " else {dash}
    return found


def has_date(line, day, full=False):
    """Напечатана ли дата. Если рядом стоит год, он должен совпасть. full — год обязателен."""
    year, month, number = day.split("-")
    figures = rf"(?<!\d){number}[./-]{month}"
    words = rf"(?<!\d)0?{int(number)} (?:{MONTHS[int(month) - 1]})"
    forms = [
        rf"{year}-{month}-{number}(?!\d)",
        # Время бывает напечатано вплотную к короткому году.
        rf"{figures}[./-](?:{year}|{year[2:]}(?!\d(?!\d:)))",
        rf"{words}[а-яё]*\.? {{0,2}}{year}(?!\d)",
    ]
    if not full:
        forms += [
            # «2026-05-01» — не 5 января, а «02.11-05.11» — две даты без года.
            rf"(?<!\d{{4}}[./-]){figures}(?!\d|[./-]\d\d(?:\d\d|(?![./-]?\d)))",
            rf"{words}(?![а-яё]*\.? {{0,2}}(?:19|20)\d\d(?!\d|[.,]\d))",
        ]
    return any(re.search(form, line, re.I) for form in forms)


def nearest(day, start, end):
    """Та же дата с годом, при котором она ближе всего к периоду."""
    lo, hi = (date.fromisoformat(d).toordinal() for d in (start, end))
    found = []
    for year in range(int(start[:4]) - 1, int(end[:4]) + 2):
        try:
            n = date.fromisoformat(f"{year:04}{day[4:]}").toordinal()
        except ValueError:
            continue
        found.append((max(lo - n, n - hi, 0), f"{year:04}{day[4:]}"))
    distance = min(found)[0] if found else 0
    return day if (distance, day) in found or not found else min(found)[1]
