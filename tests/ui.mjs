import assert from 'node:assert/strict'
import { csv, directory, money } from '../web/shared.ts'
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
    { ...entry, merchant: 'Свой счёт', net: '0', kind: 'transfer' },
  ],
  known_categories: ['Спорт'],
})
assert.equal(text, 'Счета\nmain — Банк\nПродавцы и категории\nЗал — Спорт\nКатегории\nСпорт')
console.log('Пройдено · формат сумм и защита CSV')
