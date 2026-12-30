"""Таблица подмен. Личные данные заменяются метками, одинаковыми для всех банков и месяцев."""

import re

NAME = r"[А-ЯЁ](?:[а-яё]+|[А-ЯЁ]+)(?:-[А-ЯЁ][а-яёА-ЯЁ]+)?"
PATRONYMIC = r"[А-ЯЁ][а-яёА-ЯЁ]+(?:вич|вна|чна|ВИЧ|ВНА|ЧНА)"
PATTERNS = (
    ("СКРЫТО", r"(?i:(?<=адрес)[^\d\n]{0,25}:.*|(?<=паспорт).*)"),
    ("СКРЫТО", r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    ("СЧЁТ", r"(?<!\d)\d{5}[ .]\d{3}[ .]\d[ .]\d{4}[ .]\d{7}(?!\d)"),
    ("СЧЁТ", r"(?<!\d)(?:\d{4} \d{4} \d{4} \d{4}|\d{16}|\d{20})(?!\d)"),
    ("СЧЁТ", r"(?:(?<!\d)\d{4} ?\d{2})?(?:\*|[*•]{2,})(?: ?[*•]+)* ?\d{4}(?!\d)"),
    (
        "ТЕЛЕФОН",
        r"(?<![\d,.])(?:\+7|8)[ (-]{0,2}\d{3}[ )-]{0,2}\d{3}[ -]?\d{2}[ -]?\d{2}(?![\d,.])",
    ),
    ("НОМЕР", r"(?<!\d)\d{10,}(?!\d)"),
    ("ЛИЦО", rf"\b{NAME} {NAME} {PATRONYMIC}\b"),
    ("ЛИЦО", rf"\b[А-ЯЁ]\. ?{NAME} {PATRONYMIC}\b"),
    ("ЛИЦО", rf"\b{NAME} {PATRONYMIC}(?: {NAME}\b| [А-ЯЁ]\b\.?)?"),
    ("ЛИЦО", r"\b[А-ЯЁ][а-яё]+ [А-ЯЁ]\.(?: ?[А-ЯЁ]\.)?(?!\w)"),
    ("ЛИЦО", r"\b[А-ЯЁ]\. ?(?:[А-ЯЁ]\. ?)?[А-ЯЁ][а-яё]{2,}\b"),
)
COMPILED = [(kind, re.compile(pattern)) for kind, pattern in PATTERNS]
LABEL = re.compile(r"\[?\b(ЛИЦО|СЧ[ЁЕ]Т|ТЕЛЕФОН|НОМЕР|СКРЫТО) ?(\d+)\b\]?")


def person(text):
    """«КРЫЛОВА МАРИЯ СЕРГЕЕВНА», «Мария Сергеевна К.» и «К. Мария Сергеевна» — один человек."""
    words = re.findall(r"[а-я-]+", text.casefold().replace("ё", "е"))
    middle = next((w for w in words if re.search(r"(вич|вна|чна)$", w)), "")
    rest = [w for w in words if w != middle]
    if middle and words.index(middle) > 0:
        first = words[words.index(middle) - 1]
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

    def hide(self, text):
        for kind, pattern in COMPILED:

            def replace(m, kind=kind):
                found = " ".join(m[0].split())
                if LABEL.search(found):
                    return m[0]
                value = found if kind == "СКРЫТО" else normal(kind, found)
                name = self.names.get((kind, value))
                if not name:
                    name = kind + str(self.next)
                    self.next += 1
                    self.names[kind, value] = name
                    self.shown[name] = "*" + value if kind == "СЧЁТ" else found
                    self.new[name] = (kind, value)
                # Ширина важна, по ней модель различает колонки.
                return f"[{name}]".ljust(len(m[0]))

            text = pattern.sub(replace, text)
        return text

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
