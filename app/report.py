"""Показатели экранов. Тип и вклад каждой операции в расходы определяет ledger.py."""

import json
from bisect import bisect_right
from calendar import monthrange
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import aliases, trips
from .contract import CATEGORIES, Date, Model, Positive
from .ledger import BANK, HINT, classify, clear_pairs, entries, rules

# Больше столбцов на графике не различить.
BARS = 130
TOP = 5
NO_CATEGORY = "Без категории"


def shown_key(key, known):
    name = next(iter(aliases.labels(key.upper())), "")
    return known[name]["shown"] if name in known else key


class Filters(Model):
    start: Date | None = None
    end: Date | None = None
    account: str = ""
    without: list[Positive] = []
    without_trips: list[Positive] = []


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
        average_purchase=ratio(sum(payments), n),
        days_with_purchases=len({r["date"] for r in rows if r["kind"] == "expense"}),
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


def length(start, end):
    return date.fromisoformat(end).toordinal() - date.fromisoformat(start).toordinal() + 1


def spans(start, end, grain):
    """Отрезки периода подряд. Недели считаются от его начала, крайние отрезки бывают короче."""
    lo, stop = (date.fromisoformat(d).toordinal() for d in (start, end))
    result = []
    while lo <= stop:
        day = date.fromordinal(lo)
        rest = monthrange(day.year, day.month)[1] - day.day + 1
        hi = min(lo + dict(day=1, week=7, month=rest)[grain] - 1, stop)
        result.append((day.isoformat(), date.fromordinal(hi).isoformat()))
        lo = hi + 1
    return result


def split(rows, cuts, field="net"):
    """Сумма операций в каждом отрезке."""
    starts = [lo for lo, _ in cuts]
    totals = [0] * len(cuts)
    for r in rows:
        totals[bisect_right(starts, r["date"]) - 1] += r[field]
    return totals


def series(rows, start, end):
    result = {}
    for grain, days in (("day", 1), ("week", 7), ("month", 28)):
        cuts = spans(start, end, grain) if length(start, end) <= BARS * days else []
        totals = split(rows, cuts) if cuts else []
        result[grain] = [
            dict(start=lo, end=hi, net=net) for (lo, hi), net in zip(cuts, totals, strict=True)
        ]
    return result


def grouped(rows, *fields):
    groups = defaultdict(list)
    for r in rows:
        groups[tuple(r[f] for f in fields)].append(r)
    return groups


def by_category(rows):
    groups = defaultdict(list)
    for r in rows:
        if r["net"]:
            groups[r["category"] or NO_CATEGORY].append(r)
    return groups


def shares(rows):
    """Категории по сумме до возвратов. share — доля в десятых процента."""
    result = [
        dict(
            name=name,
            net=sum(r["net"] for r in group),
            gross=sum(max(0, r["net"]) for r in group),
        )
        for name, group in by_category(rows).items()
    ]
    whole = sum(c["gross"] for c in result)
    for c in result:
        c["share"] = ratio(c["gross"] * 1000, whole)
    return sorted(result, key=lambda c: (-c["gross"], c["name"]))


def merchants(rows):
    result = [
        dict(
            key=key,
            name=group[0]["merchant"],
            count=len(group),
            gross=-sum(r["amount"] for r in group),
        )
        for (key,), group in grouped(
            (r for r in rows if r["kind"] == "expense"), "merchant_key"
        ).items()
    ]
    return sorted(result, key=lambda m: (-m["gross"], m["name"]))


def oneoffs(rows):
    """Крупнейшие покупки от десяти медиан, если у продавца такая покупка одна, и отмеченные владельцем."""
    paid = [r for r in rows if r["kind"] == "expense"]
    if not paid:
        return []
    large = 10 * summary(paid, 0)["median_purchase"]
    groups = grouped((r for r in paid if -r["amount"] >= large), "merchant_key").values()
    found = sorted((g[0] for g in groups if len(g) == 1), key=lambda r: r["amount"])[:TOP]
    ids = {r["id"] for r in found} | {r["id"] for r in paid if r["once"]}
    return [r["id"] for r in sorted(paid, key=lambda r: r["amount"]) if r["id"] in ids]


def recurring(rows):
    """Одинаковая сумма у одного продавца минимум в три разных дня."""
    result = []
    paid = (r for r in rows if r["kind"] == "expense")
    for (key, amount), group in grouped(paid, "merchant_key", "amount").items():
        days = sorted({r["date"] for r in group})
        if len(days) >= 3:
            result.append(
                dict(
                    key=key,
                    name=group[0]["merchant"],
                    amount=amount,
                    count=len(group),
                    dates=days,
                    total=-amount * len(group),
                )
            )
    return sorted(result, key=lambda r: (-r["total"], r["name"]))


def loans(rows, cuts):
    """Платежи по займам и погашения кредиток без подтверждённой второй стороны."""
    paid = (
        r
        for r in rows
        if r["kind"] in ("loan_payment", "card_payment") and r["amount"] < 0 and not r["pair"]
    )
    result = []
    for (bank, kind), group in grouped(paid, "bank", "kind").items():
        cells = [-v for v in split(group, cuts, "amount")]
        result.append(dict(bank=bank, kind=kind, count=len(group), cells=cells, total=sum(cells)))
    return sorted(result, key=lambda r: (-r["total"], r["bank"]))


def comparable(cuts, chosen):
    """Выбранный или последний месяц и предыдущий, у неполного месяца — за те же числа."""
    i = cuts.index(chosen) if chosen in cuts else len(cuts) - 1
    if i < 1 or not cuts[i - 1][0].endswith("-01"):
        return None
    before, after = cuts[i - 1], cuts[i]
    last = date.fromisoformat(after[1])
    if last.day == monthrange(last.year, last.month)[1]:
        return before, after
    day = min(before[1][8:], after[1][8:])
    return (before[0], before[0][:8] + day), (after[0], after[0][:8] + day)


def matched(cuts, chosen, coverage):
    """Отрезки для сравнения. Ноль в месяце без выписок не значит, что трат не было."""
    periods = comparable(cuts, chosen)
    return periods if periods and all(loaded(coverage, *period) for period in periods) else None


def gaps(coverage, periods):
    """Счета, выписки которых покрывают не все сравниваемые дни."""
    return sorted(
        account
        for account, group in coverage.items()
        if any(covered_days(group, lo, hi) < length(lo, hi) for lo, hi in periods)
    )


def comparison(rows, cuts, chosen, coverage):
    periods = matched(cuts, chosen, coverage)
    if not periods:
        return None
    totals = [
        {
            name: sum(r["net"] for r in group)
            for name, group in by_category(r for r in rows if lo <= r["date"] <= hi).items()
        }
        for lo, hi in periods
    ]
    was, now = (sum(t.values()) for t in totals)
    moves = [
        dict(name=name, was=a, now=b, change=b - a)
        for name in totals[0].keys() | totals[1].keys()
        for a, b in [[t.get(name, 0) for t in totals]]
    ]
    moves.sort(key=lambda m: (-abs(m["change"]), m["name"]))
    return dict(
        before=dict(start=periods[0][0], end=periods[0][1], net=was),
        after=dict(start=periods[1][0], end=periods[1][1], net=now),
        change=now - was,
        percent=ratio(abs(now - was) * 1000, was) if was > 0 else None,
        up=[m for m in moves if m["change"] > 0][:3],
        down=[m for m in moves if m["change"] < 0][:3],
        gaps=gaps(coverage, periods),
    )


def loaded(coverage, start, end):
    """Есть ли за период хоть одна выписка. Ноль расходов и нет данных — не одно и то же."""
    return any(covered_days(group, start, end) for group in coverage.values())


def covered_days(group, start, end):
    """Сколько дней периода покрыто выписками счёта."""
    cursor = date.fromisoformat(start).toordinal()
    stop = date.fromisoformat(end).toordinal()
    count = 0
    for a, b, _ in sorted(group):
        lo = max(cursor, date.fromisoformat(a).toordinal())
        hi = min(stop, date.fromisoformat(b).toordinal())
        if hi >= lo:
            count += hi - lo + 1
            cursor = hi + 1
    return count


def journey(trip, rows):
    """Вся стоимость поездки. Выбранные в обзоре даты и счёт на неё не действуют."""
    first, last = trip["start"][:10], trip["end"][:10]
    members = [r for r in rows if trip["id"] in r["trips"]]
    during = [r for r in members if trips.inside(r, trip)]
    aside = [r for r in members if not trips.inside(r, trip)]
    unclear = [
        r for r in rows if r["status"] == "unresolved" and r["amount"] < 0 and trips.inside(r, trip)
    ]
    return dict(
        {f: trip[f] for f in ("id", "name", "start", "end")},
        days=length(first, last),
        metrics=summary(members, length(first, last)),
        before=sum(r["net"] for r in aside if trips.moment(r) < trip["start"]),
        during=sum(r["net"] for r in during),
        after=sum(r["net"] for r in aside if trips.moment(r) > trip["end"]),
        categories=shares(members),
        series=series(during, first, last),
        removed=[r["id"] for r in rows if r["net"] and trip["marks"].get(r["id"]) == "excluded"],
        unclear=[r["id"] for r in unclear],
        unresolved_outgoing=-sum(r["amount"] for r in unclear),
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
    days = length(start, end) if start and end else 0
    selected = []
    # Таблицы по месяцам охватывают все выписки, выбранные даты на них не действуют.
    everything = []
    for t in rows.values():
        t["selected"] = (not f.account or t["account"] == f.account) and start <= t["date"] <= end
        t["excluded"] = t["id"] in f.without or bool({*t["trips"]} & {*f.without_trips})
        if t["excluded"] or (f.account and t["account"] != f.account):
            continue
        everything.append(t)
        if t["selected"]:
            selected.append(t)
    cuts = spans(min(bounds), max(bounds), "month") if bounds else []
    own = {a: group for a, group in coverage.items() if not f.account or a == f.account}
    months = []
    for lo, hi in cuts:
        m = summary([t for t in everything if lo <= t["date"] <= hi], length(lo, hi))
        months.append(
            dict(start=lo, end=hi, days=length(lo, hi), loaded=loaded(own, lo, hi))
            | {k: m[k] for k in ("purchases", "net_expenses", "per_day")}
        )
    matrix = [
        dict(name=name, cells=split(group, cuts), total=sum(t["net"] for t in group))
        for name, group in by_category(everything).items()
    ]
    return dict(
        period=[start, end],
        days=days,
        coverage=coverage,
        covered={a: covered_days(group, start, end) for a, group in coverage.items()},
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
        categories=shares(selected),
        leaders=[c["name"] for c in shares(rows.values())[:TOP]],
        series=series(selected, start, end) if days else {},
        merchants=merchants(selected),
        months=months,
        matrix=sorted(matrix, key=lambda c: (-c["total"], c["name"])),
        comparison=comparison(everything, cuts, (start, end), own),
        oneoffs=oneoffs(rows.values()),
        recurring=recurring(everything),
        loans=loans(everything, cuts),
        trips=[journey(trip, rows.values()) for trip in trips.load(db).values()],
    )
