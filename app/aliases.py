"""Таблица подмен. Личные данные заменяются метками, одинаковыми для всех банков и месяцев."""

import re

# Слова с заглавной буквы, которые стоят рядом с именем, но именем не являются.
STOP = (
    r"(?i:перевод|пополнени|оплат|получател|отправител|плательщик|операци|входящ|исходящ|внутренн"
    r"|внешн|банк|сбер|тинькофф|яндекс|озон|карт|сч[её]т|клиент|владел|списани|зачислени|прочи"
    r"|возврат|комисси|покупк|магазин|онлайн|выписк|справк|назначени|описани|договор|телефон)\w*"
    r"|(?i:втб|альфа|сбп|без|ндс|для|от|на|по|из|со|ооо|оао|зао|пао|ао|ип|нко|дата|сумма|остаток"
    r"|валюта|номер|итого|период|город|улица|россия|москва)\b"
)
NAME = rf"(?!{STOP})[А-ЯЁ](?:[а-яё]+|[А-ЯЁ]+)(?:-[А-ЯЁ][а-яёА-ЯЁ]+)?"
MIDDLE = r"(?:вич|вна|чна|льич|кузьмич|фомич|лукич|никитич)"
PATRONYMIC = rf"[А-ЯЁ](?:[а-яёА-ЯЁ]*(?i:{MIDDLE})|[а-яёА-ЯЁ]+[ -](?i:оглы|кызы|улы))\b"
INITIAL = r"[А-ЯЁ](?:\.|(?= *$|  |,))"
SURNAME = (
    r"(?=[а-яёА-ЯЁ-]+(?i:ов|ова|ев|ева|ёв|ёва|ин|ина|ын|ына|ий|ый|ой|ая|яя|ко|ук|юк|ик|ак|як|ян|янц"
    rf"|дзе|швили|их|ых|ец|ич)\b){NAME}"
)
WHO = "|".join(
    rf"(?<={word}{mark})"
    for word in ("тправитель", "олучатель", "лательщик", "ачисления", "ладелец", "лиент")
    for mark in (" ", ": ")
)
# Имя записано полностью, поэтому соседние строки не нужны.
FULL = (
    rf"\b{NAME} {PATRONYMIC} {INITIAL}",
    rf"\b[А-ЯЁ]\. ?{NAME} {PATRONYMIC}",
    rf"\b(?!{PATRONYMIC}){NAME} {NAME} {PATRONYMIC}",
    rf"\b{NAME} {PATRONYMIC} {SURNAME}\b",
)
# Имя перенесено на следующую строку той же колонки.
WRAPPED = (
    *FULL,
    rf"\b{NAME} {PATRONYMIC}",
    rf"\b{NAME} [А-ЯЁ]\.(?! ?{NAME})(?: ?[А-ЯЁ]\.)?(?!\w)",
    rf"\b[А-ЯЁ]\. ?(?:[А-ЯЁ]\. ?)?{SURNAME}\b",
    rf"(?:{WHO}){NAME} {NAME}\b",
)
PHONE = (
    r"(?<![\d,.])(?:\+7|8|7(?=[ (-]{0,2}9))[ (-]{0,2}\d{3}[ )-]{0,3}\d{3}[ -]{0,2}\d{2}[ -]{0,2}\d{2}"
    r"(?!\d|[.,]\d)"
)
PATTERNS = (
    ("СКРЫТО", r"(?i:(?<=адрес)[^\d\n]{0,25}:.*|(?<=паспорт).*)"),
    ("СКРЫТО", r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    ("СЧЁТ", r"(?<!\d)\d{5}[ .]\d{3}[ .]\d[ .]\d{4}[ .]\d{7}(?!\d)"),
    ("СЧЁТ", r"(?<!\d)(?:\d{4} \d{4} \d{4} \d{4}|\d{16}|\d{20})(?!\d)"),
    ("СЧЁТ", r"(?:(?<!\d)\d{4} ?\d{2})?(?:\*|[*•]{2,})(?: ?[*•]+)* ?\d{4}(?!\d)"),
    ("ТЕЛЕФОН", PHONE),
    ("ТЕЛЕФОН", r"(?<=телефона )9\d{9}(?!\d)"),
    ("НОМЕР", r"(?<!\d)\d{10,}(?!\d)"),
    *(("ЛИЦО", pattern) for pattern in FULL),
    ("ЛИЦО", rf"\b{NAME} {PATRONYMIC}(?: {NAME}\b)?"),
    ("ЛИЦО", rf"\b{NAME} [А-ЯЁ]\.(?: ?[А-ЯЁ]\.)?(?!\w)"),
    ("ЛИЦО", rf"\b[А-ЯЁ]\. ?(?:[А-ЯЁ]\. ?)?(?=\w{{3}}){NAME}\b"),
    ("ЛИЦО", rf"(?:{WHO}){NAME} {NAME}\b"),
    # Отчество без имени рядом тоже не должно уйти.
    ("ЛИЦО", rf"\b{PATRONYMIC}(?: {INITIAL})?"),
)
COMPILED = [(kind, re.compile(pattern)) for kind, pattern in PATTERNS]
COMPLETE = [("ЛИЦО", re.compile(pattern)) for pattern in FULL]
SPLIT_NAMES = [("ЛИЦО", re.compile(pattern)) for pattern in WRAPPED]
SPLIT_PHONES = [("ТЕЛЕФОН", re.compile(PHONE))]
TWO_NAMES = re.compile(rf"\b{NAME} {NAME}\b")
# Место за меткой. До конца обработки не считается пробелом, чтобы колонка не распалась.
PAD = "\x01"
CELL = re.compile(r"\S+(?: \S+)*")
# Даты, время и суммы соседних колонок мешают увидеть продолжение имени.
FIGURES = r"[+−–-]?\d[\d .,:/+−–₽-]*(?:RUB|руб\.?|р\.)?"
EDGES = re.compile(rf"^{FIGURES}(?= |$)|(?<= ){FIGURES}$")
MONEY = re.compile(
    r"^(?:\d\d\.\d\d\.\d{2,4} ?)?(?:\d\d:\d\d(?::\d\d)?(?= |$))?"
    r"|(?<= )[+−–-]?\d{1,3}(?: ?\d{3})*[.,]\d\d ?(?:₽|RUB|руб\.?|р\.)?$"
)
LABEL = re.compile(r"\[?\b(ЛИЦО|СЧ[ЁЕ]Т|ТЕЛЕФОН|НОМЕР|СКРЫТО) ?(\d+)\b\]?")


def person(text):
    """«КРЫЛОВА МАРИЯ СЕРГЕЕВНА», «Мария Сергеевна К.» и «К. Мария Сергеевна» — один человек."""
    words = re.findall(r"[а-я-]+", text.casefold().replace("ё", "е"))
    # Фамилия тоже может оканчиваться на «-вич», но отчество не бывает первым словом.
    middle = next((w for w in words[1:] if re.search(rf"{MIDDLE}$", w)), "")
    rest = [w for w in words if w != middle]
    if middle:
        first = words[words.index(middle, 1) - 1]
        family = next((w for w in rest if w != first), "")
        return f"{first} {middle} {family[:1]}".strip()
    # Без отчества порядок имени и фамилии неизвестен, поэтому сравниваем как напечатано.
    return " ".join(words)


def normal(kind, text):
    digits = re.sub(r"\D", "", text)
    if kind == "СЧЁТ":
        # Банки печатают номер то целиком, то с последними цифрами. Полный номер не храним.
        return digits[-4:]
    if kind == "ТЕЛЕФОН":
        return digits[-10:]
    return person(text) if kind == "ЛИЦО" else digits


def labels(text):
    return {
        m[1].replace("Е", "Ё") + m[2] if m[1].startswith("СЧ") else m[1] + m[2]
        for m in LABEL.finditer(text)
    }


def load(db):
    return {r["kind"] + str(r["id"]): dict(r) for r in db.execute("SELECT * FROM aliases")}


def show(text, known):
    """Возвращает настоящие значения для показа владельцу."""
    if "[" not in text:
        return text

    def restore(m):
        name = next(iter(labels(m[0])))
        return known[name]["shown"] if name in known else "…" if m[1] == "СКРЫТО" else m[0]

    return LABEL.sub(restore, text)


class Masker:
    """Метки одной выписки. Известные значения берёт из таблицы, новые запоминает до save."""

    def __init__(self, known=()):
        known = dict(known)
        self.names = {(r["kind"], r["value"]): name for name, r in known.items()}
        self.shown = {name: r["shown"] for name, r in known.items()}
        self.new = {}
        self.next = max((r["id"] for r in known.values()), default=0) + 1

    def label(self, kind, text):
        found = " ".join(text.split())
        value = found if kind == "СКРЫТО" else normal(kind, found)
        name = self.names.get((kind, value))
        if not name:
            name = kind + str(self.next)
            self.next += 1
            self.names[kind, value] = name
            self.shown[name] = "*" + value if kind == "СЧЁТ" else found
            self.new[name] = (kind, value)
        return f"[{name}]"

    def hide(self, text):
        return self.replace(text, COMPILED).replace(PAD, " ")

    def replace(self, text, patterns):
        for kind, pattern in patterns:
            # Ширина важна, по ней модель различает колонки.
            text = pattern.sub(
                lambda m, kind=kind: (
                    m[0] if LABEL.search(m[0]) else self.label(kind, m[0]).ljust(len(m[0]), PAD)
                ),
                text,
            )
        return text

    def hide_lines(self, lines):
        """Весь документ. Имя или телефон могут быть разорваны на несколько строк колонки."""
        # Счета и карты закрываются первыми, иначе их цифры похожи на телефон.
        lines = [self.replace(text, COMPILED[:5] + COMPLETE) for text in lines]
        self.join(lines, SPLIT_PHONES, trim_money)
        self.join(lines, SPLIT_NAMES, trim)
        lines = [self.replace(text, COMPILED) for text in lines]
        return [TWO_NAMES.sub(self.known_person, text).replace(PAD, " ") for text in lines]

    def known_person(self, m):
        """«Крылова Мария» без отчества, если полное имя уже встречалось."""
        pair = set(m[0].casefold().replace("ё", "е").split())
        for name, shown in self.shown.items():
            words = shown.casefold().replace("ё", "е").split()
            if name.startswith("ЛИЦО") and len(pair) == 2 and pair <= set(words):
                return f"[{name}]".ljust(len(m[0]), PAD)
        return m[0]

    def join(self, lines, patterns, clean):
        def cells(n):
            return [m.span() for m in CELL.finditer(clean(lines[n]))]

        def column(n, start, end):
            """Ячейка и её продолжение в следующих строках."""
            parts = [(n, start, end)]
            while len(parts) < 4:
                last, left, right = parts[-1]
                # Между частями бывает строка, где заполнены только другие колонки.
                for below in range(last + 1, min(last + 3, len(lines))):
                    near = [c for c in cells(below) if c[0] < right and c[1] > left]
                    if near:
                        parts.append((below, *min(near, key=lambda c: abs(c[0] - left))))
                        break
                else:
                    break
            return parts

        def replace(parts, broken=None):
            """broken — номер части, после которой разорвано само слово."""
            text, starts = "", []
            for number, (n, start, end) in enumerate(parts):
                starts.append(len(text))
                text += clean(lines[n])[start:end] + ("" if number == broken else " ")
            for kind, pattern in patterns:
                for m in pattern.finditer(text.rstrip()):
                    spans = [
                        (n, start + max(m.start() - at, 0), start + min(m.end() - at, end - start))
                        for (n, start, end), at in zip(parts, starts, strict=True)
                        if m.start() < at + end - start and m.end() > at
                    ]
                    # Имя должно начинаться в первой части, тогда продолжение видно целиком.
                    if len(spans) < 2 or spans[0][0] != parts[0][0]:
                        continue
                    label = self.label(kind, m[0])
                    for n, left, right in spans:
                        rest = lines[n][right:]
                        for _ in range(len(label) - (right - left)):
                            rest = rest[1:] if rest.startswith("  ") else rest
                        lines[n] = lines[n][:left] + label.ljust(right - left, PAD) + rest
                        label = ""
                    return True
            return False

        for n in range(len(lines)):
            again = True
            while again:
                again = any(
                    replace(parts, broken)
                    for parts in [column(n, *cell) for cell in cells(n)]
                    for broken in (None, *range(len(parts) - 1))
                )

    def number(self, text):
        """Настоящий номер операции. Для показа и сравнения людей и счетов не используется."""
        return LABEL.sub(lambda m: self.shown.get(m[1] + m[2], ""), text).strip()

    def tidy(self, text):
        """Приводит метки к одному виду и убирает скрытое насовсем."""

        def fix(m):
            name = next(iter(labels(m[0])))
            return f"[{name}]" if name in self.shown and m[1] != "СКРЫТО" else "…"

        return " ".join(LABEL.sub(fix, text).split())

    def save(self, db, used):
        """Записывает встретившиеся в операциях значения. Возвращает замену временных меток."""
        final = {}
        for name in sorted(used & self.new.keys()):
            kind, value = self.new[name]
            db.execute(
                "INSERT OR IGNORE INTO aliases(kind,value,shown) VALUES(?,?,?)",
                (kind, value, self.shown[name]),
            )
            final[name] = kind + str(
                db.execute(
                    "SELECT id FROM aliases WHERE kind=? AND value=?", (kind, value)
                ).fetchone()[0]
            )
        return final


def spaces(m):
    return " " * len(m[0])


def trim(text, edges=EDGES):
    return CELL.sub(lambda m: edges.sub(spaces, m[0]), text)


def trim_money(text):
    return trim(text, MONEY)


def rename(text, final):
    def replace(m):
        name = next(iter(labels(m[0])))
        return f"[{final.get(name, name)}]"

    return LABEL.sub(replace, text)


def assign(db, names, account=None):
    """Отмечает значения своими. Номера счетов и карт связывает со счётом приложения."""
    for name in names:
        m = LABEL.fullmatch(name)
        db.execute(
            """UPDATE aliases SET own=1,account=CASE WHEN kind IN ('СЧЁТ','НОМЕР')
            THEN coalesce(?,account) ELSE account END WHERE id=?""",
            (account, int(m[2])),
        )


def mark(db, name, own):
    """Решение владельца. Снятая отметка убирает и связь со счётом."""
    db.execute(
        "UPDATE aliases SET own=?,account=CASE WHEN ? THEN account END WHERE id=?",
        (own, own, int(LABEL.fullmatch(name)[2])),
    )
