import json
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import Field

from .contract import Date, Hint, Model, Positive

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


def classify(r):
    raw = r["raw_type"].strip().casefold()
    hint = r["hint"]
    for kind, names in TYPES.items():
        salary = (
            kind == "income"
            and raw == "зачисление"
            and r["description"].strip().casefold() == "зарплата"
        )
        if (raw in names or salary) and hint in ("", "unknown", kind):
            if (kind in OUT and r["amount_minor"] > 0) or (kind in IN and r["amount_minor"] < 0):
                return "unknown"
            return kind
    if raw in ("сбп", "перевод", "пополнение кредитки") and hint in (
        "",
        "unknown",
        "transfer",
        "card_payment",
    ):
        return "card_payment" if hint == "card_payment" else "transfer"
    if raw in ("снятие", "снятие наличных"):
        return "cash"
    return "unknown"


def entries(db):
    result = {}
    for item in db.execute(
        "SELECT tx,original,manifest,batch,reason,json_extract(report,'$.status') AS status FROM active ORDER BY source"
    ):
        tx = item["tx"]
        row = json.loads(item["original"])
        s = json.loads(item["manifest"])
        if tx not in result:
            kind = classify(row)
            result[tx] = dict(
                id=tx,
                account=s["account_id"],
                bank=s["bank"],
                date=row["date"],
                time=row["time"],
                amount=row["amount_minor"],
                description=row["description"],
                kind=kind,
                category="",
                once=False,
                status="unresolved" if kind in TRANSFERS | {"cash", "unknown"} else "proposed",
                origin="Банковские поля",
                sources=[],
                events=[],
                pair=None,
                candidates=[],
                history=[],
            )
        result[tx]["sources"].append(
            dict(
                row=row,
                label=s["source_label"],
                batch=item["batch"],
                check=item["status"],
                reason=item["reason"],
            )
        )
    for change in db.execute("SELECT * FROM decisions ORDER BY id"):
        t = result.get(change["tx"])
        if t:
            value = json.loads(change["value"])
            t["history"].append(dict(at=change["created"], reason=change["reason"], value=value))
            t.update(value)
    for item in db.execute(
        "SELECT tx,name FROM event_members JOIN events ON event=id WHERE status='included'"
    ):
        if item["tx"] in result:
            result[item["tx"]]["events"].append(item["name"])
    for (
        a,
        b,
    ) in db.execute("""SELECT a.tx,b.tx FROM link_members a JOIN link_members b ON a.link=b.link
        JOIN link_groups g ON a.link=g.id WHERE a.tx<>b.tx AND g.cancelled IS NULL AND g.kind='own'"""):
        result[a].update(pair=b, kind="transfer", status="confirmed", origin="Подтверждена пара")
    possible = defaultdict(list)
    for t in result.values():
        t["net"] = -t["amount"] if t["kind"] in SPENDING else 0
        if t["pair"] is None and (
            t["kind"] in TRANSFERS
            or (t["kind"] == "unknown" and classify(t["sources"][0]["row"]) in TRANSFERS)
        ):
            possible[t["amount"]].append(t)
    for group in possible.values():
        for t in group:

            def distance(other, t=t):
                days = (date.fromisoformat(t["date"]) - date.fromisoformat(other["date"])).days

                def minutes(x):
                    return int(x[:2]) * 60 + int(x[3:5])

                if t["time"] and other["time"]:
                    return abs(days * 1440 + minutes(t["time"]) - minutes(other["time"]))
                return abs(days) * 1440 + 720

            t["candidates"] = [
                o["id"]
                for o in sorted(possible.get(-t["amount"], []), key=distance)
                if o["account"] != t["account"]
            ]
    return result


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
        category=change.category.strip(),
        once=change.once,
        origin="Владелец",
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


def pair(db, tx, other):
    rows = entries(db)
    if tx not in rows or other not in rows[tx]["candidates"]:
        raise ValueError("Нужны два свободных встречных перевода на разных счетах")
    link = db.execute("INSERT INTO link_groups(kind) VALUES('own')").lastrowid
    db.executemany("INSERT INTO link_members VALUES(?,?)", [(link, tx), (link, other)])


def unpair(db, tx):
    db.execute(
        """UPDATE link_groups SET cancelled=CURRENT_TIMESTAMP WHERE kind='own' AND cancelled IS NULL
        AND id IN (SELECT link FROM link_members WHERE tx=?)""",
        (tx,),
    )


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
            if r["kind"] == "income" and classify(r["sources"][0]["row"]) == "income"
        ),
        loan_payments=-total("loan_payment"),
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
        metrics=summary(selected, days),
        categories=categories,
        daily=daily,
    )
