export const kinds: Record<string, string> = {
  unknown: 'Уточнить',
  expense: 'Покупка',
  refund: 'Возврат',
  transfer: 'Перевод',
  card_payment: 'Погашение кредитки',
  cash: 'Наличные',
  income: 'Доход',
  fee: 'Комиссия',
  interest: 'Проценты',
  savings: 'Сбережения',
  investment: 'Инвестиции',
  cashback: 'Кешбэк',
  loan_payment: 'Платёж по займу',
  loan_received: 'Получение займа',
}
export const statuses: Record<string, string> = {
  verified: 'Сверено',
  blocked: 'Ошибка',
  unverified: 'Не проверено',
  unresolved: 'Уточнить',
  confirmed: 'Подтверждено',
  proposed: 'Автоматически',
}
export type Raw = {
  statement_id: string
  description: string
  date: string
  time: string
  posted_date: string
  raw_type: string
  row_no: number
  page: number
  bank_tx_id: string
  hint: string
  amount_minor: string
  balance_after_minor: string | null
  date_basis: string
  merchant?: string
  category?: string
  city?: string
}
export type Rule = {
  id: number
  merchant_key: string
  merchant: string
  category: string
  kind: string
  created: string
  title: string
}
export type Alias = { name: string; kind: string; shown: string; own: boolean; account: string | null }
type Source = { row: Raw; label: string; batch: number; check: string; reason: string }
export type Entry = {
  id: number
  account: string
  bank: string
  amount: string
  net: string
  date: string
  time: string
  kind: string
  description: string
  status: string
  category: string
  category_from: string
  merchant: string
  merchant_key: string
  renamed_from: string
  // Название, которое владелец дал человеку, телефону или счёту. source_name — как в выписке.
  personal: boolean
  source_name: string
  rule_keys: string[]
  named: boolean
  city: string
  origin: string
  pair: number | null
  once: boolean
  trips: number[]
  selected: boolean
  excluded: boolean
  sources: Source[]
  candidates: number[]
  // Решение, которое снимет отмена.
  decision: number | null
  history: {
    at: string
    reason: string
    value: { kind: string; category: string; name?: string; once: boolean }
  }[]
}
export type Question = {
  key: string
  row: Raw
  answer: number | null
  options: { tx: number; row: Raw; common: string[] }[]
}
export type Doc = {
  bank: string
  statement_id: string
  account: string
  label: string
  start: string
  end: string
  rows: number
  status: string
  errors: string[]
  warnings: string[]
  checks: string[]
  credits: string
  debits: string
  repeat: boolean
  new: number
  matched: number
  questions: Question[]
  matches: { position: number; tx: number }[]
}
export type Move = { name: string; was: string; now: string; change: string }
type Span = { start: string; end: string; net: string }
export type Month = {
  start: string
  end: string
  days: number
  loaded: boolean
  purchases: number
  net_expenses: string
  per_day: string
}
export type Grain = 'day' | 'week' | 'month'
// range показывает строки за свой период вместо выбранного в фильтре.
export type Selection = {
  title: string
  test: (t: Entry) => boolean
  metric?: keyof Report['metrics']
  range?: [string, string]
  back?: 'Инсайты'
}
export type Trip = {
  id: number
  name: string
  start: string
  end: string
  days: number
  metrics: Report['metrics']
  before: string
  during: string
  after: string
  categories: Report['categories']
  series: Report['series']
  removed: number[]
  unclear: number[]
  unresolved_outgoing: string
}
export type Report = {
  period: [string | null, string | null]
  days: number
  coverage: Record<string, [string, string, string][]>
  covered: Record<string, number>
  rows: Entry[]
  metrics: Record<
    | 'net_expenses'
    | 'per_day'
    | 'median_purchase'
    | 'average_purchase'
    | 'refunds'
    | 'credits'
    | 'debits'
    | 'gross_purchases'
    | 'by_hint'
    | 'unresolved_outgoing',
    string | null
  > & { purchases: number; days_with_purchases: number }
  categories: { name: string; net: string; gross: string; share: number | null }[]
  leaders: string[]
  series: Partial<Record<Grain, Span[]>>
  merchants: { key: string; name: string; count: number; gross: string }[]
  months: Month[]
  matrix: { name: string; cells: string[]; total: string }[]
  comparison: {
    before: Span
    after: Span
    change: string
    percent: number | null
    up: Move[]
    down: Move[]
    gaps: string[]
  } | null
  oneoffs: number[]
  trips: Trip[]
  recurring: { key: string; name: string; amount: string; count: number; dates: string[]; total: string }[]
  loans: { bank: string; kind: string; count: number; cells: string[]; total: string }[]
  clear_pairs: { a: number; b: number; gap: number | null; sure: boolean; why: string }[]
  aliases: Alias[]
  rules: Rule[]
  known_categories: string[]
  batches: { id: number; created: string; rolled_back: string | null; documents: Doc[]; reason: string }[]
}

export async function api<T>(path: string, body: unknown = {}): Promise<T> {
  const response = await fetch('/api/' + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Fin': '1' },
    body: JSON.stringify(body),
  })
  if (!response.ok) throw Error((await response.json()).detail || 'Ошибка запроса')
  return response.json()
}
export function reveal(text: string, aliases: Alias[]) {
  return text.replace(
    /\[([А-ЯЁ]+\d+)\]/g,
    (label, name) => aliases.find((a) => a.name === name)?.shown || label,
  )
}
export const abs = (v: bigint) => (v < 0n ? -v : v)
export function money(value: string | null, exact = true) {
  if (value === null) return '—'
  const n = BigInt(value),
    amount = abs(n)
  const rubles = (amount + (exact ? 0n : 50n)) / 100n
  return (
    (n < 0n ? '−' : '') +
    rubles.toLocaleString('ru-RU') +
    (exact ? ',' + String(amount % 100n).padStart(2, '0') : '') +
    ' ₽'
  )
}
export const date = (v: string) => v.split('-').reverse().join('.')
const names = (options: Intl.DateTimeFormatOptions) =>
  Array.from(
    { length: 12 },
    (_, i) =>
      new Intl.DateTimeFormat('ru-RU', { ...options, timeZone: 'UTC' })
        .formatToParts(Date.UTC(2024, i, 1))
        .find((p) => p.type === 'month')!.value,
  )
const long = names({ month: 'long' })
const short = long.map((name) => name.slice(0, 3))
// Рядом с числом месяц стоит в другой форме: май, но 7 мая.
const dated = names({ day: 'numeric', month: 'long' }).map((name) => name.slice(0, 3))
export const day = (v: string) => Number(v.slice(8)) + ' ' + dated[Number(v.slice(5, 7)) - 1]
export function range(a: string, b: string) {
  const year = a.slice(0, 4) === b.slice(0, 4) ? '' : ' ' + a.slice(0, 4)
  if (a === b) return day(a)
  return (a.slice(0, 7) === b.slice(0, 7) ? String(Number(a.slice(8))) : day(a) + year) + '–' + day(b)
}
// Год нужен в подписи, только если месяцы из разных лет.
export function month(v: string, all: { start: string }[], full = false) {
  const name = (full ? long : short)[Number(v.slice(5, 7)) - 1]
  const years = new Set(all.map((m) => m.start.slice(0, 4))).size > 1
  return name[0].toUpperCase() + name.slice(1) + (years ? ' ' + v.slice(0, 4) : '')
}
// Календарные даты считаем в UTC, чтобы перевод часов их не сдвигал.
const iso = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d)).toISOString().slice(0, 10)
const parts = (v: string) => v.split('-').map(Number)
export function shift(v: string, days: number) {
  const [y, m, d] = parts(v)
  return iso(y, m - 1, d + days)
}
// 31 января плюс месяц — последний день февраля.
export function turn(v: string, months: number) {
  const [y, m, d] = parts(v)
  const last = Number(iso(y, m + months, 0).slice(8))
  return iso(y, m - 1 + months, Math.min(d, last))
}
// Шесть недель с понедельника, в которые попадает весь месяц даты.
export function weeks(v: string) {
  const first = v.slice(0, 8) + '01'
  const before = (new Date(first).getUTCDay() + 6) % 7
  return Array.from({ length: 42 }, (_, i) => shift(first, i - before))
}
const rules = new Intl.PluralRules('ru')
// Формы для 1, 2 и 5.
export function plural(n: number, one: string, few: string, many: string) {
  const form = rules.select(n)
  return n.toLocaleString('ru-RU') + ' ' + (form === 'one' ? one : form === 'few' ? few : many)
}
export const percent = (v: number) => Math.floor(v / 10) + ',' + (v % 10) + '%'
// Ровные отметки оси. Числа нужны только для рисования, суммы остаются в копейках.
export function ticks(low: number, high: number) {
  const rough = Math.max((high - low) / 4, 1)
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((k) => k * power).find((s) => s >= rough * 0.999)!
  const first = Math.floor(low / step)
  const last = Math.max(Math.ceil(high / step), first + 1)
  return Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step)
}
export const category = (t: Entry) => t.category || 'Без категории'
// Название счёта часто уже начинается с банка.
export const place = (t: Entry) => (t.account.startsWith(t.bank) ? '' : t.bank + ' · ') + t.account
export const included = (t: Entry) => t.net !== '0'
export function explanation(t: Entry) {
  if (t.excluded) return 'Исключено фильтром сравнения'
  if (t.pair) return 'Подтверждённая пара · не входит в расходы'
  if (t.kind === 'refund') return 'Уменьшает расходы по дате возврата. Покупка может быть вне периода'
  if (included(t)) return kinds[t.kind] + ' · входит в расходы'
  return (t.status === 'unresolved' ? 'Назначение не подтверждено' : kinds[t.kind]) + ' · не входит в расходы'
}
// Текст для ручной вставки в промпт. Приложение никуда его не отправляет.
export function directory(data: Report) {
  const accounts = new Map(data.rows.map((t) => [t.account, t.bank]))
  const merchants = new Map<string, string>()
  for (const t of data.rows) {
    if (!t.named || t.renamed_from || !(included(t) || t.kind === 'loan_payment')) continue
    // Личное название остаётся в приложении. Метки из разбора PDF в ручном промпте ничего не значат.
    const name = t.personal ? t.source_name : t.merchant
    if (!/\[[А-ЯЁ]+\d+\]/.test(name)) merchants.set(name, t.category)
  }
  const lines = (items: string[]) => items.sort((a, b) => a.localeCompare(b, 'ru')).join('\n')
  return [
    'Счета',
    lines([...accounts].map(([id, bank]) => id + ' — ' + bank)),
    'Продавцы и категории',
    lines([...merchants].map(([name, cat]) => name + (cat ? ' — ' + cat : ''))),
    'Категории',
    data.known_categories.join(', '),
  ].join('\n')
}
export function csv(rows: Entry[]) {
  const quote = (s: string) =>
    '"' + (/^[\s\uFEFF]*[=+@\-＝＋－＠]|^[\t\r\n]/u.test(s) ? "'" : '') + s.replaceAll('"', '""') + '"'
  const data = rows.map((t) =>
    [
      quote(t.date),
      quote(t.account),
      quote(t.merchant),
      quote(t.description),
      t.amount,
      quote(kinds[t.kind]),
      quote(category(t)),
      quote(t.city),
      quote(explanation(t)),
      quote(t.sources.map((s) => s.label + ' №' + s.row.row_no).join(', ')),
    ].join(';'),
  )
  return (
    '\ufeffДата;Счёт;Продавец;Описание;Копейки;Тип;Категория;Город;Учёт;Источники\r\n' + data.join('\r\n')
  )
}
export function download(rows: Entry[]) {
  const url = URL.createObjectURL(new Blob([csv(rows)], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = 'operations.csv'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
