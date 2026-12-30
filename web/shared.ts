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
  rule_keys: string[]
  named: boolean
  city: string
  origin: string
  pair: number | null
  once: boolean
  events: string[]
  selected: boolean
  excluded: boolean
  sources: Source[]
  candidates: number[]
  history: { at: string; reason: string; value: { kind: string; category: string; once: boolean } }[]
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
    | 'refunds'
    | 'credits'
    | 'debits'
    | 'gross_purchases'
    | 'by_hint'
    | 'unresolved_outgoing',
    string | null
  > & { purchases: number }
  categories: Record<string, string>
  daily: Record<string, string>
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
export const category = (t: Entry) => t.category || 'Без категории'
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
  for (const t of data.rows)
    if (
      t.named &&
      (included(t) || t.kind === 'loan_payment') &&
      !/^(лицо|счет|телефон|номер)\d+$/.test(t.merchant_key)
    )
      merchants.set(t.merchant, t.category)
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
