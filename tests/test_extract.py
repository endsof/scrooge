import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app import aliases, db, extract, ledger, pdftext
from app.importer import Upload, process
from codex import service

FAKE = Path(__file__).with_name("fake_codex.py")
A, B = b"%PDF-1.7 alpha", b"%PDF-1.7 beta"


class Extract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("codex", "pdftotext"):
            tool = self.root / name
            tool.write_text(f"#!{sys.executable}\n" + FAKE.read_text(encoding="utf8"))
            tool.chmod(0o755)
        # Настоящий сервис с подменой вместо Codex. Приложение ходит к нему по сети.
        self.service = service.server(port=0)
        threading.Thread(target=self.service.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.service.server_close)
        self.addCleanup(self.service.shutdown)
        self.url = f"http://127.0.0.1:{self.service.server_port}"
        extract.state["at"] = 0.0
        env = patch.dict(
            os.environ,
            FIN_DB=str(self.root / "test.db"),
            CODEX_URL=self.url,
            CODEX_HOME=str(self.root),
            CODEX_BIN=str(self.root / "codex"),
            PATH=f"{self.root}:{os.environ['PATH']}",
        )
        env.start()
        self.addCleanup(env.stop)
        db.migrate()

    def state(self):
        with db.session() as c:
            return extract.overview(c)

    def parse(self, data):
        job = extract.start(data, "выписка.pdf")
        for _ in range(200):
            found = next(j for j in self.state()["jobs"] if j["id"] == job)
            if found["status"] != "running":
                return found
            time.sleep(0.05)
        self.fail("Разбор не закончился")

    def load(self, jobs):
        """Проходит тот же путь, что и экран импорта."""
        parts = [p for j in jobs for p in j["parts"]]
        choice = extract.Choice(
            jobs=[j["id"] for j in jobs],
            accounts={p["key"]: p["account"] or p["suggested"] for p in parts},
        )
        with db.session() as c:
            u = Upload(**extract.build(c, choice))
            preview = process(c, u)
        u.token = preview["token"]
        with db.session(True) as c:
            process(c, u, True)
        with db.session(True) as c:
            extract.finish(c, choice)
        return preview

    def report(self):
        with db.session() as c:
            return ledger.dashboard(c, ledger.Filters())

    def test_full_path(self):
        jobs = [self.parse(A), self.parse(B)]
        self.assertEqual([j["error"] for j in jobs], ["", ""])
        self.assertEqual([j["parts"][0]["count"] for j in jobs], [6, 3])
        self.assertEqual(jobs[0]["parts"][0]["suggested"], "Демо Альфа · дебетовая *1111")
        preview = self.load(jobs)
        self.assertEqual([d["status"] for d in preview["documents"]], ["verified"] * 2)
        report = self.report()
        self.assertEqual(report["metrics"]["net_expenses"], 448000)
        self.assertEqual(self.state()["jobs"], [])
        # Обе пары найдены по меткам, хотя время расходится на часы и сутки.
        pairs = report["clear_pairs"]
        self.assertEqual(
            [(p["why"], p["sure"]) for p in pairs],
            [("номер счёта совпал", True), ("получатель или отправитель — вы", True)],
        )
        rows = {r["id"]: r for r in report["rows"]}
        self.assertEqual({rows[p["a"]]["amount"] for p in pairs}, {-700000, -500000})
        # Перевод другому человеку остаётся вопросом, но подписан настоящим именем.
        other = [r for r in report["rows"] if r["status"] == "unresolved" and r["amount"] < 0]
        self.assertEqual([r["merchant"] for r in other], ["Мария Сергеевна К."])
        # Телефон узнан как свой только после подтверждения пары.
        phone = next(a for a in report["aliases"] if a["kind"] == "ТЕЛЕФОН")
        self.assertFalse(phone["own"])
        with db.session(True) as c:
            ledger.pair_all(c, [[p["a"], p["b"]] for p in pairs])
        phone = next(a for a in self.report()["aliases"] if a["kind"] == "ТЕЛЕФОН")
        self.assertTrue(phone["own"])
        # Правило для человека работает по метке.
        change = ledger.Rule(
            merchant_key=other[0]["merchant_key"], merchant="Аренда", kind="expense"
        )
        with db.session(True) as c:
            change.token = ledger.plan(c, change)["token"]
            ledger.save_rule(c, change)
        self.assertEqual(self.report()["metrics"]["net_expenses"], 648000)
        self.assertEqual(self.report()["rules"][0]["title"], "Мария Сергеевна К.")

    def test_nothing_personal_leaves(self):
        self.load([self.parse(A), self.parse(B)])
        extract.start(A + b" again", "ещё.pdf")
        time.sleep(1)
        sent = (self.root / "prompts.txt").read_text(encoding="utf8")
        for secret in ("тестов", "мария", "сергеевна", "1111", "2222", "40817", "912", "улица"):
            self.assertNotIn(secret, sent.casefold().replace("ул. тестовая", "улица"), secret)
        self.assertIn("[ЛИЦО", sent)
        # В строках выписок хранятся метки. Настоящие значения есть только в таблице подмен.
        with db.session() as c:
            stored = "".join(r[0] for r in c.execute("SELECT original FROM source_rows"))
            digits = [r[0] for r in c.execute("SELECT value FROM aliases WHERE kind='СЧЁТ'")]
        self.assertNotIn("Мария", json.loads('"' + stored.replace('"', "") + '"'))
        self.assertEqual({len(d) for d in digits}, {4})

    def test_repeat_and_known_account(self):
        self.load([self.parse(A)])
        calls = (self.root / "prompts.txt").stat().st_size
        again = self.parse(A)
        # Тот же файл не отправляется повторно, а счёт уже известен.
        self.assertEqual((self.root / "prompts.txt").stat().st_size, calls)
        self.assertEqual(again["parts"][0]["account"], "Демо Альфа · дебетовая *1111")
        choice = extract.Choice(
            jobs=[again["id"]], accounts={again["parts"][0]["key"]: again["parts"][0]["account"]}
        )
        with db.session() as c:
            self.assertTrue(process(c, Upload(**extract.build(c, choice)))["empty"])
            self.assertRaises(
                ValueError, extract.build, c, extract.Choice(jobs=[again["id"]], accounts={})
            )

    def test_failures(self):
        for mode, text in (("tool", "инструмент"), ("fail", "usage limit")):
            (self.root / "mode").write_text(mode)
            self.assertIn(text, self.parse(A)["error"])
        (self.root / "mode").write_text("")
        self.assertEqual(self.parse(A)["status"], "ready")
        self.assertRaises(ValueError, extract.start, b"MZ", "x")
        with db.session(True) as c:
            c.execute("UPDATE extractions SET status='running'")
        extract.interrupted()
        self.assertIn("перезапустили", self.state()["jobs"][0]["error"])
        with patch.dict(os.environ, CODEX_BIN="/нет/codex"):
            self.assertIn("не установлен", self.parse(A)["error"])

    def test_service(self):
        self.assertTrue(extract.connected())
        # Чужой запрос без заголовка, лишний путь и неполное тело до Codex не доходят.
        for path, headers, body in (
            ("/ask", {}, b'{"prompt":"x","schema":{}}'),
            ("/other", {"X-Fin": "1"}, b'{"prompt":"x","schema":{}}'),
            ("/ask", {"X-Fin": "1"}, b'{"prompt":"x"}'),
            ("/ask", {"X-Fin": "1"}, b"[]"),
        ):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(urllib.request.Request(self.url + path, body, headers))
            self.assertEqual(caught.exception.code, 400)
            caught.exception.close()
        self.assertFalse((self.root / "prompts.txt").exists())
        # Сервис остановлен. Приложение работает, а выписку можно выбрать ещё раз.
        with patch.dict(os.environ, CODEX_URL="http://127.0.0.1:9"):
            self.assertIn("не отвечает", self.parse(A)["error"])
            self.assertFalse(extract.connected())
        self.assertEqual(self.parse(A)["status"], "ready")

    def wrong(self, change):
        """Разбор, в котором модель каждый раз ошибается одинаково."""
        real, prompts = extract.ask, []

        def ask(prompt, schema):
            answer = real(prompt, schema)
            if "rows" in answer:
                prompts.append(prompt)
                change(answer["rows"])
            return answer

        with patch.object(extract, "ask", ask):
            result = extract.extract(A, aliases.Masker(), "", "x")[0]
        return result, prompts

    def test_invented_values(self):
        def amount(rows):
            rows[0]["amount"] = "1 250,60"

        result, prompts = self.wrong(amount)
        self.assertEqual(len(prompts), 2)
        self.assertIn("суммы нет в тексте", prompts[1])
        self.assertIn("Суммы нет", result["manifest"]["issues"][0]["message"])

        def skip(rows):
            del rows[3]

        result, prompts = self.wrong(skip)
        self.assertIn("похожа на пропущенную", prompts[1])
        self.assertEqual(len(result["notes"]), 1)

        def extra(rows):
            rows[0].update(raw_type="Оплата", bank_tx_id="123456", balance="77,00", time="11:11")
            rows[1].update(date="2026-12-25")

        result, _ = self.wrong(extra)
        first = result["rows"][0]
        self.assertEqual(
            (first["raw_type"], first["bank_tx_id"], first["balance_after_minor"], first["time"]),
            ("", "", None, ""),
        )
        self.assertIn("Даты нет", result["manifest"]["issues"][0]["message"])

    def test_one_name_per_description(self):
        def rows(*names, text="KINOTEATR ZVEZDA", hint="expense"):
            return [dict(description=text, merchant=n, hint=hint) for n in names]

        def names(items, merchants=""):
            extract.unify(items, merchants)
            return [r["merchant"] for r in items]

        two = ("Кинотеатр Звезда", "Kinoteatr Zvezda", "Кинотеатр Звезда")
        self.assertEqual(names(rows(*two)), ["Кинотеатр Звезда"] * 3)
        # Название из справочника важнее частого.
        directory = "Kinoteatr Zvezda — Развлечения"
        self.assertEqual(names(rows(*two), directory), ["Kinoteatr Zvezda"] * 3)
        self.assertEqual(names(rows("Звезда", "")), ["Звезда"] * 2)
        self.assertEqual(names(rows("Ozon", "", "")), ["Ozon", "", ""])
        # Разные описания и переводы не смешиваются.
        shops = rows("Продукты 24", text="PRODUKTY 24") + rows("Продукты 36", text="PRODUKTY 36")
        self.assertEqual(names(shops), ["Продукты 24", "Продукты 36"])
        self.assertEqual(names(rows("[ЛИЦО1]", "", hint="transfer")), ["[ЛИЦО1]", ""])

        def split(answer):
            answer[0].update(description="KOFE DOMA MOSKVA", merchant="KOFE DOMA")
            answer[4].update(hint="expense", description="KOFE DOMA MOSKVA", merchant="Кофе Дома")

        result, _ = self.wrong(split)
        same = {r["merchant"] for r in result["rows"] if r["description"] == "KOFE DOMA MOSKVA"}
        self.assertEqual(same, {"Кофе Дома"})

    def test_same_person_and_numbers(self):
        m = aliases.Masker()
        people = ("КРЫЛОВА МАРИЯ СЕРГЕЕВНА", "Мария Сергеевна К.", "К. Мария Сергеевна")
        self.assertEqual(len({m.hide(p).strip() for p in people}), 1)
        phones = ("+7 912 345-67-89", "89123456789", "8 (912) 345-67-89")
        self.assertEqual(len({m.hide(p).strip() for p in phones}), 1)
        cards = ("2202 2012 3456 4321", "2202 20** **** 4321", "•••• 4321", "*4321")
        self.assertEqual(len({m.hide(p).strip() for p in cards}), 1)
        for line in ("05.10.2026 12:30  1 540,50", "8 912 345,67", "OZON 1 234 567,00", "· 2026"):
            self.assertEqual(m.hide(line), line)

    def test_printed_amounts(self):
        for line, amount, expected in (
            ("x 1 540,50 ₽", 154050, True),
            ("x 1 540,50", 54050, False),
            ("150,00", 15000, True),
            ("+150 ₽", 15000, True),
            ("1500", 15000, False),
            ("01.03.2026 120,00", 12000, True),
            ("150,05", 15000, False),
            ("1,540.50", 154050, True),
        ):
            self.assertEqual(pdftext.has_amount(line, amount), expected, line)
        self.assertEqual(pdftext.minor("−1 540,5 ₽"), 154050)
        self.assertIsNone(pdftext.minor("нет"))
        self.assertTrue(re.search("скан", self.empty_pdf()))

    def empty_pdf(self):
        (self.root / "pdftotext").write_text("#!/bin/sh\ncat > /dev/null\nprintf ' \\f'\n")
        with self.assertRaises(ValueError) as caught:
            pdftext.read(A)
        return str(caught.exception)
