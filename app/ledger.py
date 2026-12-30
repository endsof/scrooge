import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import Field

from . import aliases
from .contract import CATEGORIES, Date, Hint, Model, Positive, Suggestion, tidy

SPENDING = {"expense", "fee", "interest", "refund"}
OUT = {"expense", "fee", "interest", "loan_payment"}
IN = {"refund", "income", "cashback", "loan_received"}
TRANSFERS = {"transfer", "card_payment"}
TYPES = {
    "expense": ("оплата", "покупка", "оплата картой"),
    "refund": ("возврат", "возврат покупки"),
    "fee": ("комиссия",),
    "interest": ("проценты",),
    "loan_payment": ("погашение займа", "погашение кредита"),
    "income": ("зарплата", "зачисление зарплаты"),
    "cashback": ("кешбэк", "кэшбэк"),
    "loan_received": ("выдача кредита",),
    "savings": ("вклад",),
    "investment": ("инвестиции",),
}


BANK = "Банковские поля"
HINT = "Подсказка импорта"
RULE = "Правило владельца"
OWNER = "Владелец"
SELF = "Перевод себе"
# Минут между сторонами перевода, при которых пара считается вероятной.
PAIR_MINUTES = 10
# Дней, если номер счёта второй стороны прямо указан в операции. Межбанк бывает небыстрым.
PAIR_DAYS = 3


def fits(kind, amount):
    return not (kind in OUT and amount > 0 or kind in IN and amount < 0)


def bank_kind(raw, description, hint):
    """Тип по словам банка. Пусто, если банк назвал категорию, прочее или ничего."""
    for kind, names in TYPES.items():
        if raw in names:
            return kind
    if raw == "зачисление" and description == "зарплата":
        return "income"
    if "оплат" in raw or "покупк" in raw:
        return ""
    if "снятие" in raw or "наличн" in raw:
        return "cash"
    if any(word in raw for word in ("перевод", "сбп", "пополнен")):
        return "card_payment" if hint == "card_payment" else "transfer"
    return ""


def classify(r):
    """Возвращает тип и основание. Подсказка действует, только если не спорит с банком."""
    hint = "" if r["hint"] == "unknown" else r["hint"]
    kind = bank_kind(r["raw_type"].strip().casefold(), r["description"].strip().casefold(), hint)
    origin = BANK
    if not kind:
        kind, origin = hint or "unknown", HINT if hint else BANK
    elif kind == "transfer" and hint in ("savings", "investment"):
        kind, origin = hint, HINT
    elif kind != "cash" and hint and hint != kind and not {hint, kind} <= TRANSFERS:
        kind = "unknown"
    if not fits(kind, r["amount_minor"]):
        kind = "unknown"
    return kind, origin if kind != "unknown" else BANK


def merchant_key(text):
    words = re.sub(r"[\W_]+", " ", text.casefold().replace("ё", "е")).split()
    return " ".join(words) or text.strip().casefold()


def rules(db):
    return {
        r["merchant_key"]: dict(r)
        for r in db.execute("SELECT * FROM rules WHERE cancelled IS NULL ORDER BY id")
    }


def follow(active, name):
    """Проходит по переименованиям. Правило итогового имени важнее правила исходного."""
    category = kind = ""
    seen = []
    while (key := merchant_key(name)) in active and key not in seen:
        seen.append(key)
        rule = active[key]
        name = rule["merchant"] or name
        category = rule["category"] or category
        kind = rule["kind"] or kind
    return name, category, kind, seen


def gap(a, b):
    """Минуты между операциями или None, если у одной из них нет времени."""
    if not a["time"] or not b["time"]:
        return None

    def minutes(t):
        day = date.fromisoformat(t["date"]).toordinal()
        return day * 1440 + int(t["time"][:2]) * 60 + int(t["time"][3:5])

    return abs(minutes(a) - minutes(b))


def days_apart(a, b):
    return abs((date.fromisoformat(a["date"]) - date.fromisoformat(b["date"])).days)


def named_account(a, b):
    """В описании одной стороны назван счёт или карта другой."""
    return b["account"] in a["to_accounts"] or a["account"] in b["to_accounts"]


def cancels(t):
    row = t["sources"][0]["row"]
    text = (row["raw_type"] + " " + row["description"]).casefold()
    return t["amount"] > 0 and ("отмен" in text or "возврат" in text)


def entries(db, active=None):
    active = rules(db) if active is None else active
    known = aliases.load(db)
    result = {}
    for item in db.execute(
        "SELECT tx,original,manifest,batch,reason,json_extract(report,'$.status') AS status FROM active ORDER BY source"
    ):
        tx = item["tx"]
        row = json.loads(item["original"])
        s = json.loads(item["manifest"])
        if tx not in result:
            result[tx] = dict(
                id=tx,
                account=s["account_id"],
                bank=s["bank"],
                date=row["date"],
                time=row["time"],
                amount=row["amount_minor"],
                description=row["description"],
                kind="unknown",
                category="",
                category_from="",
                merchant="",
                city="",
                once=False,
                origin=BANK,
                sources=[],
                events=[],
                pair=None,
                candidates=[],
                history=[],
            )
        t = result[tx]
        if t["kind"] == "unknown":
            t["kind"], t["origin"] = classify(row)
        # В версии 1.0 подсказок нет, их может дать повторная выгрузка новой версии.
        for field in ("merchant", "category", "city"):
            t[field] = t[field] or " ".join(row.get(field, "").split())
        t["sources"].append(
            dict(
                row=row,
                label=s["source_label"],
                batch=item["batch"],
                check=item["status"],
                reason=item["reason"],
            )
        )
    for t in result.values():
        found = [known[n] for n in aliases.labels(t["description"] + t["merchant"]) if n in known]
        # Своя карта в описании обычной покупки ничего не говорит о переводе.
        t["to_accounts"] = sorted({n["account"] for n in found if n["account"]} - {t["account"]})
        t["to_self"] = any(n["own"] and not n["account"] for n in found)
        t["category"] = tidy(t["category"])
        t["category_from"] = HINT if t["category"] else ""
        t["status"] = "unresolved" if t["kind"] in TRANSFERS | {"cash", "unknown"} else "proposed"
        if t["kind"] in TRANSFERS and (t["to_accounts"] or t["to_self"]):
            t.update(origin=SELF, status="proposed")
        t["named"] = bool(t["merchant"])
        t["merchant_name"], category, kind, t["rule_keys"] = follow(
            active, t["merchant"] or t["description"]
        )
        t["merchant_key"] = merchant_key(t["merchant_name"])
        t["merchant"] = aliases.show(t["merchant_name"], known)
        t["description"] = aliases.show(t["description"], known)
        if category:
            t.update(category=category, category_from=RULE)
        # Общее описание вроде «Перевод» не определяет получателя, поэтому нужен продавец.
        if kind and t["named"] and fits(kind, t["amount"]):
            t.update(kind=kind, origin=RULE, status="proposed")
    for change in db.execute("SELECT * FROM decisions ORDER BY id"):
        t = result.get(change["tx"])
        if t:
            value = json.loads(change["value"])
            t["history"].append(dict(at=change["created"], reason=change["reason"], value=value))
    for t in result.values():
        # Отмена правки возвращает операцию под действие правил, а не замораживает их прошлый итог.
        if t["history"] and (value := t["history"][-1]["value"])["origin"] == OWNER:
            category = value["category"]
            t.update(value, category=category or t["category"])
            if category:
                t["category_from"] = OWNER
    for item in db.execute(
        "SELECT tx,name FROM event_members JOIN events ON event=id WHERE status='included'"
    ):
        if item["tx"] in result:
            result[item["tx"]]["events"].append(item["name"])
    for (
        a,
        b,
    ) in db.execute("""SELECT a.tx,b.tx FROM link_members a JOIN link_members b ON a.link=b.link
        JOIN link_groups g ON a.link=g.id WHERE a.tx<>b.tx AND g.cancelled IS NULL
        AND g.kind IN ('own','reversal')"""):
        result[a].update(pair=b, kind="transfer", status="confirmed", origin="Подтверждена пара")
    possible = defaultdict(list)
    for t in result.values():
        t["net"] = -t["amount"] if t["kind"] in SPENDING else 0
        if t["pair"] is None and (
            t["kind"] in TRANSFERS
            or (t["kind"] == "unknown" and classify(t["sources"][0]["row"])[0] in TRANSFERS)
        ):
            possible[t["amount"]].append(t)
    for group in possible.values():
        for t in group:

            def distance(other, t=t):
                minutes = gap(t, other)
                return days_apart(t, other) * 1440 + 720 if minutes is None else minutes

            t["candidates"] = [
                o["id"]
                for o in sorted(possible.get(-t["amount"], []), key=distance)
                if o["account"] != t["account"] or cancels(t) or cancels(o)
            ]
    return result


def clear_pairs(rows):
    """Пары для общего подтверждения. Каждая сторона — единственный вариант для другой."""
    free = {t["id"]: t for t in rows.values() if t["candidates"] and t["status"] != "confirmed"}
    found = []

    def collect(near, sure, why):
        options = {
            i: [o for o in t["candidates"] if o in free and near(t, free[o])]
            for i, t in free.items()
        }
        for i, others in options.items():
            t = free[i]
            if t["amount"] < 0 and len(others) == 1 and options[others[0]] == [i]:
                other = free[others[0]]
                if sure or t["date"] == other["date"]:
                    found.append(dict(a=i, b=other["id"], gap=gap(t, other), sure=sure, why=why))
        for item in found:
            free.pop(item["a"], None)
            free.pop(item["b"], None)

    def close(a, b):
        minutes = gap(a, b)
        return minutes is not None and minutes <= PAIR_MINUTES

    collect(
        lambda a, b: named_account(a, b) and days_apart(a, b) <= PAIR_DAYS,
        True,
        "номер счёта совпал",
    )
    collect(close, True, "")
    collect(
        lambda a, b: (a["to_self"] or b["to_self"]) and days_apart(a, b) <= 1,
        True,
        "получатель или отправитель — вы",
    )
    # Время не указано или расходится. Такую пару владелец отмечает сам.
    collect(lambda a, b: days_apart(a, b) <= 1, False, "")
    return found


class Edit(Model):
    tx: Positive
    kind: Hint
    category: str = Field(max_length=100)
    once: bool
    reason: str = Field(max_length=300, default="")


def edit(db, change):
    t = entries(db).get(change.tx)
    if not t or t["pair"]:
        raise ValueError("Операция недоступна или уже связана")
    k = change.kind
    if (
        not k
        or (k in OUT and t["amount"] > 0)
        or (k in IN and t["amount"] < 0)
        or (change.once and k != "expense")
    ):
        raise ValueError("Проверьте знак суммы и тип операции")
    previous = {key: t[key] for key in ("kind", "category", "once", "origin", "status")}
    value = dict(
        kind=k,
        category=tidy(change.category),
        once=change.once,
        origin=OWNER,
        status="unresolved" if k == "unknown" else "confirmed",
    )
    db.execute(
        "INSERT INTO decisions(tx,previous,value,reason) VALUES(?,?,?,?)",
        (
            change.tx,
            json.dumps(previous),
            json.dumps(value),
            change.reason.strip() or "Ручное уточнение",
        ),
    )


def undo(db, tx):
    t = entries(db).get(tx)
    if not t or t["pair"] or not t["history"]:
        raise ValueError("Нет доступного решения")
    db.execute(
        """INSERT INTO decisions(tx,previous,value,reason)
        SELECT tx,value,previous,'Отмена решения' FROM decisions WHERE tx=? ORDER BY id DESC LIMIT 1""",
        (tx,),
    )


def pair_all(db, pairs):
    rows = entries(db)
    used = [tx for couple in pairs for tx in couple]
    if (
        not pairs
        or len(set(used)) != len(used)
        or any(a not in rows or b not in rows[a]["candidates"] for a, b in pairs)
    ):
        raise ValueError("Нужны два свободных встречных перевода, каждый только в одной паре")
    for a, b in pairs:
        kind = "own" if rows[a]["account"] != rows[b]["account"] else "reversal"
        link = db.execute("INSERT INTO link_groups(kind) VALUES(?)", (kind,)).lastrowid
        db.executemany("INSERT INTO link_members VALUES(?,?)", [(link, a), (link, b)])
        if kind == "own":
            # Подтверждённая пара показывает, какие имена, телефоны и счета принадлежат владельцу.
            learn(db, rows[a], rows[b]["account"])
            learn(db, rows[b], rows[a]["account"])


def learn(db, t, other):
    known = aliases.load(db)
    row = t["sources"][0]["row"]
    names = aliases.labels(row["description"] + row.get("merchant", "")) & known.keys()
    # Длинные номера бывают номерами операций. Свои счета и договоры известны из заголовков.
    fresh = [n for n in names if not known[n]["own"] and known[n]["kind"] in ("ЛИЦО", "ТЕЛЕФОН")]
    aliases.assign(db, fresh, other)


def pair(db, tx, other):
    pair_all(db, [(tx, other)])


def unpair(db, tx):
    db.execute(
        """UPDATE link_groups SET cancelled=CURRENT_TIMESTAMP WHERE kind IN ('own','reversal') AND cancelled IS NULL
        AND id IN (SELECT link FROM link_members WHERE tx=?)""",
        (tx,),
    )


class Rule(Model):
    merchant_key: str = Field(min_length=1)
    merchant: Suggestion = ""
    category: Suggestion = ""
    kind: Hint = ""
    remove: bool = False
    token: str = ""


def plan(db, change):
    """Показывает, что изменит правило. Ничего не записывает."""
    active = rules(db)
    key = merchant_key(change.merchant_key)
    rule = dict(
        merchant=" ".join(change.merchant.split()),
        category=tidy(change.category),
        kind=change.kind,
    )
    updated = {k: v for k, v in active.items() if k != key}
    if change.remove:
        if key not in active:
            raise ValueError("Правило уже удалено")
    else:
        if not any(rule.values()):
            raise ValueError("Укажите название, категорию или назначение")
        if rule["kind"] == "unknown":
            raise ValueError("Правило не может задать неизвестное назначение")
        updated[key] = rule
        if merchant_key(rule["merchant"]) != key and key in follow(updated, rule["merchant"])[3]:
            raise ValueError("Эти продавцы уже объединены. Сначала удалите прежнее правило")
    before, after = entries(db, active), entries(db, updated)
    fields = ("merchant", "category", "kind")
    changes = [
        dict(
            id=i,
            date=t["date"],
            account=t["account"],
            description=t["description"],
            amount=t["amount"],
            before={f: before[i][f] for f in fields},
            after={f: t[f] for f in fields},
        )
        for i, t in after.items()
        if any(before[i][f] != t[f] for f in fields)
    ]
    changes.sort(key=lambda c: c["date"], reverse=True)
    kept = sum(
        bool(t["history"]) and t["history"][-1]["value"]["origin"] == OWNER
        for t in after.values()
        if key in t["rule_keys"]
    )
    return dict(
        merchant_key=key,
        rule=None if change.remove else rule,
        changes=changes,
        kept=kept,
        delta=sum(t["net"] for t in after.values()) - sum(t["net"] for t in before.values()),
        token=hashlib.sha256(
            json.dumps([key, change.remove, rule, changes], sort_keys=True).encode()
        ).hexdigest(),
    )


def save_rule(db, change):
    result = plan(db, change)
    if result["token"] != change.token:
        raise ValueError("Данные изменились. Посмотрите изменения ещё раз")
    key, rule = result["merchant_key"], result["rule"]
    db.execute(
        """UPDATE rules SET cancelled=CURRENT_TIMESTAMP
        WHERE merchant_key=? AND cancelled IS NULL""",
        (key,),
    )
    if rule:
        db.execute(
            "INSERT INTO rules(merchant_key,merchant,category,kind) VALUES(?,?,?,?)",
            (key, rule["merchant"], rule["category"], rule["kind"]),
        )


def shown_key(key, known):
    name = next(iter(aliases.labels(key.upper())), "")
    return known[name]["shown"] if name in known else key


class Filters(Model):
    start: Date | None = None
    end: Date | None = None
    account: str = ""
    without_once: bool = False
    without_events: bool = False


def ratio(amount, count):
    if not count:
        return None
    return int((Decimal(amount) / count).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def summary(rows, days):
    payments = sorted(-r["amount"] for r in rows if r["kind"] == "expense")
    n = len(payments)
    net = sum(r["net"] for r in rows)

    def total(kind):
        return sum(r["amount"] for r in rows if r["kind"] == kind)

    return dict(
        unique_transactions=len(rows),
        credits=sum(max(0, r["amount"]) for r in rows),
        debits=sum(max(0, -r["amount"]) for r in rows),
        purchases=n,
        gross_purchases=sum(payments),
        refunds=total("refund"),
        net_expenses=net,
        per_day=ratio(net, days),
        median_purchase=ratio(payments[(n - 1) // 2] + payments[n // 2], 2) if n else None,
        salary=sum(
            r["amount"]
            for r in rows
            if r["kind"] == "income" and classify(r["sources"][0]["row"]) == ("income", BANK)
        ),
        loan_payments=-total("loan_payment"),
        by_hint=sum(r["net"] for r in rows if r["origin"] == HINT),
        unresolved_outgoing=sum(
            -r["amount"] for r in rows if r["status"] == "unresolved" and r["amount"] < 0
        ),
    )


def dashboard(db, f):
    batches = []
    coverage = defaultdict(list)
    for b in db.execute("SELECT * FROM batches ORDER BY id DESC"):
        docs = [
            json.loads(r[0])
            for r in db.execute("SELECT report FROM statements WHERE batch=?", (b["id"],))
        ]
        batches.append(
            dict(
                id=b["id"],
                created=b["created"],
                rolled_back=b["rolled_back"],
                reason=b["reason"],
                documents=docs,
            )
        )
        if not b["rolled_back"]:
            for doc in docs:
                coverage[doc["account"]].append([doc["start"], doc["end"], doc["status"]])
    rows = entries(db)
    bounds = [d for group in coverage.values() for interval in group for d in interval[:2]] + [
        t["date"] for t in rows.values()
    ]
    start = f.start or min(bounds, default=f.end)
    end = f.end or max(bounds, default=f.start)
    if start and end and start > end and not (f.start and f.end):
        start = end = f.start or f.end
    if start and end and start > end:
        raise ValueError("Проверьте границы периода")
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 if start and end else 0
    covered = {}
    for account, group in coverage.items():
        cursor = date.fromisoformat(start).toordinal()
        stop = date.fromisoformat(end).toordinal()
        count = 0
        for a, b, _ in sorted(group):
            lo = max(cursor, date.fromisoformat(a).toordinal())
            hi = min(stop, date.fromisoformat(b).toordinal())
            if hi >= lo:
                count += hi - lo + 1
                cursor = hi + 1
        covered[account] = count
    selected = []
    categories = defaultdict(int)
    daily = defaultdict(int)
    for t in rows.values():
        t["selected"] = (not f.account or t["account"] == f.account) and start <= t["date"] <= end
        t["excluded"] = (f.without_once and t["once"]) or (f.without_events and bool(t["events"]))
        if t["selected"] and not t["excluded"]:
            selected.append(t)
            if t["net"]:
                categories[t["category"] or "Без категории"] += t["net"]
                daily[t["date"]] += t["net"]
    return dict(
        period=[start, end],
        days=days,
        coverage=coverage,
        covered=covered,
        batches=batches,
        rows=list(rows.values()),
        clear_pairs=clear_pairs(rows),
        aliases=[
            dict(
                name=name,
                kind=r["kind"],
                shown=r["shown"],
                own=bool(r["own"]),
                account=r["account"],
            )
            for name, r in aliases.load(db).items()
        ],
        rules=[
            {f: r[f] for f in ("id", "merchant_key", "merchant", "category", "kind", "created")}
            | {"title": shown_key(r["merchant_key"], aliases.load(db))}
            for r in rules(db).values()
        ],
        known_categories=sorted(
            set(CATEGORIES) | {t["category"] for t in rows.values() if t["category"]}
        ),
        metrics=summary(selected, days),
        categories=categories,
        daily=daily,
    )
