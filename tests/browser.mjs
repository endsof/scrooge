// Проверка только на новой временной базе. Сервер наследует привязанный сокет.
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { chmod, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'

const folder = await mkdtemp(path.join(os.tmpdir(), 'fin-smoke-'))
// Настоящий DeepSeek в тесте не нужен. Подмена отвечает по вымышленным выпискам.
const python = process.env.PYTHON || 'python'
const executable = path.isAbsolute(python) ? python : '/usr/bin/env ' + python
const tool = path.join(folder, 'pdftotext')
await writeFile(tool, '#!' + executable + '\n' + (await readFile('tests/fake_deepseek.py', 'utf8')))
await chmod(tool, 0o755)
const keyFile = path.join(folder, 'deepseek.key')
const deepseek = spawn(
  python,
  [
    '-u',
    '-c',
    'import time; from tests.fake_deepseek import server; print(server().server_port); time.sleep(3600)',
  ],
  { stdio: ['ignore', 'pipe', 'inherit'] },
)
const [deepseekPort] = await once(createInterface({ input: deepseek.stdout }), 'line', {
  signal: AbortSignal.timeout(10000),
})
const server = spawn(
  python,
  [
    '-u',
    '-c',
    `
import socket,uvicorn
with socket.socket() as sock:
    sock.bind(('127.0.0.1',0))
    print(sock.getsockname()[1])
    uvicorn.Server(uvicorn.Config('app.main:app',access_log=False)).run(sockets=[sock])
`,
  ],
  {
    env: {
      ...process.env,
      FIN_DB: path.join(folder, 'test.db'),
      DEEPSEEK_URL: 'http://127.0.0.1:' + deepseekPort + '/responses',
      DEEPSEEK_KEY_FILE: keyFile,
      PATH: folder + ':' + process.env.PATH,
    },
    stdio: ['ignore', 'pipe', 'inherit'],
  },
)
let browser
try {
  const [port] = await once(createInterface({ input: server.stdout }), 'line', {
    signal: AbortSignal.timeout(10000),
  })
  assert.match(port, /^\d+$/)
  const base = 'http://127.0.0.1:' + port
  browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, locale: 'ru-RU' })
  page.setDefaultTimeout(10000)
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  for (let i = 0; i < 60; i++) {
    if (
      await fetch(base)
        .then((r) => r.ok)
        .catch(() => false)
    )
      break
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  await page.goto(base)
  const click = (name) => page.getByRole('button', { name, exact: true }).click()
  const nav = (name) => page.locator('nav button').filter({ hasText: name }).click()
  async function width() {
    assert(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <= innerWidth &&
          [...document.querySelectorAll('dialog[open]')].every((x) => x.scrollWidth <= x.clientWidth + 1),
      ),
    )
  }
  // На экране выбирают только PDF. Вымышленные выписки из examples подставляем как готовый разбор.
  let sample
  await page.route('**/api/extract/*', async (route) => {
    const answers = sample
    if (!answers) return route.continue()
    await route.fulfill({ json: answers[route.request().url().split('/').pop()] })
  })
  await page.route('**/api/confirm', async (route) => {
    if (!sample) return route.continue()
    // Такой выписки в очереди сервера нет. После импорта дальше отвечает он сам.
    sample = undefined
    const { source, ...body } = route.request().postDataJSON()
    assert.deepEqual(source.jobs, [1])
    await route.continue({ postData: body })
  })
  async function preview(name) {
    const read = (file) => readFile('examples/' + name + '/' + file, 'utf8')
    const job = { id: 1, label: name, status: 'ready', model: 'Пример', usage: {}, parts: [] }
    sample = {
      state: { jobs: [job], accounts: [], connected: true },
      build: { transactions: await read('transactions.csv'), statements: await read('statements.json') },
    }
    await page.reload()
    await nav('Импорт')
    await click('Сверить выписки · 1')
    await page.getByText('Сверено', { exact: true }).first().waitFor({ state: 'visible' })
    await width()
  }
  async function total(rubles) {
    const card = page.locator('.cards strong').first()
    // Отчёт приходит с сервера, поэтому сумма меняется не сразу.
    await card.filter({ hasText: new RegExp('^' + [...(rubles + '₽')].join('\\s*') + '$') }).waitFor()
    await width()
  }
  await preview('month')
  await click('Отменить')
  await page.getByText('Сверка перед импортом').waitFor({ state: 'detached' })
  await preview('month')
  await click('Подтвердить импорт')
  await total(6100)
  await page.locator('.cards button').first().click()
  await page.locator('.row').first().waitFor()
  assert.equal(await page.locator('.row').filter({ hasText: 'Кафе, зал 1' }).count(), 2)
  await width()
  await nav('На разбор')
  // Свои переводы сведены без владельца. Пару можно разъединить и вернуть.
  assert.equal(await page.locator('.row').count(), 2)
  await page.getByText(/пар · 2/).waitFor()
  await click('Показать')
  assert.equal(await page.locator('.row').count(), 4)
  await page.locator('.row').filter({ hasText: 'Свой кошелёк' }).click()
  await page.getByText(/^Приложение свело эти операции само/).waitFor()
  await width()
  await click('Разъединить')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await nav('На разбор')
  assert.equal(await page.locator('.row').count(), 4)
  await page.locator('.row').filter({ hasText: 'Свой кошелёк' }).click()
  await click('Подтвердить пару')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await page.getByText(/пар · 1/).waitFor()
  assert.equal(await page.locator('.row').count(), 2)
  await page.locator('.row').filter({ hasText: 'Частный перевод' }).click()
  await page.getByLabel('Назначение').selectOption('expense')
  await page.getByLabel('Категория', { exact: true }).fill('Проживание')
  await click('Сохранить')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await page.reload()
  await total(7100)
  // Экспорт сразу после открытия содержит всю выборку, а не только неразобранное.
  const [file] = await Promise.all([page.waitForEvent('download'), click('Экспорт')])
  assert.equal((await readFile(await file.path(), 'utf8')).trim().split('\r\n').length, 1 + 16)
  await nav('Импорт')
  await preview('month')
  await page.getByText('Все документы уже загружены.').waitFor()
  await preview('overlap')
  await click('Подтвердить импорт')
  await total(7700)
  await page.getByText(/Неполное покрытие/).waitFor()
  await nav('Импорт')
  page.once('dialog', (dialog) => dialog.accept())
  await click('Откатить партию')
  await page.getByText(/отменена/).waitFor()
  await nav('Обзор')
  await total(7100)
  // Формат 1.1 · подсказки, общее подтверждение пар, правила.
  await nav('Импорт')
  await preview('suggestions')
  await page.getByText('Новые категории — Поездки по городу').waitFor()
  await click('Подтвердить импорт')
  await total(10431)
  await nav('На разбор')
  await width()
  await page.getByText(/пар · 4/).waitFor()
  assert.equal(await page.getByText(/Вероятные пары/).count(), 0)
  await page.locator('.row').filter({ hasText: 'Капремонт' }).first().click()
  await page.getByLabel('Назначение для всех операций').selectOption('expense')
  await click('Показать изменения')
  await page.getByText(/Изменится операций · 2/).waitFor()
  await width()
  await click('Сохранить правило')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await nav('Обзор')
  await total(15431)
  // Обзор · месяц, шаг графика, путь от суммы до строк и обратно.
  await click('Мар')
  await total(8331)
  const chart = page.locator('.columns button')
  await click('Дни')
  assert.equal(await chart.count(), 31)
  await click('Недели')
  assert.equal(await chart.count(), 5)
  await width()
  await chart.first().hover()
  await page.locator('.tip').first().waitFor({ state: 'visible' })
  await chart.first().click()
  await page.getByRole('heading', { name: 'Расходы · 1–7 мар' }).waitFor()
  assert.equal(await page.locator('.row').count(), 3)
  await click('← К обзору')
  await total(8331)
  // Таблица месяцев открывает февраль, хотя в фильтре выбран март.
  const table = page.locator('section').filter({ has: page.getByRole('heading', { name: 'По месяцам' }) })
  await table.getByRole('button').first().click()
  await page.getByText(/1–28 фев 2026/).waitFor()
  await page.getByText(/Вклад в расходы 7\s100,00/).waitFor()
  await width()
  await click('← К обзору')
  await total(8331)
  await page.getByText(/Расходы выросли на/).waitFor()
  await page.getByRole('heading', { name: 'Март и предыдущий месяц' }).waitFor()
  // Неполный месяц сравнивается по тем же числам, поэтому дни между отрезками не открываются.
  let report
  await page.route('**/api/report', async (route) => {
    const response = await route.fetch()
    report = await response.json()
    report.comparison.before.end = '2026-02-07'
    report.comparison.after.end = '2026-03-07'
    await route.fulfill({ response, json: report })
  })
  await click('Весь период')
  await total(15431)
  const { before, after, up, down } = report.comparison
  const spent = (name, spans) =>
    report.rows.filter(
      (t) =>
        t.net !== '0' &&
        (t.category || 'Без категории') === name &&
        spans.some((s) => t.date >= s.start && t.date <= s.end),
    ).length
  const whole = [{ start: before.start, end: after.end }]
  const move = [...up, ...down].find((m) => spent(m.name, [before, after]) < spent(m.name, whole))
  await page.locator('.columns3 .item').filter({ hasText: move.name }).click()
  await page.getByRole('heading', { name: move.name, exact: true }).waitFor()
  assert.equal(await page.locator('.row').count(), spent(move.name, [before, after]))
  await click('← К обзору')
  await page.unroute('**/api/report')
  await click('Мар')
  await total(8331)
  await page.locator('.marked .row').first().click()
  await page.getByRole('dialog').waitFor()
  await click('Закрыть ×')
  // Покупку можно исключить из расчёта и вернуть, записи в базе при этом не меняются.
  await click('Весь период')
  await total(15431)
  assert.equal(await page.getByText('Без поездки').count(), 0)
  await page
    .getByRole('button', { name: /^Исключить/ })
    .first()
    .click()
  await total(12931)
  await click('Мар')
  await total(5831)
  await width()
  await page.locator('.switches input:checked').click()
  await total(8331)
  // Своё название и категория одного платежа, затем отмена.
  await page.locator('.marked .row').first().click()
  await page.getByLabel('Название платежа').fill('Новый телефон')
  await page.getByLabel('Категория', { exact: true }).fill('Маркетплейсы и техника')
  await width()
  await click('Сохранить')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await page.locator('.marked .row').filter({ hasText: 'Новый телефон' }).click()
  await page.getByRole('heading', { name: 'Новый телефон' }).waitFor()
  await page.getByText('Капремонт дома', { exact: true }).waitFor()
  await click('Отменить решение')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await page.locator('.marked .row').filter({ hasText: 'Новый телефон' }).waitFor({ state: 'detached' })
  // Отменять больше нечего, хотя история решений осталась.
  await page.locator('.marked .row').first().click()
  await page.getByText('История решений').waitFor()
  assert.equal(await page.getByText('Отменить решение').count(), 0)
  await click('Закрыть ×')
  // Карточка узнанной рассрочки ведёт к платежу, по которому она узнана.
  let known
  await page.route('**/api/report', async (route) => {
    const response = await route.fetch()
    const json = await response.json()
    known = json.rows.at(-1).id
    for (const row of json.rows) if (row.id !== known) row.like = known
    await route.fulfill({ response, json })
  })
  await click('Весь период')
  await total(15431)
  await page.locator('.marked .row').first().click()
  await page.getByText('Похоже на рассрочку', { exact: true }).waitFor()
  await page.locator('dialog select').first().selectOption('loan_payment')
  await page.getByText(/^Такие же переводы с этого счёта/).waitFor()
  await width()
  await page.getByRole('button', { name: new RegExp('^№ ' + known + ' ·') }).click()
  await page.getByText('Операция № ' + known, { exact: true }).waitFor()
  assert.equal(await page.getByText('Похоже на рассрочку').count(), 0)
  await click('Закрыть ×')
  await page.unroute('**/api/report')
  await click('Мар')
  await total(8331)
  // Свой календарь · два клика в любом порядке, стрелки, Escape, быстрый период.
  const calendar = page.getByRole('group', { name: 'Календарь' })
  const pick = (name) => calendar.getByRole('button', { name, exact: true }).click()
  await click('Даты')
  assert.equal(await page.locator('input[type=date]').count(), 0)
  await calendar.getByText('Март 2026').waitFor()
  await width()
  assert(await page.locator('.period > button').evaluate((x) => x.scrollWidth <= x.clientWidth))
  if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, 'Календарь-390.png') })
  await pick('7 мар 2026')
  await pick('1 мар 2026')
  await calendar.waitFor({ state: 'detached' })
  await page.getByRole('button', { name: 'Период · 1–7 мар 2026' }).waitFor()
  await total(4231)
  await click('Период · 1–7 мар 2026')
  await page.keyboard.press('Escape')
  await calendar.waitFor({ state: 'detached' })
  await click('Период · 1–7 мар 2026')
  await page.keyboard.press('Enter')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: 'Период · 7–14 мар 2026' }).waitFor()
  await click('Период · 7–14 мар 2026')
  await pick('7 дней')
  await page.getByRole('button', { name: 'Период · 25–31 мар 2026' }).waitFor()
  await click('Период · 25–31 мар 2026')
  await page.locator('h1').click()
  await calendar.waitFor({ state: 'detached' })
  await click('Весь период')
  await total(15431)
  // Поездка · состав по датам, лишнее, билет вне дат, обзор без поездки.
  await nav('Поездки')
  await page.getByText('Поездок пока нет').waitFor()
  await click('Создать поездку')
  const form = page.locator('dialog')
  await form.getByLabel('Название').fill('Горы')
  await form.getByRole('button', { name: 'Создать поездку' }).click()
  await page.getByText('Выберите даты поездки').waitFor()
  await form.getByRole('button', { name: 'Даты поездки · Выбрать даты' }).click()
  // Пустой календарь открывается на текущем месяце, до февраля 2026 года листаем.
  await width()
  for (let i = 0; !(await calendar.getByText('Февраль 2026').isVisible()); i++) {
    assert(i < 240)
    await pick('Предыдущий месяц')
  }
  if (process.env.SHOTS)
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Календарь-поездка-390.png') })
  // Escape закрывает календарь, а не всю форму.
  await page.keyboard.press('Escape')
  await calendar.waitFor({ state: 'detached' })
  await form.getByRole('button', { name: 'Даты поездки · Выбрать даты' }).click()
  while (!(await calendar.getByText('Февраль 2026').isVisible())) await pick('Предыдущий месяц')
  await pick('9 фев 2026')
  await pick('9 фев 2026')
  await form.getByLabel('Время начала').fill('08:00')
  await form.getByLabel('Время конца').fill('07:00')
  await form.getByRole('button', { name: 'Создать поездку' }).click()
  await page.getByText('Конец поездки раньше начала').waitFor()
  await form.getByLabel('Время конца').fill('23:59')
  await form.getByRole('button', { name: /^Даты поездки/ }).click()
  await pick('9 фев 2026')
  await pick('15 фев 2026')
  // Клик по кнопке формы при открытом календаре не теряется.
  await form.getByRole('button', { name: /^Даты поездки/ }).click()
  await form.getByRole('button', { name: 'Создать поездку' }).click()
  await page.getByRole('heading', { name: 'Горы', exact: true }).waitFor()
  const cost = async (rubles) => {
    const text = new RegExp('^' + [...(rubles + ',00₽')].join('\\s*') + '$')
    await page.locator('.dark strong').filter({ hasText: text }).waitFor()
    await width()
  }
  await cost(2200)
  await page.getByText(/с 08:00 до 23:59/).waitFor()
  await page.getByRole('button', { name: /^Убрать · Ранее купленный товар/ }).click()
  await cost(2500)
  await page.getByRole('heading', { name: 'Убрано из поездки' }).waitFor()
  await page.getByLabel('Найти платёж').fill('техник')
  await page.getByRole('button', { name: /^Добавить · Магазин техники/ }).click()
  await cost(4700)
  await page.locator('.parts button').first().click()
  await page.getByRole('heading', { name: 'До начала' }).waitFor()
  await click('Показать все')
  if (process.env.SHOTS)
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Поездка-390.png'), fullPage: true })
  await nav('Обзор')
  await total(15431)
  await page.getByLabel(/Без поездки «Горы»/).click()
  await total(10731)
  await page.getByLabel(/Без поездки «Горы»/).click()
  await total(15431)
  await click('Мар')
  await total(8331)
  assert.equal(await page.locator('.banner').count(), 0)
  await click('Весь период')
  await total(15431)
  await click('Разбор поездки')
  await click('Изменить')
  await form.getByLabel('Название').fill('Горы зимой')
  await form.getByRole('button', { name: 'Сохранить' }).click()
  await page.getByRole('heading', { name: 'Горы зимой', exact: true }).waitFor()
  await cost(4700)
  await nav('Продавцы')
  await width()
  await page.locator('.row').filter({ hasText: 'OZON.RU' }).click()
  await page.getByLabel('Название продавца').fill('Ozon')
  await click('Показать изменения')
  await page.getByText(/Изменится операций · 1/).waitFor()
  await click('Сохранить правило')
  await page.locator('dialog').waitFor({ state: 'detached' })
  await page.reload()
  await total(15431)
  await nav('Продавцы')
  assert.match(
    await page.locator('.row').filter({ hasText: 'Ozon' }).first().innerText(),
    /Операций · 2[\s\S]*Есть правило/,
  )
  await nav('Импорт')
  await width()
  // Две выписки PDF · разбор, счета, сверка, пары по меткам.
  const pdf = (name) => ({
    name: name + '.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.from('%PDF-1.7 ' + name),
  })
  // Пока ключа нет, файл выбрать нельзя.
  await page.getByText('docker compose exec dashboard python -m app.deepseek key').waitFor()
  assert(await page.getByLabel('Файлы PDF').isDisabled())
  await width()
  if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, 'Модель-390.png') })
  await writeFile(keyFile, 'sk-test')
  await page.reload()
  await nav('Импорт')
  assert(await page.getByLabel('DeepSeek Flash').isChecked())
  await page.getByLabel('Файлы PDF').setInputFiles([pdf('alpha'), pdf('beta')])
  await page.getByText(/Демо Альфа · 01.11.2026 — 30.11.2026 · операций 6/).waitFor()
  await page.getByText(/Демо Бета · 01.11.2026 — 30.11.2026 · операций 3/).waitFor()
  await page
    .getByText(/DeepSeek Flash · \d+ с · токенов 2\s000 на входе, 100 на выходе/)
    .first()
    .waitFor()
  await width()
  await click('Сверить выписки · 2')
  await page.getByText(/Новых операций 9/).waitFor()
  await width()
  await click('Подтвердить импорт')
  await total(19911)
  await nav('Импорт')
  await page.getByText(/Таблица подмен/).waitFor()
  await page.getByText('Показать', { exact: true }).click()
  await page.getByText('+7 912 000-11-22').waitFor()
  await width()
  if (process.env.SHOTS)
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Импорт-390.png'), fullPage: true })
  // Другая модель разбирает тот же файл заново. Счёт уже известен, поэтому сверка открывается сама.
  await page.getByLabel('DeepSeek Pro').check()
  await page.getByLabel('Файлы PDF').setInputFiles([pdf('alpha')])
  await page.getByText(/DeepSeek Pro · \d+ с/).waitFor()
  await page.getByText('Все документы уже загружены.').waitFor()
  await click('Убрать')
  await nav('На разбор')
  // Пара с номером счёта сведена сама, о незнакомом телефоне приложение спрашивает.
  await page.getByText(/пар · 5/).waitFor()
  await page.getByText(/получатель или отправитель — вы/).waitFor()
  if (process.env.SHOTS)
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Пары-390.png'), fullPage: true })
  await width()
  await click('Подтвердить выбранные · 1')
  await page.getByText(/Вероятные пары/).waitFor({ state: 'detached' })
  // Инсайты · сводка до отправки, ответ модели, переход от числа к операциям, другой период.
  await nav('Инсайты')
  await page.getByText('Что уйдёт в модель').click()
  assert.match(await page.locator('.sent').innerText(), /Расходы: после возвратов \{F\d+\} = 19 911 ₽/)
  assert.doesNotMatch(await page.locator('.sent').innerText(), /Горы зимой|Мария/)
  await width()
  await click('Составить выводы')
  await page.getByRole('heading', { name: 'Продукты 24 — главный магазин' }).waitFor()
  assert.equal(await page.getByText(/100.?500/).count(), 0)
  await page.getByText(/3 вывода отброшено/).waitFor()
  await width()
  if (process.env.SHOTS)
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Инсайты-390.png'), fullPage: true })
  await page.locator('.insights .facts button').first().click()
  await page.getByRole('heading', { name: 'Продукты 24', exact: true }).waitFor()
  await page.getByText(/Операций · 2 · Вклад в расходы/).waitFor()
  await click('← К инсайтам')
  await page.getByRole('heading', { name: 'Главное' }).waitFor()
  await click('Ноя')
  await page.getByText(/составлены для другого набора данных/).waitFor()
  await click('Весь период')
  await page.getByText(/составлены для другого набора данных/).waitFor({ state: 'detached' })
  await nav('Обзор')
  await total(19911)
  for (const size of [700, 820, 1040, 1280]) {
    await page.setViewportSize({ width: size, height: 850 })
    await width()
  }
  if (process.env.SHOTS) {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Обзор-390.png'), fullPage: true })
    await page.setViewportSize({ width: 1280, height: 850 })
    await click('Разбор поездки')
    await page.screenshot({ path: path.join(process.env.SHOTS, 'Поездка.png'), fullPage: true })
    for (const name of ['Обзор', 'Инсайты', 'Продавцы', 'На разбор']) {
      await nav(name)
      await page.screenshot({ path: path.join(process.env.SHOTS, name + '.png'), fullPage: true })
    }
  }
  assert.deepEqual(errors, [])
  console.log(
    'Пройдено · импорт, 390 px, пары, правка, пересечение, откат, подсказки, правила, обзор, поездка, PDF, инсайты, 1280 px',
  )
} finally {
  await browser?.close()
  for (const child of [server, deepseek]) {
    if (child.exitCode !== null) continue
    const ended = once(child, 'exit')
    child.kill()
    await ended
  }
  await rm(folder, { recursive: true, force: true })
}
