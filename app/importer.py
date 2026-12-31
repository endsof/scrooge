import hashlib
import json
from collections import defaultdict

from pydantic import BaseModel, Field

from .contract import CATEGORIES, SUGGESTED, parse, reconcile, tidy


class Upload(BaseModel):
    transactions: str
    statements: str
    choices: dict[str, int] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=500)
    token: str = ""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def revision(db):
    return tuple(
        db.execute("""SELECT
        (SELECT count(*) FROM batches),(SELECT count(rolled_back) FROM batches),
        (SELECT count(*) FROM decisions),(SELECT count(*) FROM link_groups),
        (SELECT count(cancelled) FROM link_groups)""").fetchone()
    )


class Index:
    def __init__(self, db):
        self.by_id = {}
        self.by_value = defaultdict(dict)
        self.ids = {}
        self.neighbors = {}
        self.last = {}
        for item in db.execute(
            """SELECT tx,account,original,statement FROM active JOIN transactions ON transactions.id=active.tx
            ORDER BY source"""
        ):
            self.add(item["account"], item["tx"], json.loads(item["original"]), item["statement"])

    def add(self, account, tx, row, section):
        previous = self.last.get(section)
        self.neighbors[tx] = [previous, None]
        if previous is not None:
            self.neighbors[previous][1] = tx
        self.last[section] = tx
        if row["bank_tx_id"]:
            self.by_id[account, row["bank_tx_id"]] = tx
            self.ids[tx] = row["bank_tx_id"]
        self.by_value[account, row["date"], row["amount_minor"]][tx] = row

    def match(self, account, row, used, key, choices, report, neighbors):
        candidates = self.by_value[account, row["date"], row["amount_minor"]]
        bank_id = row["bank_tx_id"]
        known = self.by_id.get((account, bank_id))
        if known:
            if known not in candidates or known in used:
                report["errors"].append(
                    f"Строка {row['row_no']} — конфликт даты, суммы или повтор банковского ID"
                )
            return known
        options = []
        for tx, other in candidates.items():
            if tx in used or (bank_id and tx in self.ids):
                continue
            # Сходство только упорядочивает варианты, решение остаётся владельцу.
            common = [
                label
                for field, label in (
                    ("time", "время"),
                    ("description", "описание"),
                    ("balance_after_minor", "остаток"),
                    ("row_no", "позиция"),
                )
                if row[field] not in ("", None) and row[field] == other[field]
            ]
            for adjacent, expected in zip(self.neighbors[tx], neighbors, strict=True):
                if adjacent is not None and expected and self.ids.get(adjacent) == expected:
                    common.append("соседняя строка")
                    break
            options.append(dict(tx=tx, row=other, common=common))
        if not options:
            return 0
        options.sort(key=lambda c: -len(c["common"]))
        answer = choices.get(key)
        if answer != 0 and not any(c["tx"] == answer for c in options):
            answer = None
        report["questions"].append(dict(key=key, row=row, options=options, answer=answer))
        return answer


def known_categories(db):
    return set(CATEGORIES) | {
        tidy(r[0])
        for r in db.execute(
            """SELECT category FROM rules WHERE cancelled IS NULL
            UNION SELECT json_extract(value,'$.category') FROM decisions
            UNION SELECT json_extract(original,'$.category') FROM active"""
        )
        if r[0]
    }


def suggestion_warnings(rows, known):
    spending = [r for r in rows if r.hint in ("expense", "refund")]
    for field, title in (("merchant", "продавца"), ("category", "категории")):
        missing = sum(not getattr(r, field).strip() for r in spending)
        if missing:
            yield f"Нет {title} у {missing} из {len(spending)} покупок и возвратов"
    new = sorted({tidy(r.category) for r in rows if r.category.strip()} - known)
    if new:
        yield "Новые категории — " + ", ".join(new)


def process(db, upload, confirm=False):
    version, docs = parse(upload.transactions, upload.statements)
    known = known_categories(db)
    index = Index(db)
    accounts = {
        a["id"]: (a["bank"], a["kind"], a["currency"]) for a in db.execute("SELECT * FROM accounts")
    }
    sections = {
        r[0]
        for r in db.execute(
            "SELECT s.fingerprint FROM statements s JOIN batches b ON s.batch=b.id WHERE b.rolled_back IS NULL"
        )
    }
    pending = []
    reports = []
    new = matched = delta = serial = 0
    for s, rows in docs:
        report = reconcile(s, rows)
        reports.append(report)
        report.update(new=0, matched=0, questions=[], repeat=False, matches=[])
        meta = (s.bank, s.account_type, s.currency)
        if accounts.setdefault(s.account_id, meta) != meta:
            report["errors"].append("Банк или тип счёта не совпадает с прежними данными")
        report["warnings"] += suggestion_warnings(rows, known)
        section = digest(
            [
                s.model_dump(exclude={"statement_id", "source_label"}),
                # Другая формулировка подсказок не делает ту же выписку новой.
                [r.model_dump(exclude={"statement_id"} | SUGGESTED) for r in rows],
            ]
        )
        if section in sections:
            report.update(repeat=True, matched=len(rows))
            matched += len(rows)
        elif not report["errors"]:
            sections.add(section)
            bindings = []
            used = set()
            for pos, r in enumerate(rows):
                serial += 1
                row = r.model_dump()
                tx = index.match(
                    s.account_id,
                    row,
                    used,
                    f"{len(reports)}-{r.row_no}",
                    upload.choices,
                    report,
                    (
                        rows[pos - 1].bank_tx_id if pos else None,
                        rows[pos + 1].bank_tx_id if pos + 1 < len(rows) else None,
                    ),
                )
                if tx is None:
                    continue
                if tx == 0:
                    tx = -serial
                    new += 1
                    delta += r.amount_minor
                    report["new"] += 1
                else:
                    matched += 1
                    report["matched"] += 1
                    report["matches"].append(dict(position=r.row_no, tx=tx))
                used.add(tx)
                index.add(s.account_id, tx, row, section)
                bindings.append((tx, row))
            pending.append((s, section, report, bindings))
        if report["errors"]:
            report["status"] = "blocked"

    blocked = any(rep["errors"] for rep in reports)
    unresolved = any(q["answer"] is None for rep in reports for q in rep["questions"])
    needs_reason = any(rep["status"] == "unverified" and not rep["repeat"] for rep in reports)
    fingerprint = digest([upload.transactions, upload.statements])
    token = digest([fingerprint, upload.choices, revision(db)])
    result = dict(
        documents=reports,
        new_transactions=new,
        matched_rows=matched,
        delta=delta,
        needs_reason=needs_reason,
        blocked=blocked,
        unresolved=unresolved,
        empty=not pending,
        token=token,
    )
    if not confirm:
        return result
    if token != upload.token:
        raise ValueError("Данные изменились. Повторите предпросмотр")
    if blocked or unresolved or (needs_reason and not upload.reason.strip()):
        raise ValueError(
            "Исправьте ошибки, разберите совпадения и укажите причину для непроверенных выписок"
        )
    if not pending:
        return result
    batch = db.execute(
        """INSERT INTO batches(fingerprint,schema_version,parser,reason,choices)
        VALUES(?,?,'2',?,?)""",
        (fingerprint, version, upload.reason, json.dumps(upload.choices)),
    ).lastrowid
    created = {}
    for s, section, report, bindings in pending:
        db.execute(
            "INSERT OR IGNORE INTO accounts VALUES(?,?,?,?)",
            (s.account_id, *accounts[s.account_id]),
        )
        sid = db.execute(
            "INSERT INTO statements(batch,account,fingerprint,manifest,report) VALUES(?,?,?,?,?)",
            (batch, s.account_id, section, s.model_dump_json(), json.dumps(report)),
        ).lastrowid
        for tx, row in bindings:
            if tx < 0 and tx not in created:
                created[tx] = db.execute(
                    "INSERT INTO transactions(account,day,amount) VALUES(?,?,?)",
                    (s.account_id, row["date"], row["amount_minor"]),
                ).lastrowid
            source = db.execute(
                "INSERT INTO source_rows(statement,position,original) VALUES(?,?,?)",
                (sid, row["row_no"], json.dumps(row)),
            ).lastrowid
            db.execute("INSERT INTO evidence VALUES(?,?)", (source, created.get(tx, tx)))
    return result


def rollback(db, batch):
    if batch != db.execute("SELECT max(id) FROM batches WHERE rolled_back IS NULL").fetchone()[0]:
        raise ValueError("Откат доступен только для последней активной партии")
    conflicts = db.execute(
        """WITH orphan AS (
        SELECT tx FROM active WHERE batch=? EXCEPT SELECT tx FROM active WHERE batch<>?
        ) SELECT tx FROM orphan WHERE tx IN (
          -- После отмены последняя запись хранит прежнее состояние, и владелец в ней не указан.
          SELECT tx FROM decisions WHERE id IN (SELECT max(id) FROM decisions GROUP BY tx)
          AND json_extract(value,'$.origin')='Владелец' UNION
          SELECT tx FROM event_members JOIN events ON event=id WHERE cancelled IS NULL UNION
          SELECT tx FROM link_members JOIN link_groups ON link=id WHERE cancelled IS NULL
        )""",
        (batch, batch),
    ).fetchall()
    if conflicts:
        raise ValueError(
            "Откат оставит без источника правки или связи операций № "
            + ", ".join(str(r[0]) for r in conflicts)
        )
    db.execute("UPDATE batches SET rolled_back=CURRENT_TIMESTAMP WHERE id=?", (batch,))
