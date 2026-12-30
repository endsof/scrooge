import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import db, ledger
from app.contract import CATEGORIES, parse, reconcile
from app.importer import Upload, process, rollback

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
            return ledger.dashboard(c, ledger.Filters(**f))

    def ids(self):
        return {r["sources"][0]["row"]["bank_tx_id"]: r["id"] for r in self.report()["rows"]}

    def check_expected(self, name, imported=None):
        data = self.report()
        values = {
            **(imported or {}),
            **data["metrics"],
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
        for a, b in EXPECTED["month"]["matching_pairs"]:
            with db.session(True) as c:
                self.assertIn(ids[b], ledger.entries(c)[ids[a]]["candidates"])
                ledger.pair(c, ids[a], ids[b])
                self.assertRaises(ValueError, ledger.pair, c, ids[a], ids[b])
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
        self.assertEqual(self.report()["categories"]["Проживание"], 250000)
        self.assertEqual(self.load(upload("overlap"))["new_transactions"], 1)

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
        u.statements = u.statements.replace('"1.0"', '"2.0"')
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
        self.assertEqual(self.report(without_once=True)["metrics"]["net_expenses"], 610000)
        with db.session(True) as c:
            ledger.undo(c, ids["d08"])
            for name in ("Отдых", "Дорога"):
                event = c.execute("INSERT INTO events(name) VALUES(?)", (name,)).lastrowid
                c.execute(
                    "INSERT INTO event_members VALUES(?,?,'included','manual','')",
                    (event, ids["d09"]),
                )
        self.assertEqual(self.report()["metrics"]["net_expenses"], 610000)
        self.assertEqual(self.report(without_events=True)["metrics"]["net_expenses"], 460000)

    def test_reverse_and_text(self):
        u = upload()
        u.transactions = "\ufeff" + u.transactions.replace("Кафе, зал 1", '=1+1, <i>""зал""</i>')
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
        self.assertEqual(len(d["warnings"]), 2)
        self.assertEqual(d["status"], "verified")
        u.transactions = u.transactions.replace("07:59,2026-02-11", "07:59,2026-02-10")
        self.assertTrue(self.preview(u)["blocked"])
        self.assertTrue(self.preview(upload(period_basis="unknown"))["documents"][0]["warnings"])

    def test_pair_undo_and_limits(self):
        ids = self.month()
        with db.session(True) as c:
            ledger.unpair(c, ids["d02"])
            t = ledger.entries(c)
            self.assertIsNone(t[ids["w01"]]["pair"])
            self.assertEqual(t[ids["d02"]]["status"], "unresolved")
            self.assertRaises(ValueError, ledger.pair, c, ids["d03"], ids["w01"])
            self.assertRaises(
                ValueError,
                ledger.edit,
                c,
                ledger.Edit(tx=ids["w01"], kind="expense", category="", once=False),
            )
        self.assertEqual(self.report(account="demo_wallet")["metrics"]["net_expenses"], 70000)
        self.assertEqual(ledger.ratio(3, 2), 2)
        self.assertEqual(ledger.ratio(-3, 2), -2)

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
        self.assertEqual(kind("Перевод на вклад", "savings"), ("savings", ledger.HINT))
        self.assertEqual(kind("Выдача наличных", "expense")[0], "cash")
        self.assertEqual(kind("Прочее", "refund", 100), ("refund", ledger.HINT))

    def test_versions(self):
        for name, version in (("month", "1.1"), ("suggestions", "1.0")):
            u = upload(name)
            manifest = json.loads(u.statements)
            manifest["schema_version"] = version
            u.statements = json.dumps(manifest)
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
        prompt = (ROOT.parent / "prompts" / "PDF_TO_CSV.md").read_text(encoding="utf8")
        self.assertIn((ROOT / "suggestions/transactions.csv").read_text().split("\n")[0], prompt)
        for category in CATEGORIES:
            self.assertIn(category, prompt)
        # База помнит версию формата каждой партии.
        self.load(upload())
        self.load(upload("suggestions"))
        with db.session() as c:
            versions = [r[0] for r in c.execute("SELECT schema_version FROM batches ORDER BY id")]
        self.assertEqual(versions, ["1.0", "1.1"])

    def test_clear_pairs(self):
        self.suggestions()
        rows = {r["id"]: r for r in self.report()["rows"]}
        found = self.report()["clear_pairs"]
        self.assertEqual([(p["gap"], p["sure"]) for p in found], [(1, True), (2, True), (4, True)])
        couples = [[p["a"], p["b"]] for p in found]
        # Одинаковая сумма в соседние дни не путает пары, отмена связана в пределах счёта.
        self.assertEqual(rows[couples[2][0]]["account"], rows[couples[2][1]]["account"])
        with db.session(True) as c:
            for wrong in ([], couples + couples[:1], [[couples[0][0], couples[2][1]]]):
                self.assertRaises(ValueError, ledger.pair_all, c, wrong)
            ledger.pair_all(c, couples)
        self.check_expected("suggestions_after_pairs")
        self.assertEqual(self.report()["clear_pairs"], [])
        with db.session(True) as c:
            ledger.unpair(c, couples[2][0])
        self.assertEqual(len(self.report()["clear_pairs"]), 1)

    def test_doubtful_pairs(self):
        u = upload("suggestions")
        u.transactions = u.transactions.replace(
            "2026-03-04,operation,12:01", "2026-03-04,operation,"
        )
        u.transactions = u.transactions.replace("operation,18:04", "operation,21:04")
        self.load(u)
        found = self.report()["clear_pairs"]
        self.assertEqual([p["sure"] for p in found], [True, False, False])
        self.assertEqual({p["gap"] for p in found if not p["sure"]}, {None, 184})
        # Два равных перевода почти в одно время неразличимы. Общего подтверждения нет.
        u = upload("suggestions")
        u.transactions = u.transactions.replace(
            "2026-03-05,operation,12:02", "2026-03-04,operation,12:02"
        )
        with db.session(True) as c:
            rollback(c, 1)
        self.load(u)
        self.assertEqual([p["gap"] for p in self.report()["clear_pairs"]], [4])

    def test_rules(self):
        self.suggestions()
        with db.session(True) as c:
            ledger.pair_all(c, [[p["a"], p["b"]] for p in ledger.clear_pairs(ledger.entries(c))])
        plan = self.rule("Капремонт", save=False, kind="expense")
        self.assertEqual((len(plan["changes"]), plan["delta"]), (2, 500000))
        self.check_expected("suggestions_after_pairs")
        self.rule("Капремонт", kind="expense")
        self.check_expected("suggestions_after_rule")
        self.assertEqual(self.report()["categories"]["Жильё и ЖКХ"], 500000)
        # Возврат не становится покупкой, а категория действует на обе стороны.
        plan = self.rule("продукты 24", kind="expense", category="Дом и ремонт")
        self.assertEqual(plan["delta"], 0)
        self.assertEqual(self.report()["categories"]["Дом и ремонт"], 85050)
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
            self.assertRaises(ValueError, rollback, c, 1)
        self.load(upload())
        with db.session(True) as c:
            rollback(c, 2)
        self.assertEqual(len(self.report()["rules"]), 1)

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
