import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from app import db, extract, insights, ledger, report, trips
from app.contract import CATEGORIES, parse, reconcile
from app.importer import Upload, process, rollback
from app.main import wire

ROOT = Path(__file__).resolve().parents[1] / "examples"
EXPECTED = json.loads((ROOT / "expected.json").read_text(encoding="utf8"))


def upload(name="month", **changes):
    folder = ROOT / name
    manifest = json.loads((folder / "statements.json").read_text(encoding="utf8"))
    manifest["statements"][0].update(changes)
    return Upload(
        transactions=(folder / "transactions.csv").read_text(encoding="utf8"),
        statements=json.dumps(manifest),
    )


class Finance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, FIN_DB=str(self.root / "test.db"))
        env.start()
        self.addCleanup(env.stop)
        db.migrate()

    def preview(self, u):
        with db.session() as c:
            result = process(c, u)
        u.token = result["token"]
        return result

    def commit(self, u):
        with db.session(True) as c:
            return process(c, u, True)

    def load(self, u):
        self.preview(u)
        return self.commit(u)

    def report(self, **f):
        with db.session() as c:
            return report.dashboard(c, report.Filters(**f))

    def category(self, name):
        return {c["name"]: c["net"] for c in self.report()["categories"]}[name]

    def ids(self):
        return {r["sources"][0]["row"]["bank_tx_id"]: r["id"] for r in self.report()["rows"]}

    def check_expected(self, name, imported=None):
        data = self.report()
        values = {
            **(imported or {}),
            **data["metrics"],
            "unique_transactions": len(data["rows"]),
            "income": sum(r["amount"] for r in data["rows"] if r["kind"] == "income"),
            "period": data["period"],
            "statements": len(data["batches"][0]["documents"]),
        }
        for key, v in EXPECTED[name].items():
            if key != "matching_pairs":
                self.assertEqual(values[key], v, key)

    def month(self):
        u = upload()
        p = self.preview(u)
        self.assertEqual([r["status"] for r in p["documents"]], ["verified"] * 3)
        self.assertEqual(self.report()["batches"], [])
        self.commit(u)
        ids = self.ids()
        rows = {r["id"]: r for r in self.report()["rows"]}
        for a, b in EXPECTED["month"]["matching_pairs"]:
            for x, y in ((ids[a], ids[b]), (ids[b], ids[a])):
                self.assertEqual(rows[x]["pair"], y)
                self.assertEqual(
                    (rows[x]["origin"], rows[x]["status"]), (ledger.MATCHED, "proposed")
                )
        self.assertNotEqual(ids["d03"], ids["d04"])
        self.check_expected("month")
        self.assertEqual(
            {r["id"] for r in self.report()["rows"] if r["status"] == "unresolved"},
            {ids["d06"], ids["d08"]},
        )
        return ids

    def spend(self, tx, once=False):
        with db.session(True) as c:
            ledger.edit(c, ledger.Edit(tx=tx, kind="expense", category="Проживание", once=once))

    def test_examples(self):
        self.month()
        self.check_expected("after_identical_reimport", self.load(upload()))
        self.assertEqual(self.load(upload(source_label="новое имя"))["new_transactions"], 0)
        self.assertEqual(len(self.report()["batches"]), 1)
        result = self.load(upload("overlap"))
        self.check_expected("after_overlap_only", result)
        self.assertEqual(result["documents"][0]["rows"], 3)
        self.assertEqual(
            self.report()["covered"], {"demo_main": 16, "demo_wallet": 15, "demo_card": 15}
        )
        self.assertEqual(len([r for r in self.report()["rows"] if len(r["sources"]) == 2]), 2)

    def test_decisions_backup_rollback(self):
        ids = self.month()
        self.spend(ids["d06"])
        self.check_expected("after_confirm_d06_only")
        self.load(upload())
        db.migrate()
        self.load(upload("overlap"))
        self.check_expected("after_confirm_d06_and_overlap")
        db.backup(db.database(), self.root / "snapshot")
        db.backup(self.root / "snapshot", self.root / "restored")
        with patch.dict(os.environ, FIN_DB=str(self.root / "restored")):
            self.check_expected("after_confirm_d06_and_overlap")
            self.spend(self.ids()["d11"])
            with db.session(True) as c:
                self.assertRaises(ValueError, rollback, c, 2)
        self.spend(ids["d09"])
        with db.session(True) as c:
            self.assertRaises(ValueError, rollback, c, 1)
            rollback(c, 2)
        self.check_expected("after_confirm_d06_only")
        self.assertEqual(self.category("Проживание"), 250000)
        self.assertEqual(self.load(upload("overlap"))["new_transactions"], 1)

    def test_rollback_after_undo(self):
        """Откату мешает действующая правка, а отменённая — нет."""
        tx = self.month()["d06"]
        self.spend(tx)
        self.spend(tx, once=True)
        for left in (1, 0):
            with db.session(True) as c:
                self.assertRaises(ValueError, rollback, c, 1)
                ledger.undo(c, tx)
                self.assertEqual(bool(ledger.entries(c)[tx]["decision"]), bool(left))
        with db.session(True) as c:
            rollback(c, 1)
        self.assertEqual(self.report()["rows"], [])

    def test_atomic_failure_and_stale_preview(self):
        u = upload()
        self.preview(u)
        with db.session(True) as c:
            c.execute("""CREATE TRIGGER stop BEFORE INSERT ON source_rows WHEN NEW.position=5
                      BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.assertRaises(sqlite3.IntegrityError, self.commit, u)
        self.assertEqual(self.report()["batches"], [])
        with db.session(True) as c:
            c.execute("DROP TRIGGER stop")
        self.commit(u)
        self.assertRaises(ValueError, self.commit, u)
        self.assertEqual(len(self.report()["rows"]), 16)

    def test_bad_controls(self):
        u = upload(debits_minor=2150001)
        report = self.preview(u)["documents"][0]
        self.assertEqual(report["status"], "blocked")
        self.assertIn("2150001, получено 2150000, разница -1", str(report["errors"]))
        self.assertRaises(ValueError, self.commit, u)
        for before, after in [
            ("-500000", "500000"),
            ("11000000", "11000001"),
            ("demo_a,1,1", "demo_a,1,2"),
            ("2026-02-01", "2026-01-31"),
        ]:
            u = upload()
            u.transactions = u.transactions.replace(before, after)
            self.assertTrue(self.preview(u)["blocked"])
            self.assertRaises(ValueError, self.commit, u)
        u = upload()
        u.transactions = "\n".join(u.transactions.splitlines()[:-1])
        self.assertTrue(self.preview(u)["blocked"])
        self.assertEqual(self.report()["rows"], [])

    def test_invalid_contract(self):
        for before, after in [
            ("demo_a,", "missing,"),
            ("expense", "invalid"),
            ("2026-02-01", "2026-02-30"),
            ("12:00", "25:60"),
            ("RUB", "USD"),
            ("-40000", "-400.00"),
            ("page", "other"),
        ]:
            u = upload()
            u.transactions = u.transactions.replace(before, after, 1)
            self.assertRaises(ValueError, self.preview, u)
        u = upload()
        u.statements = u.statements.replace('"1.1"', '"2.0"')
        self.assertRaises(ValueError, self.preview, u)
        self.assertTrue(
            self.preview(upload(issues=[dict(page=1, row_no=None, message="Пропуск")]))["blocked"]
        )

    def test_unverified(self):
        u = upload(credits_minor=None, printed_count=None)
        self.assertTrue(self.preview(u)["needs_reason"])
        self.assertRaises(ValueError, self.commit, u)
        u.reason = "Вручную проверены строки"
        self.commit(u)
        self.assertEqual(self.report()["coverage"]["demo_main"][0][2], "unverified")
        self.assertEqual(self.report()["batches"][0]["reason"], u.reason)

    def test_ambiguity_and_conflict(self):
        self.month()
        u = upload("overlap", debits_minor=330001, closing_minor=8789999)
        u.transactions = (
            u.transactions.replace("-60000", "-60001")
            .replace("8790000", "8789999")
            .replace("d11", "d03")
        )
        self.assertIn("конфликт", str(self.preview(u)["documents"][0]["errors"]))
        u = upload("overlap")
        u.transactions = u.transactions.replace(",d09,", ",,")
        p = self.preview(u)
        self.assertTrue(p["unresolved"])
        self.assertRaises(ValueError, self.commit, u)
        q = p["documents"][0]["questions"][0]
        u.choices[q["key"]] = q["options"][0]["tx"]
        self.check_expected("after_overlap_only", self.load(u))

    def test_multiplicity_without_ids(self):
        u = upload()
        u.transactions = u.transactions.replace(",d03,", ",,").replace(",d04,", ",,")
        self.assertEqual(self.load(u)["new_transactions"], 16)
        self.assertEqual(self.load(u)["new_transactions"], 0)
        u.statements = u.statements.replace("2026-02-01", "2026-01-31")
        questions = self.preview(u)["documents"][0]["questions"]
        self.assertEqual(len(questions[0]["options"]), 2)
        u.choices = {q["key"]: questions[0]["options"][0]["tx"] for q in questions}
        self.assertTrue(self.preview(u)["unresolved"])
        u.choices[questions[-1]["key"]] = 0
        self.assertEqual(self.load(u)["new_transactions"], 1)

    def test_calendar_refund_empty_and_tags(self):
        self.assertIsNone(self.report()["metrics"]["per_day"])
        ids = self.month()
        self.assertEqual(self.report(start="2024-02-01", end="2024-02-29")["days"], 29)
        m = self.report(start="2026-02-14", end="2026-02-14")["metrics"]
        self.assertEqual(m["net_expenses"], -30000)
        self.assertIsNone(m["median_purchase"])
        self.spend(ids["d08"], True)
        self.assertEqual(self.report()["metrics"]["net_expenses"], 910000)
        self.assertEqual(self.report(without=[ids["d08"]])["metrics"]["net_expenses"], 610000)
        with db.session(True) as c:
            ledger.undo(c, ids["d08"])
            both = []
            for name in ("Отдых", "Дорога"):
                trip = trips.Trip(name=name, start="2026-05-01T00:00", end="2026-05-02T23:59")
                both.append(trips.save(c, trip))
                trips.mark(c, trips.Mark(trip=both[-1], tx=ids["d09"], member=True))
        self.assertEqual(self.report()["metrics"]["net_expenses"], 610000)
        for chosen in (both, both[:1]):
            report = self.report(without_trips=chosen)
            self.assertEqual(report["metrics"]["net_expenses"], 460000)

    def test_trip(self):
        ids = self.month()

        def save(**fields):
            values = dict(name=" Горы  зимой ", start="2026-02-12T00:00", end="2026-02-15T23:59")
            with db.session(True) as c:
                return trips.save(c, trips.Trip(**values | fields))

        def mark(name, member, trip=1):
            with db.session(True) as c:
                trips.mark(c, trips.Mark(trip=trip, tx=ids[name], member=member))

        def members():
            report = self.report()
            names = {v: k for k, v in ids.items()}
            inside = {names[r["id"]] for r in report["rows"] if r["trips"]}
            return inside, report["trips"][0]

        # Все траты внутри дат входят сами: продукты и возврат, купленный раньше.
        self.assertEqual(save(), 1)
        inside, trip = members()
        self.assertEqual(inside, {"d10", "c03"})
        self.assertEqual((trip["name"], trip["days"], trip["during"]), ("Горы зимой", 4, 90000))
        # Лишнее убираем, билет вне дат добавляем. Даты и суммы самих операций не меняются.
        mark("c03", False)
        mark("d09", True)
        inside, trip = members()
        self.assertEqual(inside, {"d09", "d10"})
        self.assertEqual((trip["before"], trip["during"], trip["after"]), (150000, 120000, 0))
        self.assertEqual(trip["metrics"]["net_expenses"], 270000)
        self.assertEqual(trip["metrics"]["per_day"], 67500)
        self.assertEqual(trip["removed"], [ids["c03"]])
        self.assertEqual([s["net"] for s in trip["series"]["day"]], [0, 0, 0, 120000])
        self.assertEqual(self.report()["metrics"]["net_expenses"], 610000)
        self.assertEqual(self.report(without_trips=[1])["metrics"]["net_expenses"], 340000)
        period = self.report(start="2026-02-12", end="2026-02-15", without_trips=[1])
        self.assertEqual(period["metrics"]["net_expenses"], -30000)
        self.assertEqual(period["trips"], self.report()["trips"])
        # Ручное решение переживает смену дат. Решение, совпавшее с датами, не хранится.
        mark("c03", True)
        mark("c03", False)
        save(id=1, start="2026-02-10T00:00")
        self.assertEqual(members()[0], {"d09", "d10", "w03"})
        mark("c03", True)
        with db.session() as c:
            left = {r["tx"] for r in c.execute("SELECT tx FROM event_members")}
            log = c.execute("SELECT count(*) FROM event_log").fetchone()[0]
        self.assertEqual((left, log), ({ids["d09"]}, 7))
        # Время важно в первый и последний день, операция без времени относится ко всему дню.
        save(id=1, start="2026-02-11T08:00", end="2026-02-15T10:11")
        mark("d09", False)
        self.assertEqual(members()[0], {"c03"})
        save(id=1, start="2026-02-07T23:00", end="2026-02-15T10:12")
        self.assertEqual(members()[0], {"c02", "c03", "d09", "d10", "w03"})
        # Неясное списание в поездку не входит, но о нём известно. После уточнения входит само.
        trip = members()[1]
        self.assertEqual((trip["unclear"], trip["unresolved_outgoing"]), ([ids["d08"]], 300000))
        self.spend(ids["d08"])
        self.assertIn("d08", members()[0])
        with db.session(True) as c:
            for fields in (dict(end="2026-02-01T00:00"), dict(name="  "), dict(id=5)):
                values = dict(name="x", start="2026-02-02T00:00", end="2026-02-03T00:00") | fields
                self.assertRaises(ValueError, trips.save, c, trips.Trip(**values))
            self.assertRaises(ValueError, trips.mark, c, trips.Mark(trip=1, tx=999, member=True))
            for bad in ("2026-02-30T10:00", "2026-02-03", "2026-2-3T10:00", "2026-02-03T25:00"):
                self.assertRaises(ValueError, trips.Trip, name="x", start=bad, end=bad)
            trips.delete(c, 1)
            self.assertRaises(ValueError, trips.delete, c, 1)
        report = self.report()
        self.assertEqual((report["trips"], [r for r in report["rows"] if r["trips"]]), ([], []))

    def test_trip_and_import(self):
        self.load(upload())
        with db.session(True) as c:
            trip = trips.Trip(name="Март", start="2026-02-20T00:00", end="2026-03-31T23:59")
            trips.save(c, trip)
        self.assertEqual(self.report()["trips"][0]["during"], 0)
        # Новая выписка пополняет поездку сама и откатывается без препятствий.
        self.load(upload("suggestions"))
        report = self.report()
        self.assertGreater(report["trips"][0]["during"], 0)
        with db.session(True) as c:
            rollback(c, 2)
        self.assertEqual(self.report()["trips"][0]["during"], 0)
        # Ручная отметка откату мешает, пока поездка не удалена.
        self.load(upload("suggestions"))
        early = next(r["id"] for r in self.report()["rows"] if r["trips"])
        with db.session(True) as c:
            trips.mark(c, trips.Mark(trip=1, tx=early, member=False))
            self.assertRaises(ValueError, rollback, c, 3)
            trips.delete(c, 1)
            rollback(c, 3)

    def test_reverse_and_text(self):
        u = upload()
        u.transactions = u.transactions.replace("Кафе, зал 1", '=1+1, <i>""зал""</i>')
        doc, rows = parse(u.transactions, u.statements)[1][0]
        self.assertEqual(
            reconcile(
                doc,
                list(
                    reversed(
                        [r.model_copy(update={"row_no": len(rows) - i}) for i, r in enumerate(rows)]
                    )
                ),
            )["status"],
            "verified",
        )
        self.load(u)
        self.assertEqual(self.report()["rows"][2]["description"], '=1+1, <i>"зал"</i>')

    def test_booking_basis_and_unknown(self):
        u = upload("overlap", period_basis="booking")
        u.transactions = u.transactions.replace(
            "2026-02-11,operation,07:59,,", "2026-01-31,operation,07:59,2026-02-11,"
        )
        d = self.preview(u)["documents"][0]
        # В примере нет подсказок, об этом предупреждения отдельные.
        dates = [w for w in d["warnings"] if not w.startswith("Нет ")]
        self.assertEqual((len(dates), len(d["warnings"])), (2, 4))
        self.assertEqual(d["status"], "verified")
        u.transactions = u.transactions.replace("07:59,2026-02-11", "07:59,2026-02-10")
        self.assertTrue(self.preview(u)["blocked"])
        d = self.preview(upload(period_basis="unknown"))["documents"][0]
        self.assertIn("Неизвестна основа периода", d["warnings"])

    def test_pair_undo_and_limits(self):
        ids = self.month()
        with db.session(True) as c:
            ledger.unpair(c, ids["d02"])
            t = ledger.entries(c)
            self.assertIsNone(t[ids["w01"]]["pair"])
            self.assertEqual(t[ids["d02"]]["status"], "unresolved")
            # Разъединённая пара сама не возвращается и повторно не предлагается.
            self.assertEqual(ledger.clear_pairs(t), [])
            self.assertEqual(t[ids["d02"]]["candidates"], [ids["w01"]])
            ledger.pair(c, ids["d02"], ids["w01"])
            self.assertEqual(ledger.entries(c)[ids["d02"]]["status"], "confirmed")
            self.assertRaises(ValueError, ledger.pair, c, ids["d02"], ids["w01"])
            ledger.unpair(c, ids["w01"])
            self.assertIsNone(ledger.entries(c)[ids["d02"]]["pair"])
            self.assertRaises(ValueError, ledger.pair, c, ids["d03"], ids["w01"])
            self.assertRaises(
                ValueError,
                ledger.edit,
                c,
                ledger.Edit(tx=ids["w01"], kind="expense", category="", once=False),
            )
        self.assertEqual(self.report(account="demo_wallet")["metrics"]["net_expenses"], 70000)
        self.assertEqual(report.ratio(3, 2), 2)
        self.assertEqual(report.ratio(-3, 2), -2)

    def test_repeated_statement_in_one_batch(self):
        u = upload()
        overlap = upload("overlap")
        both = json.loads(u.statements)
        both["statements"] += json.loads(overlap.statements)["statements"]
        u.statements = json.dumps(both)
        u.transactions += overlap.transactions.split("\n", 1)[1]
        result = self.load(u)
        self.assertEqual(result["new_transactions"], 17)
        self.assertEqual(result["matched_rows"], 2)
        self.assertEqual(self.report()["metrics"]["net_expenses"], 670000)
        self.assertEqual(sum(len(row["sources"]) == 2 for row in self.report()["rows"]), 2)
        with db.session(True) as c:
            rollback(c, 1)
        self.assertFalse(self.report()["rows"])

    def rule(self, key, save=True, **fields):
        change = ledger.Rule(merchant_key=key, **fields)
        with db.session(True) as c:
            result = ledger.plan(c, change)
            if save:
                ledger.save_rule(c, change.model_copy(update={"token": result["token"]}))
        return result

    def suggestions(self):
        u = upload("suggestions")
        u.transactions = u.transactions.replace("Кофе Дома", '"Кофе\n Дома"')
        p = self.preview(u)
        self.assertEqual([r["status"] for r in p["documents"]], ["verified"] * 2)
        self.assertEqual(p["documents"][1]["warnings"], ["Новые категории — Поездки по городу"])
        self.commit(u)

    def by_row(self):
        return {(r["account"], r["sources"][0]["row"]["row_no"]): r for r in self.report()["rows"]}

    def test_suggestions(self):
        self.suggestions()
        self.check_expected("suggestions")
        rows = self.by_row()
        self.assertEqual(rows["demo_main", 2]["origin"], ledger.HINT)
        self.assertEqual(rows["demo_wallet", 3]["origin"], ledger.BANK)
        self.assertEqual(rows["demo_wallet", 3]["category"], "Маркетплейсы и техника")
        self.assertEqual(rows["demo_wallet", 4]["city"], "Сочи")
        # Банк назвал операцию переводом, подсказка считает её покупкой. Решает владелец.
        self.assertEqual(rows["demo_main", 10]["status"], "unresolved")
        self.assertEqual(rows["demo_main", 10]["net"], 0)
        self.assertEqual(rows["demo_main", 3]["merchant"], "Кофе Дома")
        # Повтор той же выписки с другими подсказками ничего не добавляет.
        u = upload("suggestions")
        u.transactions = u.transactions.replace("Кофе Дома", "Кофейня")
        self.assertEqual(self.load(u)["new_transactions"], 0)
        self.assertEqual(len(self.report()["batches"]), 1)

    def test_classification(self):
        def kind(raw, hint, amount=-100, description="x"):
            row = dict(raw_type=raw, hint=hint, amount_minor=amount, description=description)
            return ledger.classify(row)

        for raw in ("Супермаркеты", "", "Оплата товаров и услуг", "Оплата по СБП", "Прочее"):
            self.assertEqual(kind(raw, "expense"), ("expense", ledger.HINT), raw)
            self.assertEqual(kind(raw, "expense", 100)[0], "unknown", raw)
            self.assertEqual(kind(raw, "unknown")[0], "unknown", raw)
        self.assertEqual(kind("Оплата", "expense"), ("expense", ledger.BANK))
        self.assertEqual(kind("Оплата", "transfer")[0], "unknown")
        self.assertEqual(kind("Перевод СБП", "transfer"), ("transfer", ledger.BANK))
        self.assertEqual(kind("Перевод СБП", "expense")[0], "unknown")
        self.assertEqual(kind("Перевод СБП", "loan_payment")[0], "unknown")
        self.assertEqual(kind("Перевод СБП", "savings"), ("savings", ledger.HINT))
        # Слова банка о вкладе важнее общей подсказки «перевод», в обе стороны.
        for raw, text in (
            ("Перевод на вклад", "x"),
            ("Перевод с карты", "KARTA-VKLAD RUS. Операция по карте *0000"),
            ("Перевод с карты", "Перевод с карты на вклад RUS. Операция по карте *0000"),
            ("Прочие операции", "DEMO ONL@IN VKLAD-KARTA. Операция по карте *0000"),
            ("Прочее", "Перевод со вклада на карту"),
            ("", "Пополнение вклада"),
        ):
            for hint in ("transfer", "savings", "unknown"):
                for amount in (-100, 100):
                    found = kind(raw, hint, amount, text)
                    self.assertEqual(found, ("savings", ledger.BANK), (raw, text, hint))
            self.assertEqual(kind(raw, "expense", -100, text)[0], "unknown", text)
        # Покупка, проценты, наличные и вклад другого человека перекладыванием не считаются.
        self.assertEqual(kind("Оплата", "expense", -100, "KARTA-VKLAD")[0], "expense")
        self.assertEqual(kind("Прочее", "income", 100, "Проценты по вкладу на карту")[0], "income")
        self.assertEqual(kind("Прочее", "income", 100, "Проценты со вклада")[0], "income")
        self.assertEqual(kind("Выдача наличных", "cash", -100, "Со вклада")[0], "cash")
        self.assertEqual(kind("Перевод", "transfer", -100, "На вклад ЛИЦО3")[0], "transfer")
        self.assertEqual(kind("Прочее", "expense", -100, "Кафе Вклад")[0], "expense")
        self.assertEqual(kind("Выдача наличных", "expense")[0], "cash")
        self.assertEqual(kind("Прочее", "refund", 100), ("refund", ledger.HINT))

        # Погашение, прямо названное банком, важнее общей подсказки «перевод».
        for raw, text in (
            ("", "Досрочное погашение займа"),
            ("Перевод", "Погашение задолженности по кредиту"),
            ("Прочие операции", "Платёж по рассрочке за ноябрь"),
        ):
            for hint in ("transfer", "loan_payment", "unknown"):
                self.assertEqual(kind(raw, hint, -100, text), ("loan_payment", ledger.BANK), text)
        # Кредитная карта, проценты, покупка и долг человеку сюда не относятся.
        for raw, hint, text, found in (
            ("Перевод", "card_payment", "Погашение кредитной карты", "card_payment"),
            ("", "interest", "Проценты, погашение займа", "interest"),
            ("Оплата", "expense", "Платёж по рассрочке", "expense"),
            ("Перевод", "transfer", "ЛИЦО3 погашение займа", "transfer"),
        ):
            self.assertEqual(kind(raw, hint, -100, text)[0], found, text)

    def transfers(self, *rows, account="demo_loans"):
        """Выписка из одних переводов. Строка — дата, сумма в копейках, описание и поля по желанию."""
        header = (ROOT / "month/transactions.csv").read_text(encoding="utf8").split("\n")[0]
        lines = []
        for n, (day, amount, text, *extra) in enumerate(rows, 1):
            fields = dict.fromkeys(header.split(","), "") | dict(
                statement_id="x", row_no=n, page=1, date=day, date_basis="operation"
            )
            fields |= dict(amount_minor=amount, currency="RUB", description=text, hint="transfer")
            fields |= extra[0] if extra else {}
            lines.append(",".join(str(v) for v in fields.values()))
        amounts = [r[1] for r in rows]
        statement = dict(
            statement_id="x",
            source_label=account,
            account_id=account,
            bank="Демо Заём",
            account_type="debit",
            currency="RUB",
            period_start="2026-01-01",
            period_end="2026-12-31",
            period_basis="operation",
            pages=1,
            exported_rows=len(rows),
            printed_count=len(rows),
            credits_minor=sum(a for a in amounts if a > 0),
            debits_minor=-sum(a for a in amounts if a < 0),
            opening_minor=None,
            closing_minor=None,
            balance_basis="unknown",
            issues=[],
        )
        self.load(
            Upload(
                transactions="\n".join([header, *lines]) + "\n",
                statements=json.dumps(dict(schema_version="1.1", statements=[statement])),
            )
        )

    def found(self, account="demo_loans"):
        """Номера строк, в которых приложение само узнало платёж по рассрочке."""
        rows = [r for r in self.report()["rows"] if r["account"] == account]
        return [r["sources"][0]["row"]["row_no"] for r in rows if r["origin"] == ledger.MONTHLY]

    def test_instalments(self):
        text = "Внутренний перевод на договор "
        self.transfers(
            ("2026-08-07", -412300, text + "11"),
            ("2026-09-07", -412300, text + "12"),
            ("2026-10-05", -412300, text + "13"),
            ("2026-11-01", -412300, "Досрочное погашение займа"),
            # Другая сумма, приход, слишком близко и слишком далеко.
            ("2026-10-06", -412400, text + "14"),
            ("2026-11-05", -412300, text + "15"),
            ("2026-06-01", -412300, text + "16"),
        )
        rows = self.report()["rows"]
        self.assertEqual(self.found(), [1, 2, 3])
        # Каждый платёж ссылается на соседний, цепочка ведёт к строке банка.
        chain = {r["sources"][0]["row"]["row_no"]: r for r in rows}
        self.assertEqual(
            [chain[n]["like"] for n in (1, 2, 3, 4)],
            [chain[2]["id"], chain[3]["id"], chain[4]["id"], None],
        )
        self.assertEqual({chain[n]["status"] for n in (1, 2, 3)}, {"proposed"})
        data = self.report()
        self.assertEqual([(p["count"], p["total"]) for p in data["loans"]], [(4, 4 * 412300)])
        self.assertEqual(data["metrics"]["net_expenses"], 0)
        self.assertEqual(data["metrics"]["unresolved_outgoing"], 412400 + 2 * 412300)
        # Тот же платёж с другого счёта к этой рассрочке не относится.
        self.transfers(("2026-10-05", -412300, text + "17"), account="demo_other")
        self.assertEqual((self.found(), self.found("demo_other")), ([1, 2, 3], []))

    def test_instalments_doubt(self):
        """Всё, что может быть не рассрочкой, остаётся на разборе."""
        text = "Внутренний перевод на договор "
        loan = "Погашение займа"
        self.transfers(
            # Два перевода за один месяц.
            ("2026-03-02", -100100, text + "21"),
            ("2026-03-06", -100100, text + "22"),
            ("2026-04-03", -100100, loan),
            # Платёж за этот месяц уже известен.
            ("2026-03-04", -200200, loan),
            ("2026-03-06", -200200, text + "23"),
            ("2026-04-04", -200200, loan),
            # Перевод человеку, по телефону и названному получателю.
            ("2026-03-04", -300300, "Перевод для [ЛИЦО1]"),
            ("2026-04-04", -300300, loan),
            ("2026-03-04", -400400, "Перевод по номеру [ТЕЛЕФОН2]"),
            ("2026-04-04", -400400, loan),
            ("2026-03-04", -500500, "Перевод", dict(merchant="friend1")),
            ("2026-04-04", -500500, loan),
            # Есть встречное зачисление на другой счёт.
            ("2026-03-04", -600600, text + "24"),
            ("2026-04-04", -600600, loan),
            # Покупка на ту же сумму.
            ("2026-03-04", -700700, "Магазин", dict(raw_type="Оплата", hint="expense")),
            ("2026-04-04", -700700, loan),
        )
        self.transfers(("2026-03-04", 600600, "Пополнение"), account="demo_other")
        self.assertEqual(self.found(), [])
        self.assertEqual(self.report()["metrics"]["net_expenses"], 700700)

    def test_instalments_by_owner(self):
        text = "Внутренний перевод на договор "
        self.transfers(*((f"2026-0{m}-10", -150000, text + str(m)) for m in range(3, 7)))
        ids = {r["date"]: r["id"] for r in self.report()["rows"]}
        # Одинаковые суммы сами по себе ничего не доказывают, так же пополняют и свои счета.
        self.assertEqual(self.found(), [])

        def edit(day, kind):
            with db.session(True) as c:
                ledger.edit(c, ledger.Edit(tx=ids[day], kind=kind, category="", once=False))

        edit("2026-04-10", "loan_payment")
        self.assertEqual(self.found(), [1, 3, 4])
        # Решение владельца важнее и прерывает цепочку.
        edit("2026-05-10", "transfer")
        self.assertEqual(self.found(), [1])
        for day in ("2026-05-10", "2026-04-10"):
            with db.session(True) as c:
                ledger.undo(c, ids[day])
        self.assertEqual(self.found(), [])
        self.assertEqual(self.report()["metrics"]["unresolved_outgoing"], 600000)

    def test_suggestions_optional(self):
        u = upload()
        u.transactions = u.transactions.replace(",merchant,category,city", "", 1)
        with self.assertRaisesRegex(ValueError, "заголовок CSV"):
            self.preview(u)
        u = upload("suggestions")
        u.transactions = u.transactions.replace(",Продукты 24,Продукты,Москва", ",,,Москва", 1)
        warnings = self.preview(u)["documents"][0]["warnings"]
        self.assertEqual(
            warnings,
            [
                "Нет продавца у 2 из 5 покупок и возвратов",
                "Нет категории у 2 из 5 покупок и возвратов",
            ],
        )

    def test_rows_without_suggestions(self):
        """В базах прежних версий у строк выписок нет продавца, категории и города."""
        self.load(upload())
        before = self.report()
        with db.session(True) as c:
            c.execute(
                "UPDATE source_rows SET original="
                "json_remove(original,'$.merchant','$.category','$.city')"
            )
        after = self.report()
        for key in ("metrics", "categories", "merchants", "months"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.load(upload())["new_transactions"], 0)
        self.check_expected("after_overlap_only", self.load(upload("overlap")))

    def matched(self):
        """Пары, которые приложение свело само."""
        rows = {r["id"]: r for r in self.report()["rows"]}
        found = [r for r in rows.values() if r["origin"] == ledger.MATCHED and r["amount"] < 0]
        return [(r, rows[r["pair"]]) for r in sorted(found, key=lambda r: r["date"])]

    def test_clear_pairs(self):
        self.suggestions()
        found = self.matched()
        self.assertEqual([ledger.gap(a, b) for a, b in found], [1, 2, 4])
        # Одинаковая сумма в соседние дни не путает пары, отмена связана в пределах счёта.
        self.assertEqual([a["account"] == b["account"] for a, b in found], [False, False, True])
        self.assertEqual(self.report()["clear_pairs"], [])
        # Сведённое приложением в базу не пишется, разъединённое запоминается.
        with db.session(True) as c:
            self.assertFalse(c.execute("SELECT count(*) FROM link_groups").fetchone()[0])
            ledger.unpair(c, found[2][0]["id"])
        self.assertEqual(len(self.matched()), 2)
        self.assertEqual(self.report()["clear_pairs"], [])
        couple = [t["id"] for t in found[2]]
        with db.session(True) as c:
            for wrong in ([], [couple, couple], [[couple[0], found[0][1]["id"]]]):
                self.assertRaises(ValueError, ledger.pair_all, c, wrong)
            ledger.pair_all(c, [couple])
        self.assertEqual(len(self.matched()), 2)
        self.check_expected("suggestions")
        # Ни найденные, ни разъединённые пары откату не мешают, подтверждённая мешает.
        with db.session(True) as c:
            self.assertRaises(ValueError, rollback, c, 1)
            ledger.unpair(c, couple[0])
            rollback(c, 1)
        self.assertEqual(self.report()["rows"], [])

    def test_doubtful_pairs(self):
        u = upload("suggestions")
        u.transactions = u.transactions.replace(
            "2026-03-04,operation,12:01", "2026-03-04,operation,"
        )
        u.transactions = u.transactions.replace("operation,18:04", "operation,21:04")
        self.load(u)
        found = self.report()["clear_pairs"]
        self.assertEqual({(p["gap"], p["sure"]) for p in found}, {(None, False), (184, False)})
        self.assertEqual(len(self.matched()), 1)
        # Два равных перевода почти в одно время неразличимы, их разбирает владелец.
        u = upload("suggestions")
        u.transactions = u.transactions.replace(
            "2026-03-05,operation,12:02", "2026-03-04,operation,12:02"
        )
        with db.session(True) as c:
            rollback(c, 1)
        self.load(u)
        self.assertEqual([ledger.gap(a, b) for a, b in self.matched()], [4])
        self.assertEqual(self.report()["clear_pairs"], [])

    def test_strangers_in_pairs(self):
        """Всё, что может быть чужим переводом, приложение само не сводит."""
        at = dict(time="12:00")
        self.transfers(
            ("2026-03-01", -100000, "Перевод для [ЛИЦО1]", at),
            ("2026-03-02", -200000, "Перевод по номеру [ТЕЛЕФОН2]", at),
            ("2026-03-03", -300000, "Перевод", at | dict(merchant="friend1")),
            ("2026-03-04", -400000, "Перевод для [ЛИЦО3]", at),
            ("2026-03-05", -500000, "Перевод для [ЛИЦО3]", at),
            ("2026-03-06", -600000, "Перевод", at),
            # Время совпало не до минут или банк его не знает.
            ("2026-03-07", -700000, "Перевод", dict(time="12:07")),
            ("2026-03-08", -800000, "Перевод", dict(time="00:00")),
            ("2026-03-09", -900000, "Перевод"),
            # Отмена перевода тому же человеку и отмена с другим именем.
            ("2026-03-10", -1000000, "Перевод для [ЛИЦО1]", at),
            ("2026-03-10", 1000000, "Отмена перевода для [ЛИЦО1]", at),
            ("2026-03-11", -1100000, "Перевод для [ЛИЦО1]", at),
            ("2026-03-11", 1100000, "Отмена перевода для [ЛИЦО4]", at),
        )
        come = {5: 6, 8: 8, 9: 9}
        self.transfers(
            *(
                (
                    f"2026-03-0{come.get(n, n)}",
                    n * 100000,
                    "Пополнение",
                    {} if n == 9 else dict(time="00:00") if n == 8 else at,
                )
                for n in range(1, 10)
            ),
            account="demo_other",
        )

        def amounts():
            return [-a["amount"] // 100000 for a, _ in self.matched()]

        def asked():
            rows = {r["id"]: r["amount"] for r in self.report()["rows"]}
            return sorted(-rows[p["a"]] // 100000 for p in self.report()["clear_pairs"])

        self.assertEqual((amounts(), asked()), ([6, 10], [1, 2, 3, 4, 7, 8, 9, 11]))
        # Имя узнано как своё. Совпавшая минута теперь убеждает, соседний день — только повод спросить.
        with db.session(True) as c:
            c.execute("INSERT INTO aliases(id,kind,value,shown,own) VALUES(3,'ЛИЦО','x','Я',1)")
        self.assertEqual((amounts(), asked()), ([4, 6, 10], [1, 2, 3, 5, 7, 8, 9, 11]))
        # Решение владельца по любой из сторон важнее.
        with db.session(True) as c:
            tx = next(r["id"] for r in ledger.entries(c).values() if r["amount"] == 600000)
            ledger.unpair(c, tx)
            ledger.edit(c, ledger.Edit(tx=tx, kind="income", category="", once=False))
        self.assertEqual(amounts(), [4, 10])

    def test_pairs_by_account_number(self):
        """Номер своего счёта в операции важнее времени, но деньги не приходят раньше, чем ушли."""
        text = "Перевод на [СЧЁТ1]"
        with db.session(True) as c:
            c.execute(
                """INSERT INTO aliases(id,kind,value,shown,own,account)
                VALUES(1,'СЧЁТ','0000','*0000',1,'demo_other')"""
            )
        self.transfers(
            ("2026-03-02", -100000, text),
            ("2026-03-12", -200000, text),
            ("2026-03-22", -300000, text, dict(time="15:00")),
            # Дальше трёх дней и два одинаковых прихода.
            ("2026-04-02", -400000, text),
            ("2026-04-12", -500000, text),
        )
        self.transfers(
            ("2026-03-04", 100000, "Пополнение"),
            ("2026-03-10", 200000, "Пополнение"),
            ("2026-03-22", 300000, "Пополнение", dict(time="09:00")),
            ("2026-04-06", 400000, "Пополнение"),
            ("2026-04-12", 500000, "Пополнение"),
            ("2026-04-13", 500000, "Пополнение"),
            account="demo_other",
        )
        self.assertEqual([-a["amount"] for a, _ in self.matched()], [100000])
        self.assertEqual([p["sure"] for p in self.report()["clear_pairs"]], [True, True])

    def test_pair_waiting_for_owner(self):
        """Операция из неподтверждённой пары остаётся вариантом, и соседний перевод ждёт вместе с ней."""
        with db.session(True) as c:
            c.execute(
                """INSERT INTO aliases(id,kind,value,shown,own,account)
                VALUES(1,'СЧЁТ','2222','*2222',1,'two')"""
            )

        def move(account, amount, text, time):
            self.transfers(("2026-03-05", amount, text, dict(time=time)), account=account)

        move("one", -100000, "Перевод [ЛИЦО2] на [СЧЁТ1]", "12:00")
        move("two", 100000, "Пополнение", "12:02")
        move("three", -100000, "Перевод", "12:03")
        move("four", 100000, "Пополнение", "12:04")
        self.assertEqual(self.matched(), [])
        found = self.report()["clear_pairs"]
        self.assertEqual([p["why"] for p in found], ["номер счёта совпал", ""])
        # После ответа владельца у второго перевода остаётся один вариант.
        with db.session(True) as c:
            ledger.pair(c, found[0]["a"], found[0]["b"])
        self.assertEqual(
            [(a["account"], b["account"]) for a, b in self.matched()], [("three", "four")]
        )
        self.assertEqual(self.report()["clear_pairs"], [])

    def test_pair_with_another_account(self):
        """В переводе назван другой свой счёт. Совпавшее время этого не перевешивает."""
        with db.session(True) as c:
            c.execute(
                """INSERT INTO aliases(id,kind,value,shown,own,account)
                VALUES(1,'СЧЁТ','5555','*5555',1,'five'),(2,'ЛИЦО','x','Я',1,NULL)"""
            )
        out, come = "Перевод на [СЧЁТ1]", "Пополнение"
        self.transfers(
            ("2026-03-05", -100000, out, dict(time="12:00")),
            ("2026-03-06", -200000, out + " [ЛИЦО2]", dict(time="12:00")),
            ("2026-03-07", -300000, "Перевод", dict(time="12:00")),
            # Отмена в пределах одного счёта сводится, хотя назван ещё один.
            ("2026-03-08", -400000, out, dict(time="12:00")),
            ("2026-03-08", 400000, "Отмена: " + out, dict(time="12:02")),
            account="one",
        )
        self.transfers(
            ("2026-03-05", 100000, come, dict(time="12:03")),
            ("2026-03-06", 200000, come, dict(time="12:03")),
            ("2026-03-07", 300000, come + " с [СЧЁТ1]", dict(time="12:03")),
            account="four",
        )
        self.assertEqual([-a["amount"] for a, _ in self.matched()], [400000])
        found = self.report()["clear_pairs"]
        self.assertEqual(
            [(p["sure"], p["why"]) for p in found], [(False, "назван другой счёт")] * 3
        )
        # Такой перевод не мешает свести то же поступление с другим, где счёт не назван.
        self.transfers(("2026-03-05", -100000, "Перевод", dict(time="12:04")), account="three")
        self.assertEqual(
            [(a["account"], b["account"]) for a, b in self.matched()],
            [("three", "four"), ("one", "one")],
        )
        # Владелец может подтвердить пару сам.
        with db.session(True) as c:
            ledger.pair(c, found[1]["a"], found[1]["b"])
        self.assertEqual(len(self.report()["clear_pairs"]), 1)

    def test_rules(self):
        self.suggestions()
        plan = self.rule("Капремонт", save=False, kind="expense")
        self.assertEqual((len(plan["changes"]), plan["delta"]), (2, 500000))
        self.check_expected("suggestions")
        self.rule("Капремонт", kind="expense")
        self.check_expected("suggestions_after_rule")
        self.assertEqual(self.category("Жильё и ЖКХ"), 500000)
        # Возврат не становится покупкой, а категория действует на обе стороны.
        plan = self.rule("продукты 24", kind="expense", category="Дом и ремонт")
        self.assertEqual(plan["delta"], 0)
        self.assertEqual(self.category("Дом и ремонт"), 85050)
        # Назначение нельзя распространить на безымянные переводы.
        plan = self.rule("Перевод получателю", save=False, kind="expense")
        self.assertEqual((plan["changes"], plan["delta"]), ([], 0))
        self.assertRaises(ValueError, self.rule, "Ozon")
        self.assertRaises(ValueError, self.rule, "Ozon", kind="unknown")
        with db.session(True) as c, self.assertRaisesRegex(ValueError, "изменились"):
            ledger.save_rule(c, ledger.Rule(merchant_key="Ozon", category="Другое"))

    def test_rename_chain(self):
        self.suggestions()
        self.rule("ozon.ru", merchant="Ozon", category="Другое")
        rows = self.by_row()
        self.assertEqual(
            rows["demo_main", 9]["merchant_key"], rows["demo_wallet", 3]["merchant_key"]
        )
        self.assertEqual(rows["demo_main", 9]["category"], "Другое")
        # Правило для итогового имени действует на все объединённые названия.
        self.assertEqual(len(self.rule("ozon", category="Подарки")["changes"]), 2)
        self.assertEqual(self.by_row()["demo_main", 9]["category"], "Подарки")
        self.assertRaisesRegex(
            ValueError, "объединены", self.rule, "ozon", merchant="OZON.RU", category="Подарки"
        )
        self.rule("ozon", merchant="Озон")
        self.assertEqual(self.by_row()["demo_main", 9]["merchant"], "Озон")
        self.assertEqual(self.by_row()["demo_main", 9]["category"], "Другое")
        self.rule("ozon", remove=True)
        self.rule("ozon.ru", remove=True)
        self.assertEqual(self.report()["rules"], [])
        self.assertEqual(self.by_row()["demo_main", 9]["merchant"], "OZON.RU")
        with db.session() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM rules").fetchone()[0], 3)

    def test_rules_and_decisions(self):
        self.suggestions()
        rows = self.by_row()
        own, other = rows["demo_main", 8]["id"], rows["demo_main", 12]["id"]
        self.spend(own)
        # Решение по одной операции не распространяется на похожую.
        self.assertEqual(self.by_row()["demo_main", 12]["status"], "unresolved")
        plan = self.rule("Капремонт", kind="expense", category="Дом и ремонт")
        self.assertEqual(([c["id"] for c in plan["changes"]], plan["kept"]), ([other], 1))
        self.assertEqual(self.by_row()["demo_main", 8]["category"], "Проживание")
        # После отмены правки действует текущее правило, а не прежнее состояние.
        with db.session(True) as c:
            ledger.undo(c, own)
        t = self.by_row()["demo_main", 8]
        self.assertEqual((t["category"], t["origin"]), ("Дом и ремонт", ledger.RULE))
        # Правило переживает откат и повторный импорт.
        with db.session(True) as c:
            rollback(c, 1)
        self.assertEqual((self.report()["rows"], len(self.report()["rules"])), ([], 1))
        self.load(upload("suggestions"))
        t = self.by_row()["demo_main", 8]
        self.assertEqual((t["category"], t["origin"]), ("Дом и ремонт", ledger.RULE))

    def overview(self, data):
        return {
            "average_purchase": data["metrics"]["average_purchase"],
            "days_with_purchases": data["metrics"]["days_with_purchases"],
            "weeks": [[w["start"], w["end"], w["net"]] for w in data["series"]["week"]],
            "months": [list(m.values()) for m in data["months"]],
            "merchants": [[m["name"], m["count"], m["gross"]] for m in data["merchants"]],
            "loans": [[p["kind"], p["count"], p["total"]] for p in data["loans"]],
        }

    def test_overview(self):
        self.load(upload())
        expected = EXPECTED["month_overview"]
        data = self.report()
        for key, value in self.overview(data).items():
            self.assertEqual(value, expected[key], key)
        # Все разрезы складываются в один и тот же итог.
        net = data["metrics"]["net_expenses"]
        for grain, items in data["series"].items():
            self.assertEqual(sum(i["net"] for i in items), net, grain)
        self.assertEqual(sum(c["net"] for c in data["categories"]), net)
        self.assertEqual(sum(c["total"] for c in data["matrix"]), net)
        self.assertEqual(sum(m["gross"] for m in data["merchants"]), 660000)
        self.assertEqual([c["share"] for c in data["categories"]], [1000])
        self.assertIsNone(data["comparison"])
        # Даты не меняют таблицы по месяцам, счёт меняет.
        part = self.report(start="2026-02-08", end="2026-02-14")
        self.assertEqual([len(part["series"][g]) for g in ("day", "week", "month")], [7, 1, 1])
        self.assertEqual(part["metrics"]["net_expenses"], 320000)
        self.assertEqual(part["months"], data["months"])
        one = self.report(account=data["rows"][0]["account"])
        self.assertLess(one["months"][0]["purchases"], 6)
        # Своей кредитки в таблице кредитов нет, пока владелец не разъединит пару.
        with db.session(True) as c:
            ledger.unpair(c, self.ids()["d05"])
        self.assertEqual(self.overview(self.report())["loans"], expected["loans_after_unpair"])

    def test_months(self):
        self.month()
        self.load(upload("suggestions"))
        expected = EXPECTED["month_and_suggestions"]
        data = self.report()
        found = data["comparison"]
        self.assertEqual([list(m.values()) for m in data["months"]], expected["months"])
        self.assertEqual(
            (found["change"], found["percent"]), (expected["change"], expected["percent"])
        )
        for side in ("up", "down"):
            moves = [[m["name"], m["was"], m["now"]] for m in found[side]]
            self.assertEqual(moves, expected[side])
        # Выписки есть не за все дни обоих месяцев, об этом сказано.
        self.assertEqual(found["gaps"], sorted(data["coverage"]))
        # Для первого месяца сравнения нет, хотя следующий загружен.
        first = self.report(start="2026-02-01", end="2026-02-28")
        self.assertIsNone(first["comparison"])
        self.assertEqual(first["months"], data["months"])
        sent = wire(data)
        self.assertEqual(sent["matrix"][0]["cells"], ["610000", "0"])
        self.assertEqual(sent["months"][0]["days"], 28)
        self.assertEqual(sent["comparison"]["change"], "-276950")

    def test_empty_overview(self):
        empty = self.report()
        self.assertEqual((empty["months"], empty["series"], empty["comparison"]), ([], {}, None))
        self.month()
        data = self.report(start="2030-01-01", end="2030-01-02")
        self.assertEqual((data["categories"], data["merchants"]), ([], []))
        self.assertEqual([d["net"] for d in data["series"]["day"]], [0, 0])
        self.assertIsNone(data["metrics"]["average_purchase"])
        # Слишком длинный ряд не строится по дням, крайняя дата календаря не ломает отчёт.
        long = self.report(start="0001-01-01", end="9999-12-31")
        self.assertEqual(long["series"], {"day": [], "week": [], "month": []})

    def test_periods(self):
        def compare(start, end, chosen=None):
            cuts = report.spans(start, end, "month")
            found = report.comparable(cuts, chosen or cuts[-1])
            return found and [d for period in found for d in period]

        weeks = report.spans("2025-12-24", "2026-01-08", "week")
        self.assertEqual([w[0] for w in weeks], ["2025-12-24", "2025-12-31", "2026-01-07"])
        self.assertEqual(weeks[-1][1], "2026-01-08")
        # Неполный месяц сравнивается с теми же числами, полный — с месяцем целиком.
        self.assertEqual(
            compare("2025-11-01", "2025-12-30"),
            ["2025-11-01", "2025-11-30", "2025-12-01", "2025-12-30"],
        )
        self.assertEqual(
            compare("2025-12-01", "2026-01-10"),
            ["2025-12-01", "2025-12-10", "2026-01-01", "2026-01-10"],
        )
        self.assertEqual(
            compare("2024-02-01", "2024-03-30"),
            ["2024-02-01", "2024-02-29", "2024-03-01", "2024-03-29"],
        )
        self.assertEqual(
            compare("2024-02-01", "2024-03-31"),
            ["2024-02-01", "2024-02-29", "2024-03-01", "2024-03-31"],
        )
        self.assertIsNone(compare("2025-09-30", "2025-10-31"))
        self.assertEqual(
            compare("2025-09-01", "2025-11-05", ("2025-10-01", "2025-10-31")),
            ["2025-09-01", "2025-09-30", "2025-10-01", "2025-10-31"],
        )

    def test_own_name(self):
        ids = self.month()

        def name(tx, text, category="Маркетплейсы и техника"):
            with db.session(True) as c:
                ledger.edit(
                    c, ledger.Edit(tx=tx, kind="expense", category=category, name=text, once=False)
                )
            return next(t for t in self.report()["rows"] if t["id"] == tx)

        cash = name(ids["d08"], "  Новый   телефон ")
        self.assertEqual(
            (cash["merchant"], cash["renamed_from"], cash["description"], cash["category"]),
            ("Новый телефон", "Банкомат", "Банкомат", "Маркетплейсы и техника"),
        )
        sellers = {m["name"]: m["gross"] for m in self.report()["merchants"]}
        self.assertEqual(sellers["Новый телефон"], 300000)
        # Одинаковые названия объединяются, строка выписки остаётся прежней.
        name(ids["d09"], "новый телефон")
        sellers = {m["key"]: (m["count"], m["gross"]) for m in self.report()["merchants"]}
        self.assertEqual(sellers["новый телефон"], (2, 450000))
        self.assertEqual(cash["sources"][0]["row"]["description"], "Банкомат")
        # Правило прежнего названия вручную названную операцию не меняет.
        with db.session(True) as c:
            rule = ledger.Rule(merchant_key="Банкомат", merchant="Наличные", category="Другое")
            rule.token = ledger.plan(c, rule)["token"]
            ledger.save_rule(c, rule)
        # Отмена возвращает прежнее название владельца, пустое поле — название по правилу.
        self.assertEqual(name(ids["d08"], "Планшет")["merchant"], "Планшет")
        with db.session(True) as c:
            ledger.undo(c, ids["d08"])
        row = next(t for t in self.report()["rows"] if t["id"] == ids["d08"])
        self.assertEqual((row["merchant"], row["renamed_from"]), ("Новый телефон", "Наличные"))
        self.assertEqual(name(ids["d08"], "")["merchant"], "Наличные")
        # Отмена единственного решения возвращает операцию к выписке.
        with db.session(True) as c:
            ledger.undo(c, ids["d09"])
        row = next(t for t in self.report()["rows"] if t["id"] == ids["d09"])
        self.assertEqual((row["merchant"], row["renamed_from"], row["category"]), ("Поезд", "", ""))
        # Решения прежних версий читаются без названия.
        name(ids["d09"], "Поездка")
        with db.session(True) as c:
            c.execute("UPDATE decisions SET value=json_remove(value,'$.name')")
        row = next(t for t in self.report()["rows"] if t["id"] == ids["d09"])
        self.assertEqual(
            (row["merchant"], row["kind"], row["status"]), ("Поезд", "expense", "confirmed")
        )

    def test_undo_steps(self):
        ids = self.month()
        tx = ids["d06"]

        def edit(category):
            with db.session(True) as c:
                ledger.edit(c, ledger.Edit(tx=tx, kind="expense", category=category, once=False))

        def undo():
            with db.session(True) as c:
                ledger.undo(c, tx)

        def state():
            t = next(t for t in self.report()["rows"] if t["id"] == tx)
            return t["kind"], t["category"], t["origin"], t["decision"] is not None

        clean = state()
        self.assertEqual(clean, ("transfer", "", ledger.BANK, False))
        first, second = [("expense", name, ledger.OWNER, True) for name in ("Дом", "Подарки")]
        # Каждая отмена снимает ещё одно решение и не возвращает отменённое.
        edit("Дом")
        edit("Подарки")
        self.assertEqual(state(), second)
        undo()
        self.assertEqual(state(), first)
        undo()
        self.assertEqual(state(), clean)
        self.assertRaises(ValueError, undo)
        # Новая правка между отменами не мешает дойти до начала.
        edit("Дом")
        edit("Подарки")
        undo()
        edit("Подарки")
        undo()
        self.assertEqual(state(), first)
        undo()
        self.assertEqual(state(), clean)
        self.check_expected("month")
        with db.session() as c:
            count = c.execute("SELECT count(*) FROM decisions WHERE tx=?", (tx,)).fetchone()[0]
        self.assertEqual(count, 10)

    def test_insights_habits(self):
        """Дни недели и время суток считаются по покупкам за весь период, а не за последний месяц."""
        self.month()
        self.load(upload("suggestions"))
        with db.session() as c:
            fact = insights.collect(c, report.Filters())[0]
        rows = self.report()["rows"]
        once = report.oneoffs(rows)
        usual = {r["id"]: r for r in rows if r["kind"] == "expense" and r["id"] not in once}
        self.assertEqual({r["date"][:7] for r in usual.values()}, {"2026-02", "2026-03"})
        values = {v["label"]: v for v in fact.values}
        found = []
        for n, name in enumerate(insights.WEEK):
            group = [r for r in usual.values() if date.fromisoformat(r["date"]).weekday() == n]
            value = values.get(f"{name.capitalize()} · сумма")
            self.assertEqual(sorted(value["rows"] if value else []), sorted(r["id"] for r in group))
            if value:
                self.assertEqual(value["text"], insights.rub(insights.paid(group)))
                found += value["rows"]
        self.assertEqual(sorted(found), sorted(usual))
        timed = [i for v in fact.values if v["label"].startswith("Время суток") for i in v["rows"]]
        self.assertEqual(set(timed), {i for i, r in usual.items() if r["time"]})

    def test_insights_without_statements(self):
        """Месяц без выписок — не месяц без расходов, в том числе для модели."""

        def moved(name, days):
            u = upload(name)
            for a, b in days:
                u.transactions = u.transactions.replace(a, b)
                u.statements = u.statements.replace(a, b)
            return u

        def collect(**f):
            with db.session() as c:
                return insights.collect(c, report.Filters(**f))[0]

        def found(fact, word):
            return [line for line in fact.lines if word in line]

        self.month()
        self.load(moved("suggestions", [("2026-03-31", "2026-04-30"), ("2026-03", "2026-04")]))
        fact = collect()
        self.assertEqual(found(fact, "→"), [])
        self.assertEqual(found(fact, "- Март"), ["- Март: выписок нет, расходы неизвестны"])
        self.assertFalse([v for v in fact.values if "март" in v["label"].lower()])
        self.assertTrue([v for v in fact.values if "апрель" in v["label"]])
        # Обзор решает так же.
        self.assertIsNone(self.report()["comparison"])
        # Период шире выписок не добавляет пустых месяцев и не делает неполный месяц полным.
        wide = collect(start="2025-12-01", end="2026-06-30")
        months = [line for line in wide.lines if "дней в расчёте" in line]
        self.assertEqual([line.split(":")[0] for line in months], ["- Февраль", "- Апрель"])
        self.assertEqual(found(wide, "→") + found(wide, "- Январь") + found(wide, "- Май"), [])
        # С выписками за март сравнение появляется, о неполном покрытии сказано.
        self.load(upload("suggestions"))
        fact = collect()
        self.assertEqual(len(found(fact, "- Сравнение")), 2)
        self.assertIn(
            "выписки есть не за все эти дни", found(fact, "- Сравнение февраль → март")[0]
        )
        change = {v["label"]: v["text"] for v in fact.values}["февраль → март · изменение"]
        february = report.matched(
            [("2026-02-01", "2026-02-28"), ("2026-03-01", "2026-03-31")],
            None,
            self.report()["coverage"],
        )
        self.assertEqual(february[0], ("2026-02-01", "2026-02-28"))
        net = {m["start"]: m["net_expenses"] for m in self.report()["months"]}
        self.assertEqual(change, insights.signed(net["2026-03-01"] - net["2026-02-01"]))

    def test_insights_partial_month(self):
        """Неполный месяц подписан и в тексте для модели, и в табличке на экране."""
        self.month()
        self.load(upload("suggestions"))
        with db.session() as c:
            short = insights.collect(c, report.Filters(end="2026-03-10"))[0]
            full = insights.collect(c, report.Filters())[0]
        labels = [v["label"] for v in short.values]
        self.assertIn("Продукты · март (неполный)", labels)
        self.assertIn("Март (неполный) · расходы", labels)
        self.assertFalse([x for x in labels if x.endswith("· март")])
        self.assertIn("март (неполный) {F", short.text)
        # Такие суммы по-прежнему сравниваются с другими месяцами той же статьи.
        kinds = dict(zip(labels, short.kinds, strict=True))
        self.assertEqual(kinds["Продукты · март (неполный)"], kinds["Продукты · февраль"])
        self.assertIn("Продукты · март", [v["label"] for v in full.values])
        self.assertNotIn("март (неполный)", full.text)

    def test_insights_oneoffs(self):
        """Крупные разовые покупки те же, что в обзоре, а продавцы без названия не склеиваются."""

        def buy(day, amount, text, **fields):
            return day, -amount, text, dict(hint="expense", raw_type="Оплата") | fields

        self.transfers(
            *(buy(f"2026-02-{n:02}", 10000, "Кафе", merchant="Кафе") for n in range(1, 21)),
            buy("2026-03-01", 200000, "Стол", merchant="Склад"),
            buy("2026-03-02", 9000000, "Мебель на заказ"),
            buy("2026-03-03", 8000000, "Ремонт окон"),
            *(buy(f"2026-03-{n}", 5000, f"Киоск {'абв'[n - 20]}") for n in (20, 21, 22)),
            *(buy(f"2026-03-{n}", 7000, "Абонемент") for n in (24, 25, 26)),
        )
        amounts = {r["id"]: -r["amount"] for r in self.report()["rows"]}
        for period in ({}, dict(start="2026-03-01", end="2026-03-31")):
            filters = report.Filters(**period)
            with db.session() as c:
                fact = insights.collect(c, filters)[0]
                parts = insights.view(c, filters)["headline"]["parts"]
            large = next(p for p in parts if p["name"] == "Крупные разовые покупки")
            self.assertEqual({*large["rows"]}, {*self.report()["oneoffs"]})
            usual = next(
                v for v in fact.values if v["label"].endswith("без крупных разовых покупок")
            )
            self.assertFalse({*usual["rows"]} & {*large["rows"]})
            # Одинаковая сумма в трёх разных киосках — не повторяющийся платёж.
            again = [v for v in fact.values if v["label"].endswith("повторяющаяся сумма")]
            self.assertEqual(
                sorted(amounts[v["rows"][0]] for v in again if insights.UNNAMED in v["label"]),
                [7000],
            )
        self.assertEqual({amounts[i] for i in self.report()["oneoffs"]}, {200000, 9000000, 8000000})

    def test_insights_savings(self):
        """Экономия не считается от разовых покупок и необходимых расходов."""
        self.suggestions()
        self.rule("Капремонт", kind="expense")
        rows = self.by_row()
        large, other = rows["demo_main", 9], rows["demo_wallet", 3]
        self.assertEqual((large["category"], large["net"]), (other["category"], 90000))
        with db.session() as c, patch.object(report, "oneoffs", lambda rows: [large["id"]]):
            fact = insights.collect(c, report.Filters())[0]
        saving = " · экономия за 30 дней при снижении на 10 %"
        found = {v["label"]: v for v in fact.values if v["label"].endswith(saving)}
        value = found[other["category"] + saving]
        self.assertEqual(value["rows"], [other["id"]])
        expected = report.ratio(other["net"] * 3, self.report()["days"])
        self.assertEqual(value["text"], insights.rub(expected))
        self.assertIn("Жильё и ЖКХ", fact.text)
        self.assertNotIn("Жильё и ЖКХ" + saving, found)
        self.assertLessEqual(insights.NEEDED, set(CATEGORIES))

    def test_unlabelled_person_stays_local(self):
        """Получатель перевода может быть человеком и без метки. Имя из правила не уходит в модель."""
        u = upload("suggestions")
        u.transactions = u.transactions.replace(
            "Перевод СБП,Перевод получателю,,expense,,,",
            "Перевод СБП,Получатель,,expense,friend1,,",
        ).replace("Демо Такси,", "friend2,")
        u.transactions = u.transactions.replace("Оплата,Поездка,", ",Перевод за поездку,")
        self.assertEqual([u.transactions.count(name) for name in ("friend1", "friend2")], [1, 1])
        self.load(u)
        self.rule("friend1", merchant="Няня Маша", kind="expense", category="Другое")
        self.rule("friend2", merchant="Сосед Коля")
        self.rule("ozon ru", merchant="Озон")
        with db.session() as c:
            sent = extract.directory(c), insights.collect(c, report.Filters())[0].text
        for text in sent:
            for name, secret in (("friend1", "Маша"), ("friend2", "Коля")):
                self.assertNotIn(secret, text)
                self.assertIn(name, text)
            # Новое название магазина по-прежнему передаётся.
            self.assertIn("Озон", text)
        rows = {r["source_name"]: r for r in self.report()["rows"]}
        self.assertEqual(
            (rows["friend1"]["merchant"], rows["friend1"]["personal"]), ("Няня Маша", True)
        )
        self.assertFalse(rows["OZON.RU"]["personal"] or rows["Капремонт"]["personal"])

    def test_deposit(self):
        u = upload("month")
        before = u.transactions
        u.transactions = before.replace("Свой кошелёк", "KARTA-VKLAD RUS")
        self.assertNotEqual(u.transactions, before)
        self.load(u)
        report = self.report()
        rows = [t for t in report["rows"] if t["description"] == "KARTA-VKLAD RUS"]
        self.assertTrue(rows)
        for t in rows:
            self.assertEqual(
                (t["kind"], t["status"], t["net"], t["candidates"]), ("savings", "proposed", 0, [])
            )
        # Вклад не ждёт разбора и не попадает в списания без назначения.
        waiting = [t for t in report["rows"] if t["status"] == "unresolved" and t["amount"] < 0]
        self.assertEqual(
            report["metrics"]["unresolved_outgoing"], -sum(t["amount"] for t in waiting)
        )

    def test_own_name_stays_local(self):
        self.suggestions()
        row = self.by_row()["demo_main", 2]
        with db.session(True) as c:
            self.assertIn("Продукты 24", extract.directory(c))
            for t in ledger.entries(c).values():
                if t["merchant"] == "Продукты 24":
                    change = dict(tx=t["id"], kind=t["kind"], category="Продукты", once=False)
                    ledger.edit(c, ledger.Edit(name="Подарок маме", **change))
            text = extract.directory(c)
        self.assertEqual(self.by_row()["demo_main", 2]["merchant"], "Подарок маме")
        self.assertEqual(row["merchant"], "Продукты 24")
        self.assertNotIn("Подарок", text)
        self.assertNotIn("Продукты 24", text)

    def test_oneoffs(self):
        def paid(tx, amount, key, once=False, kind="expense"):
            return dict(
                id=tx,
                amount=-amount,
                net=amount,
                merchant_key=key,
                once=once,
                kind=kind,
                date="2025-10-01",
                status="confirmed",
                origin="",
            )

        usual = [paid(n, 1000, "кафе") for n in range(1, 20)]
        rows = usual + [
            paid(20, 10000, "телефон"),
            paid(21, 9999, "чуть меньше"),
            paid(22, 50000, "аренда"),
            paid(23, 50000, "аренда"),
            paid(24, 90000, "перевод", kind="transfer"),
            paid(25, 700, "отмечено", once=True),
        ]
        # Повторные крупные платежи и переводы не предлагаются, отметка владельца действует всегда.
        self.assertEqual(report.oneoffs(rows), [20, 25])
        many = usual + [paid(n, 10000 + n, str(n)) for n in range(30, 40)]
        self.assertEqual(report.oneoffs(many), [39, 38, 37, 36, 35])
        self.assertEqual(report.oneoffs([]), [])

    def test_recurring(self):
        def paid(day, amount=-55501, key="дом", kind="expense"):
            return dict(date=day, amount=amount, merchant_key=key, merchant=key, kind=kind)

        rows = [paid(f"2025-{month}-07") for month in (10, 11, 12)]
        rows += [paid("2025-10-07", -20000, "такси")] * 3
        rows += [paid(f"2025-10-0{n}", -100 - n, "кафе") for n in range(1, 5)]
        rows += [paid(f"2025-10-0{n}", 700, "возврат", "refund") for n in range(1, 5)]
        found = report.recurring(rows)
        self.assertEqual([(r["name"], r["count"], r["total"]) for r in found], [("дом", 3, 166503)])
        self.assertEqual(found[0]["dates"], ["2025-10-07", "2025-11-07", "2025-12-07"])

    def test_comparison_without_base(self):
        """Отрицательная или нулевая база не даёт процентов."""
        row = dict(date="2025-12-05", net=500, category="Дом")
        cuts = report.spans("2025-11-01", "2025-12-31", "month")
        for net in (0, -300):
            rows = [row, dict(row, date="2025-11-05", net=net)]
            found = report.comparison(rows, cuts, None, {"a": [["2025-11-01", "2025-12-31", ""]]})
            self.assertEqual((found["percent"], found["change"]), (None, 500 - net))
        # Месяц без выписок — это не месяц без расходов.
        only = {"a": [["2025-12-01", "2025-12-31", ""]]}
        self.assertIsNone(report.comparison(rows, cuts, None, only))
        self.assertFalse(report.loaded(only, "2025-11-01", "2025-11-30"))

    def test_upgrade_from_first_version(self):
        old = self.root / "old.db"
        with (
            patch.dict(os.environ, FIN_DB=str(old)),
            patch.object(db, "MIGRATIONS", db.MIGRATIONS[:1]),
        ):
            db.migrate()
            with db.session() as c:
                self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 1)
        db.backup(old, self.root / "copy.db")
        with patch.dict(os.environ, FIN_DB=str(self.root / "copy.db")):
            db.migrate()
            ids = self.month()
            self.spend(ids["d06"])
            self.check_expected("after_confirm_d06_only")
