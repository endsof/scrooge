import assert from 'node:assert/strict'
import { csv, money } from '../web/shared.ts'
assert.equal(money('9223372036854775807').replace(/\s/g, ''), '92233720368547758,07₽')
assert.equal(money('-105050', false).replace(/\s/g, ''), '−1051₽')
assert.equal(money(null), '—')
const file = csv([
  {
    date: '2024-02-29',
    account: ' =1',
    description: '+1; "Тест"',
    amount: '-3100',
    kind: 'expense',
    category: '@x',
    net: '3100',
    sources: [],
  },
])
assert(file.includes(`"' =1";"'+1; ""Тест""";-3100;"Покупка";"'@x"`))
console.log('Пройдено · формат сумм и защита CSV')
