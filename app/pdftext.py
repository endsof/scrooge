"""Текст PDF и поиск напечатанных сумм и дат. Всё выполняется локально."""

import re
import subprocess
from decimal import Decimal, InvalidOperation

SPACES = dict.fromkeys(map(ord, "\u00a0\u2007\u2009\u202f\t"), " ")
MONTHS = "янв фев мар апр ма[йя] июн июл авг сен окт ноя дек".split()


def read(data):
    """Возвращает непустые строки с номером страницы. PDF не записывается на диск."""
    if not data.startswith(b"%PDF-"):
        raise ValueError("Это не PDF")
    try:
        done = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"],
            input=data,
            capture_output=True,
            timeout=60,
        )
    except FileNotFoundError:
        raise ValueError("Не установлен pdftotext из пакета poppler-utils") from None
    except subprocess.TimeoutExpired:
        raise ValueError("PDF читается слишком долго") from None
    if done.returncode:
        raise ValueError("PDF не читается. Возможно, он повреждён или защищён паролем")
    pages = done.stdout.decode("utf8", "replace").split("\f")[:-1]
    lines = [
        (page, line.translate(SPACES).rstrip())
        for page, text in enumerate(pages, 1)
        for line in text.splitlines()
        if line.strip()
    ]
    if sum(len(line) for _, line in lines) < 100:
        raise ValueError("В PDF нет текста. Похоже на скан, такие файлы не поддерживаются")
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


def sign(line, amount):
    """Знак перед напечатанной суммой, пустая строка без знака, None без суммы."""
    rubles, kopecks = divmod(amount, 100)
    groups = f"{rubles:,}".split(",")
    tail = rf"[.,]{kopecks:02}" if kopecks else r"(?:[.,]00?)?"
    if kopecks and kopecks % 10 == 0:
        tail = rf"[.,]{kopecks // 10}0?"
    body = r"[ .,']?".join(groups)
    for m in re.finditer(rf"(?<![\d.,]){body}{tail}(?!\d|[.,]\d)", line):
        # «1 540,50» не подтверждает 540,50, а «01.03.2026 120,00» подтверждает 120,00.
        if len(groups[0]) < 3 or not re.search(r"(?<![\d:.,/-])\d{1,3}[ ']$", line[: m.start()]):
            before = line[: m.start()].rstrip()[-1:]
            return "+" if before == "+" else "-" if before and before in "-−–" else ""
    return None


def has_date(line, day):
    year, month, number = day.split("-")
    return bool(
        re.search(
            rf"(?<!\d){number}[./-]{month}(?!\d)|{year}-{month}-{number}"
            rf"|(?<!\d)0?{int(number)} (?:{MONTHS[int(month) - 1]})",
            line,
            re.I,
        )
    )
