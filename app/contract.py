import csv
import io
import json
import re
from collections import defaultdict
from datetime import date as Day
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

# Стартовый справочник для подсказок и форм. Владелец может вводить свои названия.
CATEGORIES = (
    "Продукты",
    "Кафе и рестораны",
    "Маркетплейсы и техника",
    "Одежда",
    "Красота и уход",
    "Здоровье",
    "Автомобиль",
    "Такси",
    "Транспорт",
    "Путешествия",
    "Жильё и ЖКХ",
    "Дом и ремонт",
    "Связь и интернет",
    "Подписки и сервисы",
    "Развлечения",
    "Спорт",
    "Образование",
    "Подарки",
    "Питомцы",
    "Налоги и штрафы",
    "Комиссии и проценты",
    "Другое",
)


def calendar(value):
    Day.fromisoformat(value)
    return value


Date = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(calendar)]
Name = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
Minor = Annotated[int, Field(ge=-(2**63) + 1, le=2**63 - 1)]
Count = Annotated[Minor, Field(ge=0)]
Positive = Annotated[Minor, Field(gt=0)]
Hint = Literal[
    "expense",
    "refund",
    "income",
    "transfer",
    "card_payment",
    "loan_payment",
    "loan_received",
    "cash",
    "fee",
    "interest",
    "cashback",
    "savings",
    "investment",
    "unknown",
    "",
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_max_length=4096)


class Issue(Model):
    page: Positive | None
    row_no: Positive | None
    message: Annotated[str, Field(min_length=1)]


class Statement(Model):
    statement_id: Name
    source_label: Name
    account_id: Name
    bank: Name
    account_type: Literal["debit", "credit", "wallet"]
    currency: Literal["RUB"]
    period_start: Date
    period_end: Date
    period_basis: Literal["operation", "booking", "unknown"]
    pages: Positive
    exported_rows: Count
    printed_count: Count | None
    credits_minor: Count | None
    debits_minor: Count | None
    opening_minor: Minor | None
    closing_minor: Minor | None
    balance_basis: Literal["ledger", "debt", "unknown"]
    issues: list[Issue]


class Manifest(Model):
    schema_version: Literal["1.0", "1.1"]
    statements: list[Statement] = Field(min_length=1)


class Row(Model):
    statement_id: Name
    row_no: Positive
    page: Positive
    bank_tx_id: Annotated[str, Field(max_length=200)]
    date: Date
    date_basis: Literal["operation", "booking"]
    time: Annotated[str, Field(pattern=r"^((?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?)?$")]
    posted_date: Date | Literal[""]
    amount_minor: Minor
    currency: Literal["RUB"]
    raw_type: str
    description: Annotated[str, Field(min_length=1, pattern=r"\S")]
    balance_after_minor: Minor | None
    hint: Hint

    @field_validator("row_no", "page", "amount_minor", "balance_after_minor", mode="before")
    @classmethod
    def integer(cls, v, info):
        if v == "" and info.field_name == "balance_after_minor":
            return None
        if not re.fullmatch(r"[+-]?[0-9]{1,19}", v):
            raise ValueError()
        return int(v)


Suggestion = Annotated[str, Field(max_length=100)]


class SuggestedRow(Row):
    """Версия 1.1. Новые поля — предположения разбора, а не факты банка."""

    merchant: Suggestion
    category: Suggestion
    city: Suggestion


ROWS = {"1.0": Row, "1.1": SuggestedRow}
SUGGESTED = set(SuggestedRow.model_fields) - set(Row.model_fields)


def tidy(category):
    name = " ".join(category.split())
    return next((c for c in CATEGORIES if c.casefold() == name.casefold()), name)


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Повтор ключа JSON")
    return result


def errors(exc):
    return ", ".join(".".join(map(str, e["loc"])) for e in exc.errors()[:10])


def parse(transactions, statements):
    if "\x00" in transactions or "\x00" in statements:
        raise ValueError("Недопустимый нулевой символ")
    try:
        manifest = Manifest.model_validate(
            json.loads(statements.removeprefix("\ufeff"), object_pairs_hook=unique)
        )
    except ValidationError as exc:
        raise ValueError("Неверные поля JSON (нужна версия 1.0 или 1.1) — " + errors(exc)) from None
    except (ValueError, RecursionError):
        raise ValueError("Повреждён JSON или повтор ключа") from None
    docs = manifest.statements
    model = ROWS[manifest.schema_version]
    ids = {s.statement_id for s in docs}
    if len(ids) != len(docs):
        raise ValueError("Повтор statement_id")
    groups = defaultdict(list)
    reader = csv.reader(io.StringIO(transactions.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        header = next(reader, None)
        if header != list(model.model_fields):
            raise ValueError(
                "Проверьте заголовок CSV и порядок столбцов для версии " + manifest.schema_version
            )
        for n, values in enumerate(reader, 2):
            if len(values) != len(header):
                raise ValueError(f"CSV, запись {n} — неверное число столбцов")
            try:
                row = model.model_validate(dict(zip(header, values, strict=True)))
            except ValidationError as exc:
                raise ValueError(f"CSV, запись {n} — проверьте поля " + errors(exc)) from None
            if row.statement_id not in ids:
                raise ValueError(f"CSV, запись {n} — неизвестный statement_id")
            groups[row.statement_id].append(row)
    except csv.Error:
        raise ValueError(f"Ошибка формата CSV около строки {reader.line_num}") from None
    return manifest.schema_version, [
        (s, sorted(groups[s.statement_id], key=lambda r: r.row_no)) for s in docs
    ]


def reconcile(s, rows):
    errors = [f"Стр. {i.page or '?'}, строка {i.row_no or '?'} — {i.message}" for i in s.issues]
    warnings = []
    checks = []

    def check(title, expected, actual, unit="коп."):
        if expected is not None:
            checks.append(title)
            if actual != expected:
                errors.append(
                    f"{title} — ожидалось {expected}, получено {actual}, разница {actual - expected:+} {unit}"
                )

    if s.period_end < s.period_start:
        errors.append("Перепутаны границы периода")
    if s.period_basis == "unknown":
        warnings.append("Неизвестна основа периода")
    bank_ids = set()
    dates = []
    for n, r in enumerate(rows, 1):
        if r.row_no != n or r.page > s.pages or not r.amount_minor:
            errors.append(f"Запись {n} — проверьте нумерацию, страницу и ненулевую сумму")
        raw = r.raw_type.strip().casefold()
        if (
            r.amount_minor > 0
            and raw
            in ("оплата", "покупка", "оплата картой", "погашение займа", "снятие", "комиссия")
        ) or (
            r.amount_minor < 0
            and raw
            in ("зачисление", "возврат", "возврат покупки", "зарплата", "пополнение кредитки")
        ):
            errors.append(f"Строка {n} — знак суммы противоречит банковскому типу")
        if r.bank_tx_id:
            if not r.bank_tx_id.strip() or r.bank_tx_id in bank_ids:
                errors.append(f"Строка {n} — пустой или повторный банковский ID")
            bank_ids.add(r.bank_tx_id)
        if r.date_basis == "booking" and r.posted_date and r.date != r.posted_date:
            errors.append(f"Строка {n} — расходятся даты проводки")
        day = (
            r.date
            if s.period_basis == r.date_basis
            else r.posted_date
            if s.period_basis == "booking"
            else ""
        )
        if day:
            if not s.period_start <= day <= s.period_end:
                errors.append(f"Строка {n} — вне периода")
        elif s.period_basis != "unknown":
            warnings.append(f"Строка {n} — нет даты для проверки периода")
        dates.append(r.posted_date or r.date)
    credits = sum(max(r.amount_minor, 0) for r in rows)
    debits = sum(max(-r.amount_minor, 0) for r in rows)
    check("Выгружено", s.exported_rows, len(rows), "стр.")
    check("Напечатано", s.printed_count, len(rows), "стр.")
    check("Приход", s.credits_minor, credits)
    check("Списание", s.debits_minor, debits)
    balance = False
    if s.balance_basis == "ledger":
        balance = s.opening_minor is not None and s.closing_minor is not None
        if balance:
            check("Конечный остаток", s.closing_minor, s.opening_minor + credits - debits)

        def chain(order):
            delta = 0
            start = s.opening_minor
            for r in order:
                delta += r.amount_minor
                if r.balance_after_minor is not None:
                    if start is None:
                        start = r.balance_after_minor - delta
                    if start + delta != r.balance_after_minor:
                        return False
            return start is None or s.closing_minor is None or start + delta == s.closing_minor

        orders = []
        if dates == sorted(dates):
            orders.append(rows)
        if dates == sorted(dates, reverse=True):
            orders.append(reversed(rows))
        if any(r.balance_after_minor is not None for r in rows):
            if not orders:
                warnings.append("Неясен порядок остатков")
            elif not any(chain(order) for order in orders):
                errors.append("Не сходится цепочка остатков")
    verified = (s.credits_minor is not None and s.debits_minor is not None) or (
        balance and s.printed_count is not None
    )
    return dict(
        account=s.account_id,
        label=s.source_label,
        bank=s.bank,
        statement_id=s.statement_id,
        start=s.period_start,
        end=s.period_end,
        rows=len(rows),
        credits=credits,
        debits=debits,
        checks=checks,
        warnings=warnings,
        errors=errors,
        status="blocked" if errors else "verified" if verified else "unverified",
    )
