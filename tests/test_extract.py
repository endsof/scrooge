import json
import os
import re
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app import aliases, db, extract, insights, ledger, pdftext, report, trips
from app.importer import Upload, process
from codex import service

from .fake_codex import reply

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
            DEEPSEEK_KEY_FILE=str(self.root / "deepseek.key"),
            DEEPSEEK_URL="http://127.0.0.1:9",
            CODEX_BIN=str(self.root / "codex"),
            PATH=f"{self.root}:{os.environ['PATH']}",
        )
        env.start()
        self.addCleanup(env.stop)
        db.migrate()

    def state(self):
        with db.session() as c:
            return extract.overview(c)

    def parse(self, data, model="codex"):
        job = extract.start(data, "выписка.pdf", model)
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
            return report.dashboard(c, report.Filters())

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

    def deepseek(self, *replies):
        """Местный сервер вместо DeepSeek. Каждому запросу отвечает по очереди, затем правильно."""
        queue, seen = list(replies), []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.headers["Authorization"], body))
                code, text, status = queue.pop(0) if queue else (200, None, "completed")
                if text is None:
                    text = json.dumps(reply(body["input"], json.dumps(body["text"])))
                data = dict(
                    status=status,
                    output=[
                        dict(type="reasoning", content=[dict(type="output_text", text="мысли")]),
                        dict(type="message", content=[dict(type="output_text", text=text)]),
                    ],
                    usage=dict(input_tokens=1000, output_tokens=50),
                )
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def log_message(self, *args):
                pass

        fake = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=fake.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(fake.server_close)
        self.addCleanup(fake.shutdown)
        os.environ["DEEPSEEK_URL"] = f"http://127.0.0.1:{fake.server_port}/responses"
        return seen

    def test_deepseek(self):
        with patch("getpass.getpass", return_value="два слова"):
            self.assertRaises(SystemExit, service.save_key)
        self.assertIn("ключ", self.parse(A, "deepseek")["error"])
        with patch("getpass.getpass", return_value=" sk-test "), patch("builtins.print"):
            service.save_key()
        self.assertEqual(service.key_file().stat().st_mode & 0o777, 0o600)
        extract.state["at"] = 0.0
        self.assertTrue(extract.connected()["deepseek"])
        seen = self.deepseek()
        job = self.parse(A, "deepseek")
        self.assertEqual((job["error"], job["model"]), ("", "DeepSeek Flash"))
        self.assertEqual(job["usage"] | {"seconds": 0}, dict(seconds=0, input=2000, output=100))
        self.assertEqual({s[0] for s in seen}, {"Bearer sk-test"})
        self.assertEqual({s[1]["model"] for s in seen}, {"deepseek-flash"})
        self.assertEqual(seen[0][1]["reasoning"], {"effort": "high"})
        self.assertNotIn("tools", seen[0][1])
        self.assertNotIn("Мария", json.dumps(seen, ensure_ascii=False))
        # Тот же файл разбирают обе модели, результаты совпадают.
        other = self.parse(A)
        self.assertNotEqual(other["id"], job["id"])
        self.assertEqual(other["usage"] | {"seconds": 0}, dict(seconds=0, input=200, output=14))
        self.load([other])
        with db.session() as c:
            choice = extract.Choice(
                jobs=[job["id"]], accounts={job["parts"][0]["key"]: "Демо Альфа · дебетовая *1111"}
            )
            self.assertEqual(process(c, Upload(**extract.build(c, choice)))["new_transactions"], 0)

    def test_deepseek_failures(self):
        service.key_file().write_text("sk-test")
        ok = "completed"
        for replies, text in (
            ([(401, "sk-test", ok)], "не принял ключ"),
            ([(402, "", ok)], "закончились деньги"),
            ([(429, "", ok)] * 3, "ограничил"),
            ([(200, "{", ok)], "неполный"),
            ([(200, "{}", "incomplete")], "неполный"),
            ([(200, '{"sections":[{}]}', ok)] * 2, "не в том виде"),
        ):
            self.deepseek(*replies)
            with patch.object(service, "PAUSE", 0):
                error = self.parse(A, "deepseek")["error"]
            self.assertIn(text, error)
            self.assertNotIn("sk-test", error)
        # Разовые сбои не мешают.
        self.deepseek((503, "", ok), (200, '{"sections":1}', ok))
        with patch.object(service, "PAUSE", 0):
            self.assertEqual(self.parse(A, "deepseek")["status"], "ready")

    def analyse(self, wait=True, **filters):
        f = report.Filters(**filters)
        with db.session() as c:
            state = insights.view(c, f)
        insights.start(insights.Start(filters=f, model="codex", digest=state["digest"]))
        for _ in range(200):
            with db.session() as c:
                state = insights.view(c, f)
            if not wait or state["last"]["status"] != "running":
                return state
            time.sleep(0.02)
        self.fail("Разбор не закончился")

    def test_insights(self):
        with db.session() as c:
            empty = insights.view(c, report.Filters())
        self.assertEqual((empty["text"], empty["last"]), ("", None))
        with self.assertRaisesRegex(ValueError, "нет расходов"):
            self.analyse()
        self.load([self.parse(A), self.parse(B)])
        state = self.analyse()
        run = state["last"]
        self.assertEqual((run["status"], run["same"], run["model"]), ("ready", True, "Codex"))
        self.assertEqual(run["scope"], "1 – 30 ноября · Все счета")
        self.assertEqual(run["usage"] | {"seconds": 0}, dict(seconds=0, input=100, output=7))
        # Число из головы, неизвестный факт и вывод без опоры на факты отброшены.
        result = run["result"]
        self.assertEqual(
            ([i["section"] for i in result["items"]], result["dropped"]), (["Привычки"], 3)
        )
        self.assertEqual(result["items"][0]["title"], "Продукты 24 — главный магазин")
        before, n, after = result["items"][0]["parts"]
        self.assertEqual(result["items"][0]["rows"], [n])
        # Единица измерения не удвоилась, число посчитало приложение, за ним стоит операция.
        self.assertEqual((before, after), ("Ушло ", " за период."))
        found = result["facts"][str(n)]
        self.assertEqual((found["label"], found["text"]), ("Продукты 24", "1 251 ₽"))
        rows = {r["id"]: r for r in self.report()["rows"]}
        self.assertEqual([rows[i]["amount"] for i in found["rows"]], [-125050])
        self.assertEqual(set(result["facts"]), {str(p) for p in [n, result["summary"][1]]})
        # Сводка сверху делит расходы на части без повторов.
        top, net = state["headline"], self.report()["metrics"]["net_expenses"]
        self.assertEqual((top["net"], sum(p["net"] for p in top["parts"])), (net, net))
        self.assertEqual(sum(rows[i]["net"] for p in top["parts"] for i in p["rows"]), net)
        self.assertEqual(top["all"]["net"], net)
        # Другой период — другие факты, прежние выводы остаются с пометкой.
        with db.session() as c:
            other = insights.view(c, report.Filters(start="2026-11-05"))
        self.assertFalse(other["ready"]["same"])
        self.assertNotEqual(other["digest"], state["digest"])

    def test_insights_facts(self):
        self.load([self.parse(A), self.parse(B)])
        ids = {r["merchant"]: r["id"] for r in self.report()["rows"] if r["net"] > 0}
        with db.session(True) as c:
            trips.save(
                c, trips.Trip(name="Тайная", start="2026-11-05T00:00", end="2026-11-08T23:59")
            )
            change = dict(kind="expense", category="", once=False, reason="проверка")
            ledger.edit(c, ledger.Edit(tx=ids["Ozon"], name="Подарок Маше", **change))
            person = next(r for r in ledger.entries(c).values() if "Мария" in r["merchant"])
            ledger.edit(c, ledger.Edit(tx=person["id"], **change))
            fact, masker = insights.collect(c, report.Filters())
        # Имя, название поездки и своё название операции остаются в приложении.
        for secret in ("Тайная", "Подарок", "Маше", "Мария", "1111", "2222", "Демо"):
            self.assertNotIn(secret, fact.text)
        self.assertIn("[ЛИЦО", fact.text)
        self.assertIn("название {F", fact.text)
        # Каждое число прослеживается до операций, итоги совпадают с обзором.
        data = self.report()
        rows = {r["id"]: r for r in data["rows"]}
        values = {v["label"]: v for v in fact.values}
        for c in data["categories"]:
            value = values[c["name"]]
            self.assertEqual(value["text"], insights.rub(c["net"]))
            self.assertEqual(sum(rows[i]["net"] for i in value["rows"]), c["net"])
        net = data["metrics"]["net_expenses"]
        self.assertEqual(values["Расходы после возвратов"]["text"], insights.rub(net))
        self.assertEqual(values["Поездка Тайная"]["text"], insights.rub(data["trips"][0]["during"]))
        # Полосками сравниваются только суммы одного вида.
        kinds = dict(zip([v["label"] for v in fact.values], fact.kinds, strict=True))
        self.assertEqual(kinds["Продукты"], kinds["Маркетплейсы и техника"])
        self.assertNotEqual(kinds["Продукты"], kinds["Продукты · за 30 дней"])
        self.assertEqual((kinds["Медианный чек"], kinds["Продукты · доля"]), ("", ""))
        # Крупная разовая покупка не искажает привычки по дням недели.
        with db.session() as c, patch.object(report, "oneoffs", lambda rows: [ids["Ozon"]]):
            usual = insights.collect(c, report.Filters())[0]
        label = "Ноябрь · без крупных разовых покупок"
        self.assertEqual(
            {v["label"]: v["text"] for v in usual.values}[label], insights.rub(net - 300000)
        )
        week = [v for v in usual.values if v["label"].split(" · ")[0].lower() in insights.WEEK]
        self.assertNotIn(ids["Ozon"], {i for v in week for i in v["rows"]})
        # Исключённое в обзоре в разбор не попадает.
        with db.session() as c:
            less = insights.collect(c, report.Filters(without=[ids["Ozon"]]))[0]
        self.assertNotIn("Ozon", less.text)
        self.assertIn("исключил", less.text)
        # Имя в ответе восстанавливается для показа.
        answer = json.loads(json.dumps(reply(insights.PROMPT + fact.text, "summary")))
        result = insights.assemble(answer, fact, masker)
        self.assertTrue(result["items"][-1]["parts"][0].startswith("Мария Сергеевна"))

    def test_rule_name_stays_local(self):
        """Название, которое правило дало человеку, внешняя модель не получает."""
        self.load([self.parse(A), self.parse(B)])
        person = next(r for r in self.report()["rows"] if "Мария" in r["merchant"])

        def rule(key, name, **fields):
            change = ledger.Rule(merchant_key=key, merchant=name, **{"category": "Другое"} | fields)
            with db.session(True) as c:
                change.token = ledger.plan(c, change)["token"]
                ledger.save_rule(c, change)

        def sent():
            with db.session() as c:
                fact, masker = insights.collect(c, report.Filters())
                return extract.directory(c), fact, masker

        label = person["source_name"]
        rule(person["merchant_key"], "Няня Маша", kind="expense")
        # Название магазина личным не считается, оно нужно модели для единообразия.
        rule("кофе дома", "Кофейня у дома")
        directory, fact, masker = sent()
        for text in (directory, fact.text):
            self.assertNotIn("Маша", text)
            self.assertIn(label, text)
            self.assertIn("Кофейня у дома", text)
            self.assertNotIn("Кофе Дома", text)
        # Владелец видит своё название и на экране инсайтов.
        answer = json.loads(json.dumps(reply(insights.PROMPT + fact.text, "summary")))
        result = insights.assemble(answer, fact, masker)
        self.assertTrue(result["items"][-1]["parts"][0].startswith("Няня Маша"))
        # Магазин, объединённый с человеком, уходит под названием из выписки.
        rule("ozon", "Няня Маша")
        directory, fact, _ = sent()
        for text in (directory, fact.text):
            self.assertNotIn("Маша", text)
            self.assertIn("Ozon", text)
        # Человек, объединённый с известным магазином, личного названия не получает.
        rule("ozon", "", remove=True)
        rule(person["merchant_key"], "Ozon", kind="expense")
        rows = {r["source_name"]: r for r in self.report()["rows"]}
        self.assertFalse(rows[label]["personal"] or rows["Ozon"]["personal"])
        self.assertNotIn(label, sent()[0])

    def test_insights_text(self):
        fact = insights.Facts()
        fact("Сумма", "10 ₽")
        fact("Число", "27 оплат")
        for name in ("Кафе 12", "7"):
            fact.name(name)
        for text, parts in (
            ("В Кафе 12 ушло {F1} ₽.", ["В Кафе 12 ушло ", 1, "."]),
            ("{F1}", [1]),
            (
                "Прошло {F2} оплат, {F2} и {F1} оплатами",
                ["Прошло ", 2, ", ", 2, " и ", 1, " оплатами"],
            ),
            ("{F1} рублей за {F2}", [1, " за ", 2]),
            ("Ушло 7 и {F1}", None),
            ("Ушло {F3}", None),
            ("Ушло {F0}", None),
            ("Ушло F1", None),
            ("", None),
            # Название в начале предложения бывает с заглавной буквы.
            ("кафе 12 подорожало", ["кафе 12 подорожало"]),
        ):
            self.assertEqual(insights.parts(text, fact), parts, text)
        # Месяц из фактов можно склонять, другой год или месяц — число от модели.
        fact.months = {"2026-12", "2027-01", "2027-05"}
        for text, accepted in (
            ("Траты выросли в декабре 2026 года", True),
            ("Декабрь 2026 оказался дорогим", True),
            ("С декабря 2026 по январь 2027", True),
            ("В мае 2027 спокойнее", True),
            ("Траты выросли в декабре 2025 года", False),
            ("Траты выросли в ноябре 2026 года", False),
            ("Траты за 2026 год", False),
            ("Декабрь 20261", False),
        ):
            self.assertEqual(insights.parts(text, fact) is not None, accepted, text)
        # Число словами проверить нельзя так же, как и цифрами.
        for text in (
            "Расходы выросли вдвое",
            "Кафе заняли треть расходов",
            "Ушло десять тысяч рублей",
            "Всего пять покупок",
            "Больше половины трат",
            "Прошло двенадцать дней",
            "Потрачено пятьсот рублей",
        ):
            self.assertIsNone(insights.parts(text, fact), text)
        for text in (
            "Одна крупная покупка изменила итог",
            "Семья стала чаще заказывать еду",
            "Третий месяц подряд растут кафе",
            "Сотрудник банка тут ни при чём",
            "В среднем за тридцать дней — {F1}",
            "Траты выросли в первой половине месяца",
        ):
            self.assertIsNotNone(insights.parts(text, fact), text)
        self.assertEqual(insights.rub(-123450), "−1 235 ₽")
        self.assertEqual(insights.rub(100000050), "1 000 001 ₽")
        self.assertEqual(
            [insights.days(n) for n in (1, 3, 11, 25)], ["1 день", "3 дня", "11 дней", "25 дней"]
        )
        self.assertEqual(insights.between("2026-09-30", "2026-10-02"), "30 сентября – 2 октября")

    def test_insights_failures(self):
        self.load([self.parse(A)])
        (self.root / "mode").write_text("fail")
        state = self.analyse()
        self.assertEqual((state["last"]["status"], state["ready"]), ("failed", None))
        self.assertIn("usage limit", state["last"]["error"])
        (self.root / "mode").write_text("")
        ready = self.analyse()["ready"]
        # Неудачная попытка не прячет прежние выводы.
        (self.root / "mode").write_text("fail")
        state = self.analyse()
        self.assertEqual((state["last"]["status"], state["ready"]["id"]), ("failed", ready["id"]))
        with self.assertRaisesRegex(ValueError, "изменились"):
            insights.start(insights.Start(filters=report.Filters(), model="codex", digest="старая"))
        # Второй разбор не начинается, пока идёт первый. Перезапуск его прерывает.
        with db.session(True) as c:
            c.execute("UPDATE insights SET status='running' WHERE id=?", (ready["id"],))
        body = insights.Start(filters=report.Filters(), model="codex", digest=state["digest"])
        self.assertEqual(insights.start(body), ready["id"])
        insights.interrupted()
        with db.session() as c:
            self.assertIsNone(insights.view(c, report.Filters())["ready"])

    def test_service(self):
        self.assertEqual(extract.connected(), {"codex": True, "deepseek": False})
        # Чужой запрос без заголовка, лишний путь и неполное тело до Codex не доходят.
        for path, headers, body in (
            ("/ask", {}, b'{"prompt":"x","schema":{},"model":"codex"}'),
            ("/other", {"X-Fin": "1"}, b'{"prompt":"x","schema":{},"model":"codex"}'),
            ("/ask", {"X-Fin": "1"}, b'{"prompt":"x","schema":{},"model":"gpt"}'),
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
            self.assertFalse(any(extract.connected().values()))
        self.assertEqual(self.parse(A)["status"], "ready")

    def wrong(self, change):
        """Разбор, в котором модель каждый раз ошибается одинаково."""
        real, prompts = extract.ask, []

        def ask(prompt, schema, **rest):
            answer = real(prompt, schema, **rest)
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
        self.assertEqual(len(prompts), extract.ATTEMPTS)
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

    def test_printed_date_and_sign_win(self):
        """Ошибки, которые DeepSeek сделал в двухстрочной выписке."""

        def formats(rows):
            rows[0]["date"] = "02.11.2026"
            rows[1]["date"] = ""
            for r in rows:
                r["direction"] = "in"

        result, prompts = self.wrong(formats)
        self.assertEqual((len(prompts), result["manifest"]["issues"]), (1, []))
        self.assertEqual([r["date"] for r in result["rows"][:2]], ["2026-11-02", "2026-11-03"])
        self.assertEqual([r["amount_minor"] > 0 for r in result["rows"]], [False] * 5 + [True])
        self.assertEqual(extract.verdict([result]), "")

        # Плюс стоит только у зачислений, списания напечатаны без знака.
        page = [
            (1, "01.11.2026 Кафе  120,00  -9 120,00"),
            (1, "02.11.2026 Возврат  +500,00  -80,00"),
        ]
        rows = [dict(date="2026-11-01", amount=a, direction="in") for a in ("120,00", "500,00")]
        for row, line in zip(rows, page, strict=True):
            extract.settle(row, [line], page)
        self.assertEqual([r["direction"] for r in rows], ["out", "in"])
        # Без знаков во всей выписке решает модель, две разные даты код не угадывает.
        row = dict(date="", amount="120,00", direction="in")
        line = (1, "01.11.2026 02.11.2026 Кафе  120,00")
        extract.settle(row, [line], [line])
        self.assertEqual((row["date"], row["direction"]), ("", "in"))
        # Вторая строка операции содержит дату и код, но не сумму.
        second = dict(date="2026-11-01", time="", amount="")
        fault = extract.check(second, [(1, "01.11.2026 100037  KOFE DOMA")], page)
        self.assertIn("продолжение", fault)

    def test_lines_between_accounts(self):
        """Операции между разделами счетов не пропадают молча."""
        real, blank = extract.ask, dict(credits="", debits="", opening="", closing="")

        def parse(*answers):
            queue, prompts = list(answers), []

            def ask(prompt, schema, **rest):
                answer = real(prompt, schema, **rest)
                if "sections" in answer:
                    prompts.append(prompt)
                    spans = queue.pop(0) if len(queue) > 1 else queue[0]
                    one = answer["sections"][0] | blank
                    answer["sections"] = [one | dict(first_line=a, last_line=b) for a, b in spans]
                return answer

            with patch.object(extract, "ask", ask):
                return extract.extract(A, aliases.Masker(), "", "x"), prompts

        def counts(result):
            return [len(s["rows"]) for s in result]

        whole, gap = [(1, 11), (12, 15)], [(1, 11), (14, 15)]
        result, prompts = parse(whole)
        self.assertEqual((counts(result), len(prompts)), ([2, 4], 1))
        # Модель исправляет границы после замечания. Личных данных в нём нет.
        result, prompts = parse(gap, whole)
        self.assertEqual((counts(result), len(prompts)), ([2, 4], 2))
        self.assertEqual([s["notes"] for s in result], [[], []])
        remark = prompts[1][len(prompts[0]) :]
        self.assertEqual(re.findall(r"^(\d+)\|", remark, re.M), ["12", "13"])
        self.assertIn("не вошли ни в один раздел", remark)
        self.assertNotIn("2222", remark)
        # Если строки так и остались вне счетов, об этом сказано у соседней выписки.
        result, prompts = parse(gap)
        self.assertEqual((counts(result), len(prompts)), ([2, 2], extract.ATTEMPTS))
        note = "Стр. {} — не вошли ни в один счёт строки, похожие на операции · {}"
        self.assertEqual([s["notes"] for s in result], [[note.format(1, 2)], []])
        # Лучший из ответов сохраняется, даже если следующий хуже или непригоден.
        for worse in ([(1, 10), (15, 15)], [(5, 3), (1, 2)]):
            result, _ = parse(gap, worse)
            self.assertEqual(counts(result), [2, 2])
        # Потери до первого раздела и после последнего тоже видны.
        result, _ = parse([(11, 12), (13, 13)])
        self.assertEqual([s["notes"] for s in result], [[note.format(1, 1)], [note.format(2, 2)]])

    def scripted(self, text, rows, **meta):
        """Разбор своего текста с готовыми ответами. rows — список или функция от запроса."""
        lines = [(1, line) for line in textwrap.dedent(text).strip().splitlines()]
        prompts = []
        section = dict(
            dict.fromkeys(("owner", "currency", "period_start", "period_end", "printed_count"), ""),
            **dict.fromkeys(("credits", "debits", "opening", "closing"), ""),
            **dict(first_line=1, last_line=len(lines), bank="Демо", account_type="debit"),
            **dict(own_numbers=[], balance_basis="ledger"),
        )

        def ask(prompt, schema, **rest):
            if "sections" in schema["properties"]:
                return {"sections": [section | meta]}
            prompts.append(prompt)
            found = rows(prompt) if callable(rows) else rows
            return json.loads(json.dumps({"rows": found}))

        with (
            patch.object(extract, "ask", ask),
            patch.object(pdftext, "read", lambda data: (1, lines)),
        ):
            return extract.extract(b"", aliases.Masker(), "", "x")[0], prompts

    def line(self, number, day, amount, **fields):
        empty = ("time", "posted_date", "balance", "bank_tx_id", "raw_type", "merchant")
        return dict(
            dict.fromkeys((*empty, "category", "city"), ""),
            line=number,
            date=day,
            date_basis="operation",
            direction="out",
            amount=amount,
            description="Кафе",
            hint="expense",
        ) | dict(fields)

    def test_negative_balance(self):
        """Минус у остатка берётся из текста, даже если модель его не написала."""
        text = """
            Демо Банк   Выписка по счёту
            Остаток на начало   -500,00
            Остаток на конец   500,00
            02.11.2026   Кафе   -1 000,00   -1 500,00
            03.11.2026   Зарплата   +2 000,00   500,00
        """
        for minus in ("", "-"):
            rows = [
                self.line(4, "2026-11-02", "1 000,00", balance=minus + "1 500,00"),
                self.line(5, "2026-11-03", "2 000,00", balance="500,00", hint="income"),
            ]
            result, _ = self.scripted(text, rows, opening=minus + "500,00", closing="500,00")
            m = result["manifest"]
            # Сумма 500,00 напечатана и с минусом, и без него, поэтому остаток решает ответ модели.
            self.assertEqual(m["opening_minor"], -50000 if minus else 50000)
            self.assertEqual(m["closing_minor"], 50000)
            self.assertEqual(
                [r["balance_after_minor"] for r in result["rows"]], [-150000, 50000], minus
            )
        self.assertIn("у отрицательного остатка сохраняй минус", extract.COMMON.replace("\n", " "))
        for line, value, expected in (
            ("Остаток   -500,00", "500,00", -50000),
            ("Остаток   500,00", "-500,00", 50000),
            # Сумма операции совпала с остатком, а тире может быть знаком препинания.
            ("Кафе   -500,00   500,00", "500,00", 50000),
            ("Кафе   -500,00   -500,00", "500,00", -50000),
            ("Остаток – 500,00", "500,00", 50000),
            ("Остаток – 500,00", "-500,00", -50000),
            ("Остаток   0,00", "0,00", 0),
            ("Остаток   700,00", "500,00", None),
        ):
            self.assertEqual(extract.balance(value, [(1, line)]), expected, (line, value))

    def test_whole_rubles(self):
        """Операция без копеек — отдельная операция, а её потеря не остаётся незамеченной."""
        text = """
            Демо Банк   Выписка по счёту
            02.11.2026   Кафе   -99,90 ₽
            03.11.2026   Книги   -1 480 ₽
            04.11.2026   Еда   -250,50 ₽
        """
        rows = [
            self.line(2, "2026-11-02", "99,90"),
            self.line(3, "2026-11-03", "1 480"),
            self.line(4, "2026-11-04", "250,50"),
        ]
        result, prompts = self.scripted(text, rows)
        self.assertEqual((len(prompts), result["manifest"]["issues"]), (1, []))
        self.assertEqual([r["amount_minor"] for r in result["rows"]], [-9990, -148000, -25050])
        result, prompts = self.scripted(text, [rows[0], rows[2]])
        self.assertIn("Строка 3 похожа на пропущенную", prompts[1])
        self.assertEqual(len(result["notes"]), 1)
        for line, expected in (
            ("03.11.2026   Книги   -1 480 ₽", True),
            ("03.11.2026   Книги   -480", True),
            ("03.11.2026   Книги   480 руб.", True),
            ("03.11.2026 10:00   480,00", True),
            ("01.11.2026 100037  KOFE DOMA", False),
            ("03.11.2026   Перевод   +7 912 000-11-22", False),
            ("03.11.2026   Перевод   +79120001122", False),
            ("Период 01.11.2026 - 30.11.2026", False),
        ):
            self.assertEqual(pdftext.has_money(line), expected, line)

    def test_year_from_period(self):
        """Модель знает, какой год выбрать, если он не напечатан."""
        text = """
            Демо Банк   Выписка по счёту
            Период 15.12.2025 — 14.01.2026
            30.12   Кафе   -120,00
        """
        period = dict(period_start="2025-12-15", period_end="2026-01-14")

        def rows(prompt):
            year = re.search(r"Период выписки — с (\d{4})", prompt)[1]
            return [self.line(3, year + "-12-30", "120,00")]

        result, prompts = self.scripted(text, rows, **period)
        self.assertEqual((len(prompts), result["manifest"]["issues"]), (1, []))
        self.assertIn("Если год не напечатан", prompts[0])
        # Период, которого нет в выписке, в запрос не попадает.
        wrong = dict(period_start="2024-12-15", period_end="2025-01-14")
        _, prompts = self.scripted(text, [self.line(3, "2025-12-30", "120,00")], **wrong)
        self.assertNotIn("Период выписки — с", prompts[0])

    def test_prompt_order(self):
        """Правила и справочник одинаковы для всех фрагментов и стоят до их отличий."""
        text = "Демо Банк   Выписка по счёту дебетовой карты\n" + "Строка без операций\n" * 150
        period = "\n01.11.2026   Кафе   -120,00"
        rows = [self.line(152, "2026-11-01", "120,00")]
        _, prompts = self.scripted(text + period, rows)
        self.assertEqual(len(prompts), 3)
        shared = os.path.commonprefix(prompts)
        self.assertIn("Справочник продавцов", shared)
        self.assertNotIn("НАЧАЛО\n", shared)

    def test_wrong_year(self):
        def year(rows):
            rows[0]["date"] = "2025-11-02"

        result, prompts = self.wrong(year)
        self.assertEqual(len(prompts), extract.ATTEMPTS)
        self.assertIn("Даты нет", result["manifest"]["issues"][0]["message"])
        self.assertIn("ошиблась", extract.verdict([result]))

        # Год у операций не напечатан, поэтому его проверяет период, а при наличии — дата проводки.
        def fault(day, period, text="30.12  Кафе  120,00", posted=""):
            row = dict(date=day, posted_date=posted, time="", amount="120,00")
            return extract.check(row, [(1, text)], [(1, text)], period)

        winter, whole = ("2025-12-15", "2026-01-14"), ("2026-01-01", "2026-12-31")
        both = "30.12  02.01  Кафе  120,00"
        for day, period, rest, ok in (
            ("2025-12-30", winter, {}, True),
            ("2026-12-30", winter, {}, False),
            ("2024-12-30", winter, {}, False),
            ("2026-12-30", whole, {}, True),
            ("2025-12-30", whole, {}, False),
            ("2025-12-30", whole, dict(text=both, posted="2026-01-02"), True),
            ("2024-12-30", whole, dict(text=both, posted="2025-01-02"), False),
            # Операция чуть раньше периода и выписка без периода — не ошибка года.
            ("2025-12-30", ("2026-01-01", "2026-01-31"), {}, True),
            ("2024-12-30", (), {}, True),
        ):
            found = fault(day, period, **rest)
            self.assertEqual(found, "" if ok else "год операции не подходит к периоду выписки", day)
        self.assertEqual(pdftext.nearest("2025-02-29", "2024-02-01", "2024-02-29"), "2024-02-29")

    def test_printed_dates(self):
        for line, day, expected, full in (
            ("02.11.2026 10:00", "2026-11-02", True, True),
            ("02.11.2026 10:00", "2025-11-02", False, False),
            ("02.11.2026", "2020-11-02", False, False),
            ("02/11/26 10:00", "2026-11-02", True, True),
            ("02.11.2610:00", "2026-11-02", True, True),
            ("02.11.26 10:00", "2025-11-02", False, False),
            ("02.11 10:00", "2025-11-02", True, False),
            ("02.11-05.11", "2026-11-02", True, False),
            ("01.11.2026-30.11.2026", "2026-11-30", True, True),
            ("2026-05-01", "2026-05-01", True, True),
            ("2026-05-01", "2026-01-05", False, False),
            ("2 ноября 2026 г.", "2026-11-02", True, True),
            ("2 ноября 2026 г.", "2025-11-02", False, False),
            ("2 нояб. 10:00", "2025-11-02", True, False),
            ("2 ноября 2000,00", "2026-11-02", True, False),
            ("12.11.2026", "2026-11-02", False, False),
        ):
            self.assertEqual(pdftext.has_date(line, day), expected, (line, day))
            self.assertEqual(pdftext.has_date(line, day, True), full, (line, day))

    def test_bad_answer_can_be_repeated(self):
        real = extract.ask

        def ask(prompt, schema, **rest):
            answer = real(prompt, schema, **rest)
            if "rows" in answer:
                change(answer["rows"])
            return answer

        def date(rows):
            rows[0]["date"] = "2026-12-25"

        def lost(rows):
            del rows[4:]

        for change, text in ((date, "ошиблась в операциях · 1, страницы 1"), (lost, "Приход")):
            with patch.object(extract, "ask", ask):
                job = self.parse(A)
            self.assertEqual(job["status"], "failed")
            self.assertIn(text, job["error"])
        # Неудачный разбор не запоминается, следующий выбор файла запускает его заново.
        self.assertEqual(self.parse(A)["status"], "ready")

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

    def test_wrapped_names_and_phones(self):
        """Описание переносится в узкой колонке между датой и суммой при любой ширине."""
        people = (
            ("КРЫЛОВА", "МАРИЯ", "СЕРГЕЕВНА"),
            ("Петрович", "Иван", "Ильич"),
            ("Ким", "Анна", "Юрьевна"),
            ("Юсупов", "Тимур", "Маратович"),
            ("Белозерская", "Александра", "Константиновна"),
        )
        texts = (
            "Переводы через СБП. {f} {i} {o}",
            "Прочие переводы. Для перечисления в банк Демо для зачисления {f} {i} {o} по номеру "
            "телефона 79120001122. Без НДС",
            "Перевод A123 через СБП. Отправитель: {i} {o} {k}. Без НДС.",
            "Входящий перевод СБП, {i} {o} {k}., +7 912 000-11-22, Демобанк",
            "Перевод для {k}. {i} {o}. Операция по карте",
        )
        for family, first, middle in people:
            for text in texts:
                full = text.format(f=family, i=first, o=middle, k=family[0])
                for width in range(max(12, len(middle)), 90):
                    rows = textwrap.wrap(full, width)
                    # Дата, время и сумма стоят на разных строках ячейки, иногда вплотную.
                    left = ["03.11.2026", "14:30"] + [""] * len(rows)
                    lines = [
                        f"{a:<11}{t:<{width}} {'-5 000,00 ₽' if n == 0 else ''}".rstrip()
                        for n, (a, t) in enumerate(zip(left, rows, strict=False))
                    ]
                    m = aliases.Masker()
                    done = "\n".join(m.hide_lines([*lines, "04.11.2026 Оплата в ЛЕНТА  -120,00 ₽"]))
                    note = f"{width}\n" + "\n".join(lines) + "\n\n" + done
                    for part in (family, first, middle, "912", "11-22"):
                        self.assertNotIn(part.casefold(), done.casefold(), note)
                    self.assertIn("-5 000,00 ₽", done, note)
                    self.assertIn("ЛЕНТА", done, note)
                    # Разорванное имя получает ту же метку, что и целое.
                    # «Петрович» похоже на отчество, такая фамилия может получить свою метку.
                    if family != "Петрович":
                        whole = m.hide(f"{family} {first} {middle}").strip()
                        self.assertIn(whole, done, note)
                        self.assertEqual(done.count("[ЛИЦО"), 1, note)

        # Колонка уже самого слова, поэтому отчество разорвано посередине.
        lines = ["для зачисления", "Белозерская", "Александра", "Константинов", "на. Без НДС"]
        done = aliases.Masker().hide_lines(lines)
        self.assertEqual([x.strip() for x in done], [lines[0], "[ЛИЦО1]", "", "", ". Без НДС"])

    def test_masking_keeps_ordinary_text(self):
        lines = [
            "Дата        Описание операции               Сумма",
            "03.11.2026  Оплата в Красное и Белое        -540,00 ₽",
            "03:39       Уфа Россия",
            "04.11.2026  Кафе Восточка                   8 912,00 ₽",
            "05.11.2026  Пополнение. Система быстрых     +4 504.01 ₽",
            "11:04       платежей",
            "06.11.2026  Перевод Сбербанк Онлайн         -10,00",
            "07.11.2026  Яндекс Такси                    -20,00",
        ]
        self.assertEqual(aliases.Masker().hide_lines(lines), lines)
        m = aliases.Masker()
        done = m.hide_lines(
            [
                "Владелец: КРЫЛОВА МАРИЯ СЕРГЕЕВНА",
                "01.11.2026  Перевод Мария Крылова       -1,00",
                "02.11.2026  КРЫЛОВА МАРИЯ СЕРГЕЕВНА     -2,00",
                "03.11.2026  ПЕТРОВ ИВАН ИЛЬИЧ           -3,00",
            ]
        )
        self.assertEqual([re.findall(r"ЛИЦО\d+", x) for x in done], [["ЛИЦО1"]] * 3 + [["ЛИЦО2"]])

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
