import hashlib
import json
import re
from collections import defaultdict
from datetime import date

from pydantic import Field

from . import aliases, trips
from .contract import Hint, Model, Positive, Suggestion, tidy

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


# Деньги перешли между картой или счётом и вкладом. Банки пишут это и латиницей.
DEPOSIT = re.compile(
    r"\bна вклад\b|\bсо? вклада\b|\b(?:открыти|пополнени|закрыти)\w+ вклада\b"
    r"|\b(?:karta\W*vklad|vklad\W*karta|карта\W*вклад|вклад\W*карта)\b"
)
# Банк прямо пишет о погашении. Кредитная карта сюда не относится, у неё свой тип.
LOAN = re.compile(
    r"\bпогашени\w+ (?:\w+ ){0,2}?(?:займ[ау]|рассрочк[еи]|кредит[ау])\b"
    r"|\bплат[её]ж\w* по (?:займу|рассрочке|кредиту)\b"
)
BANK = "Банковские поля"
HINT = "Подсказка импорта"
RULE = "Правило владельца"
OWNER = "Владелец"
SELF = "Перевод себе"
MONTHLY = "Повторяет платёж по кредиту"
MATCHED = "Найдена пара"
UNDO = "Отмена решения"
# Минут между сторонами перевода, при которых пара считается вероятной.
PAIR_MINUTES = 10
# То же для пары, которую приложение сводит без вопроса.
SAME_MINUTES = 5
# Дней, если номер счёта второй стороны прямо указан в операции. Межбанк бывает небыстрым.
PAIR_DAYS = 3
# Дней между соседними платежами по рассрочке. Срок сдвигают выходные и досрочное погашение.
MONTH = range(21, 41)


def labelled(t):
    """Вместо продавца в выписке стоит метка человека, телефона или счёта."""
    return bool(aliases.labels(t["source_name"]))


def by_transfer(t):
    """Деньги ушли или пришли переводом, поэтому получатель может быть человеком."""

    def moved(r):
        raw, text = (r[f].strip().casefold() for f in ("raw_type", "description"))
        return r["hint"] in TRANSFERS or "перевод" in text or bank_kind(raw, text, "") in TRANSFERS

    return any(moved(source["row"]) for source in t["sources"])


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
    text = raw + " · " + description
    # Чужой вклад и проценты по своему — не перекладывание собственных денег.
    if DEPOSIT.search(text) and "процент" not in text and not re.search(r"лицо|телефон", text):
        return "savings"
    if LOAN.search(text) and "процент" not in text and not re.search(r"лицо|телефон", text):
        return "loan_payment"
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
    elif kind in ("savings", "loan_payment") and hint == "transfer":
        pass  # Вклад и погашение займа — уточнение перевода, а не спор с ним.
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


def elsewhere(a, b):
    """Назван другой счёт владельца, а не вторая сторона. Отмена счёта не меняет."""
    named = a["to_accounts"] or b["to_accounts"]
    return bool(named) and a["account"] != b["account"] and not named_account(a, b)


def people(t):
    """Метки имён и телефонов в операции."""
    row = t["sources"][0]["row"]
    found = aliases.labels(row["description"] + row.get("merchant", ""))
    return {n for n in found if n.startswith(("ЛИЦО", "ТЕЛЕФОН"))}


def cancels(t):
    row = t["sources"][0]["row"]
    text = (row["raw_type"] + " " + row["description"]).casefold()
    return t["amount"] > 0 and ("отмен" in text or "возврат" in text)


def in_force(history):
    """Действующее решение. Отмена возвращает к тому, что было до отменённого решения."""
    order = {h["id"]: n for n, h in enumerate(history)}
    n = len(history) - 1
    while n >= 0 and history[n]["undoes"]:
        n = order[history[n]["undoes"]] - 1
    return history[n]["id"] if n >= 0 else None


def outward(t):
    """Название для внешней модели. Имя, данное владельцем человеку, остаётся в приложении."""
    return t["source_name"] if t["personal"] else t["merchant_name"]


def instalments(rows):
    """Платежи по рассрочке, которые банк назвал просто переводом.

    Основание — известный платёж по кредиту на ту же сумму с того же счёта примерно за месяц до
    или после. Найденный платёж сам становится основанием для следующего.
    """

    def suits(t, base):
        return (
            t["status"] == "unresolved"
            and t["origin"] != OWNER
            and t["kind"] in TRANSFERS | {"unknown"}
            # Встречная операция говорит о переводе между своими счетами.
            and not (t["candidates"] or t["to_accounts"] or t["to_self"])
            and not people(t)
            and (not t["named"] or t["merchant_key"] == base["merchant_key"])
        )

    def days(t):
        return date.fromisoformat(t["date"]).toordinal()

    groups = defaultdict(list)
    for t in rows.values():
        if t["amount"] < 0 and not t["pair"]:
            groups[t["account"], t["amount"]].append(t)
    for group in groups.values():
        queue = [t for t in group if t["kind"] == "loan_payment"]
        while queue:
            base = queue.pop()
            for side in (-1, 1):
                near = [
                    t
                    for t in group
                    if side * (days(t) - days(base)) in MONTH
                    and (t["kind"] == "loan_payment" or suits(t, base))
                ]
                # Два подходящих перевода за один месяц — вопрос владельцу.
                if len(near) == 1 and near[0]["kind"] != "loan_payment":
                    near[0].update(
                        kind="loan_payment", origin=MONTHLY, status="proposed", like=base["id"]
                    )
                    queue.append(near[0])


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
                trips=[],
                pair=None,
                # Платёж по кредиту, по которому узнан этот.
                like=None,
                candidates=[],
                # Операции, с которыми владелец разъединил пару. Сами они больше не сводятся.
                apart=[],
                history=[],
            )
        t = result[tx]
        if t["kind"] == "unknown":
            t["kind"], t["origin"] = classify(row)
        # Подсказку, которой нет в одной выписке, может дать другая с той же операцией.
        # В строках из прежних версий приложения этих полей может не быть совсем.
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
        t["source_name"] = t["merchant"]
        t["merchant_name"], category, kind, t["rule_keys"] = follow(
            active, t["merchant"] or t["description"]
        )
        t["merchant_key"] = merchant_key(t["merchant_name"])
        t["merchant"] = aliases.show(t["merchant_name"], known)
        # Заполнено, если владелец назвал операцию сам. Здесь остаётся прежнее название.
        t["renamed_from"] = ""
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
            t["history"].append(
                dict(
                    id=change["id"],
                    at=change["created"],
                    reason=change["reason"],
                    value=value,
                    undoes=value.get("undoes"),
                )
            )
    # Правило может дать человеку личное название. Название, известное из выписок, личным не считается.
    # Имя могло остаться без метки, поэтому человеком считается любой получатель перевода.
    given = {
        merchant_key(t["merchant_name"])
        for t in result.values()
        if labelled(t) or t["named"] and t["rule_keys"] and by_transfer(t)
    }
    given -= {merchant_key(t["source_name"]) for t in result.values() if not labelled(t)}
    for t in result.values():
        t["personal"] = merchant_key(t["merchant_name"]) in given
        t["decision"] = in_force(t["history"])
        # Отмена правки возвращает операцию под действие правил, а не замораживает их прошлый итог.
        if t["history"] and (value := t["history"][-1]["value"])["origin"] == OWNER:
            category, name = value["category"], value.get("name", "")
            t.update({f: value[f] for f in ("kind", "once", "origin", "status")})
            if category:
                t.update(category=category, category_from=OWNER)
            if name:
                t.update(renamed_from=t["merchant"], merchant=name, merchant_key=merchant_key(name))
    for (
        a,
        b,
    ) in db.execute("""SELECT a.tx,b.tx FROM link_members a JOIN link_members b ON a.link=b.link
        JOIN link_groups g ON a.link=g.id WHERE a.tx<>b.tx AND g.cancelled IS NULL
        AND g.kind IN ('own','reversal')"""):
        result[a].update(pair=b, kind="transfer", status="confirmed", origin="Подтверждена пара")
    for (
        a,
        b,
    ) in db.execute("""SELECT a.tx,b.tx FROM link_members a JOIN link_members b ON a.link=b.link
        JOIN link_groups g ON a.link=g.id WHERE a.tx<>b.tx AND g.cancelled IS NOT NULL"""):
        if a in result and b in result:
            result[a]["apart"].append(b)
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
    match(result, {n for n, r in known.items() if r["own"]})
    instalments(result)
    for trip in trips.load(db).values():
        for t in result.values():
            if trips.belongs(t, trip):
                t["trips"].append(trip["id"])
    return result


def match(rows, own):
    """Сводит явные пары без владельца. В базу они не пишутся, поэтому откату партии не мешают."""

    def obvious(a, b):
        """Списание a и приход b. Одной суммы, даты или имени владельца мало."""
        if OWNER in (a["origin"], b["origin"]):
            return False
        minutes = gap(a, b)
        # 00:00 банк может печатать, когда времени не знает.
        timed = minutes is not None and "00:00" not in (a["time"][:5], b["time"][:5])
        early = a["date"] > b["date"] or (timed and trips.moment(a) > trips.moment(b))
        close = timed and minutes <= SAME_MINUTES
        if a["account"] == b["account"]:
            # Отмена перевода. Имя получателя с обеих сторон должно быть одно.
            return close and people(a) == people(b)
        if (people(a) | people(b)) - own:
            return False
        if named_account(a, b):
            return close or not early
        # Получатель без метки тоже может быть человеком.
        return close and (a["to_self"] or b["to_self"] or not (a["named"] or b["named"]))

    while found := [
        p for p in clear_pairs(rows, True) if p["sure"] and obvious(rows[p["a"]], rows[p["b"]])
    ]:
        for p in found:
            for a, b in ((p["a"], p["b"]), (p["b"], p["a"])):
                rows[a].update(
                    pair=b, kind="transfer", status="proposed", origin=MATCHED, candidates=[]
                )
        for t in rows.values():
            t["candidates"] = [o for o in t["candidates"] if rows[o]["pair"] is None]


def clear_pairs(rows, strict=False):
    """Вероятные пары. Каждая сторона — единственный вариант для другой.

    Операции из более вероятной пары для остальных уже не вариант. strict оставляет их вариантом:
    эту пару владелец ещё не подтвердил, и сводить остальные без него рано.
    """
    free = {t["id"]: t for t in rows.values() if t["candidates"] and t["status"] != "confirmed"}
    found, taken = [], set()

    def collect(near, sure, why):
        options = {
            i: [
                o for o in t["candidates"] if o in free and o not in t["apart"] and near(t, free[o])
            ]
            for i, t in free.items()
        }
        for i, others in options.items():
            t = free[i]
            if t["amount"] < 0 and len(others) == 1 and options[others[0]] == [i]:
                other = free[others[0]]
                if taken & {i, other["id"]}:
                    continue
                if sure or t["date"] == other["date"]:
                    reason = why or ("назван другой счёт" if elsewhere(t, other) else "")
                    found.append(dict(a=i, b=other["id"], gap=gap(t, other), sure=sure, why=reason))
        taken.update(i for item in found for i in (item["a"], item["b"]))
        if not strict:
            for i in taken:
                free.pop(i, None)

    def close(a, b):
        minutes = gap(a, b)
        return minutes is not None and minutes <= PAIR_MINUTES and not elsewhere(a, b)

    collect(
        lambda a, b: named_account(a, b) and days_apart(a, b) <= PAIR_DAYS,
        True,
        "номер счёта совпал",
    )
    collect(close, True, "")
    collect(
        lambda a, b: (
            (a["to_self"] or b["to_self"]) and days_apart(a, b) <= 1 and not elsewhere(a, b)
        ),
        True,
        "получатель или отправитель — вы",
    )
    # Время не указано или расходится либо назван другой счёт. Такую пару владелец отмечает сам.
    collect(lambda a, b: days_apart(a, b) <= 1, False, "")
    return found


class Edit(Model):
    tx: Positive
    kind: Hint
    category: str = Field(max_length=100)
    name: str = Field(max_length=100, default="")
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
    previous["name"] = t["merchant"] if t["renamed_from"] else ""
    value = dict(
        kind=k,
        category=tidy(change.category),
        name=" ".join(change.name.split()),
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
    """Каждая отмена снимает ещё одно решение, пока операция не вернётся к выписке и правилам."""
    t = entries(db).get(tx)
    if not t or t["pair"] or not t["decision"]:
        raise ValueError("Нет доступного решения")
    found = db.execute("SELECT * FROM decisions WHERE id=?", (t["decision"],)).fetchone()
    value = json.loads(found["previous"]) | {"undoes": found["id"]}
    db.execute(
        "INSERT INTO decisions(tx,previous,value,reason) VALUES(?,?,?,?)",
        (tx, found["value"], json.dumps(value), UNDO),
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
    t = entries(db).get(tx)
    if t and t["origin"] == MATCHED:
        # Отменённая связь запоминает, что эту пару сводить не нужно.
        link = db.execute(
            "INSERT INTO link_groups(kind,cancelled) VALUES('own',CURRENT_TIMESTAMP)"
        ).lastrowid
        db.executemany("INSERT INTO link_members VALUES(?,?)", [(link, tx), (link, t["pair"])])
        return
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
