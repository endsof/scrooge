import assert from 'node:assert/strict'
import { csv, day, directory, money, month, percent, plural, range, ticks } from '../web/shared.ts'
assert.equal(money('9223372036854775807').replace(/\s/g, ''), '92233720368547758,07₽')
assert.equal(money('-105050', false).replace(/\s/g, ''), '−1051₽')
assert.equal(money(null), '—')
const file = csv([
  {
    date: '2024-02-29',
    account: ' =1',
    merchant: '=2',
    description: '+1; "Тест"',
    city: '',
    amount: '-3100',
    kind: 'expense',
    category: '@x',
    net: '3100',
    sources: [],
  },
])
assert(file.includes(`"' =1";"'=2";"'+1; ""Тест""";-3100;"Покупка";"'@x";""`))
const entry = {
  merchant_key: 'x',
  account: 'main',
  bank: 'Банк',
  named: true,
  net: '1',
  kind: 'expense',
  category: 'Спорт',
}
const text = directory({
  rows: [
    { ...entry, merchant: 'Зал' },
    { ...entry, merchant: 'Зал' },
    { ...entry, merchant: 'Частный перевод', named: false },
    { ...entry, merchant: 'Подарок', renamed_from: 'Зал' },
    { ...entry, merchant: 'Свой счёт', net: '0', kind: 'transfer' },
  ],
  known_categories: ['Спорт'],
})
assert.equal(text, 'Счета\nmain — Банк\nПродавцы и категории\nЗал — Спорт\nКатегории\nСпорт')
assert.equal(day('2026-05-07'), '7 мая')
assert.equal(range('2026-10-07', '2026-10-13'), '7–13 окт')
assert.equal(range('2025-12-31', '2026-01-06'), '31 дек 2025–6 янв')
assert.equal(range('2026-09-30', '2026-09-30'), '30 сен')
assert.equal(month('2026-10-01', [{ start: '2026-10-01' }]), 'Окт')
assert.equal(month('2026-01-01', [{ start: '2025-12-01' }, { start: '2026-01-01' }], true), 'Январь 2026')
assert.equal(percent(36), '3,6%')
assert.equal(
  [1, 3, 11, 21].map((n) => plural(n, 'день', 'дня', 'дней')).join(),
  '1 день,3 дня,11 дней,21 день',
)
assert.deepEqual(ticks(0, 258649), [0, 100000, 200000, 300000])
assert.deepEqual(ticks(-300, 900), [-500, 0, 500, 1000])
assert.deepEqual(ticks(0, 0), [0, 1])
console.log('Пройдено · формат сумм и защита CSV')
