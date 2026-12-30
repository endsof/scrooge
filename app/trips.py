"""Поездки. Состав определяют даты, в базе хранятся границы и ручные исключения из этого правила."""

import json
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, Field

from .contract import Model, Positive

FORMAT = "%Y-%m-%dT%H:%M"


def minute(value):
    if datetime.strptime(value, FORMAT).strftime(FORMAT) != value:
        raise ValueError("Проверьте дату и время")
    return value


class Trip(Model):
    id: Positive | None = None
    name: str = Field(min_length=1, max_length=60)
    start: Annotated[str, AfterValidator(minute)]
    end: Annotated[str, AfterValidator(minute)]


class Mark(Model):
    trip: Positive
    tx: Positive
    member: bool


def load(db):
    result = {
        r["id"]: dict(r, marks={})
        for r in db.execute(
            "SELECT id,name,start,end FROM events WHERE cancelled IS NULL ORDER BY start DESC,id DESC"
        )
    }
    for r in db.execute("SELECT event,tx,status FROM event_members"):
        if r["event"] in result:
            result[r["event"]]["marks"][r["tx"]] = r["status"]
    return result


def moment(t):
    return t["date"] + "T" + t["time"][:5]


def inside(t, trip):
    # Без времени операция относится ко всему дню, в том числе к первому и последнему.
    if not t["time"]:
        return trip["start"][:10] <= t["date"] <= trip["end"][:10]
    return trip["start"] <= moment(t) <= trip["end"]


def belongs(t, trip):
    """Решение владельца важнее дат. Переводы и другие операции вне расходов в поездку не входят."""
    mark = trip["marks"].get(t["id"])
    return bool(t["net"]) and (mark == "included" or mark != "excluded" and inside(t, trip))


def log(db, trip, **value):
    db.execute(
        "INSERT INTO event_log(event,value) VALUES(?,?)",
        (trip, json.dumps(value, ensure_ascii=False)),
    )


def known(db, trip):
    trips = load(db)
    if trip not in trips:
        raise ValueError("Поездка не найдена")
    return trips[trip]


def save(db, trip):
    name = " ".join(trip.name.split())
    if not name:
        raise ValueError("Укажите название поездки")
    if trip.start > trip.end:
        raise ValueError("Конец поездки раньше начала")
    fields = (name, trip.start, trip.end)
    if trip.id:
        known(db, trip.id)
        db.execute("UPDATE events SET name=?,start=?,end=? WHERE id=?", (*fields, trip.id))
    else:
        sql = "INSERT INTO events(name,start,end) VALUES(?,?,?)"
        trip.id = db.execute(sql, fields).lastrowid
    log(db, trip.id, name=name, start=trip.start, end=trip.end)
    return trip.id


def delete(db, trip):
    known(db, trip)
    db.execute("UPDATE events SET cancelled=CURRENT_TIMESTAMP WHERE id=?", (trip,))
    log(db, trip, deleted=True)


def mark(db, change):
    trip = known(db, change.trip)
    found = db.execute("SELECT original FROM active WHERE tx=? ORDER BY source", (change.tx,))
    row = found.fetchone()
    if not row:
        raise ValueError("Операция не найдена")
    key = (change.trip, change.tx)
    db.execute("DELETE FROM event_members WHERE event=? AND tx=?", key)
    # Запись нужна, только если решение владельца расходится с датами.
    if change.member != inside(json.loads(row["original"]), trip):
        status = "included" if change.member else "excluded"
        db.execute("INSERT INTO event_members VALUES(?,?,?,'manual','')", (*key, status))
    log(db, change.trip, tx=change.tx, member=change.member)
