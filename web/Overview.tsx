import { useState, type ReactNode } from 'react'
import {
  abs,
  category,
  day,
  included,
  kinds,
  money,
  month,
  percent,
  place,
  plural,
  range,
  ticks,
  type Entry,
  type Grain,
  type Move,
  type Report,
  type Selection,
} from './shared'

type Props = { data: Report; show: (item: Selection) => void; open: (id: number) => void }
// Соседние цвета различимы и при дальтонизме. Рядом всегда есть название и сумма.
const colors = ['#f9ad55', '#0c8976', '#7985d5', '#d97588', '#57b5c6']
const other = '#c7d4d7'
const purchase = (t: Entry) => t.kind === 'expense'
const round = (v: string) => money(v, false)
const signed = (v: string) => (BigInt(v) > 0n ? '+' : '') + round(v)

const icons = {
  logo: 'M5 18V11M12 18V5M19 18v-5',
  info: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 11v5m0-9v.5',
  download: 'M4 15v4h16v-4M12 3v11m-4-4 4 4 4-4',
  wallet: 'M6 6h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V6l14-3v3m4 5h-6v4h6',
  calendar:
    'M6 5h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3M3 10h18M8 3v4m8-4v4M8 15h2m4 0h2',
  receipt: 'M5 3l3 2 4-2 4 2 3-2v18l-3-2-4 2-4-2-3 2zM9 10h6m-6 4h4',
  cart: 'M2 4h3l3 12h10l3-9H6M8 20a1 1 0 1 0 2 0a1 1 0 1 0-2 0M16 20a1 1 0 1 0 2 0a1 1 0 1 0-2 0',
  clock: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 7v5l3 2',
  up: 'M12 19V5m-6 6 6-6 6 6',
  down: 'M12 5v14m-6-6 6 6 6-6',
}
export function Icon({ name, bold }: { name: keyof typeof icons; bold?: boolean }) {
  return (
    <svg
      width={bold ? 24 : 19}
      height={bold ? 24 : 19}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={bold ? 3.3 : 1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      <path d={icons[name]} />
    </svg>
  )
}

export function Segments<T extends string>({
  label,
  value,
  options,
  set,
}: {
  label: string
  value: T
  options: [T, string, boolean?][]
  set: (value: T) => void
}) {
  return (
    <div className="segments" role="group" aria-label={label}>
      {options.map(([key, name, off]) => (
        <button key={key} aria-pressed={key === value} disabled={off} onClick={() => set(key)}>
          {name}
        </button>
      ))}
    </div>
  )
}

function Dynamics({ data, show }: Props) {
  const [chosen, setChosen] = useState<Grain>()
  const size = (g: Grain) => data.series[g]?.length || 0
  // Пока владелец не выбрал шаг, берём тот, при котором столбцы не сливаются.
  const auto =
    size('day') && size('day') <= 31 ? 'day' : size('week') && size('week') <= 27 ? 'week' : 'month'
  const grain = chosen && size(chosen) ? chosen : auto
  const list = data.series[grain] || []
  const values = list.map((b) => Number(b.net) / 100)
  const marks = ticks(Math.min(0, ...values), Math.max(0, ...values))
  const [low, high] = [marks[0], marks[marks.length - 1]]
  const at = (v: number) => ((v - low) / (high - low)) * 100
  const every = Math.ceil(list.length / 7)
  // Крупные разовые покупки выделены в столбце, чтобы не скрывать обычный уровень трат.
  const once = data.rows.filter((t) => data.oneoffs.includes(t.id) && t.selected && !t.excluded)
  const big = list.map((b) => {
    const sum = once
      .filter((t) => t.date >= b.start && t.date <= b.end)
      .reduce((s, t) => s + BigInt(t.net), 0n)
    return sum <= BigInt(b.net) ? sum : 0n
  })
  const height = (v: number) => (Math.abs(v) / (high - low)) * 100 + '%'
  const name = (b: { start: string; end: string }) =>
    grain === 'month'
      ? month(b.start, data.months, true) + ' · ' + range(b.start, b.end)
      : range(b.start, b.end)
  const peak = list.reduce<(typeof list)[number] | undefined>(
    (best, b) => (BigInt(b.net) > BigInt(best?.net || 0) ? b : best),
    undefined,
  )
  return (
    <section>
      <div className="spread">
        <h2>Динамика расходов</h2>
        <Segments
          label="Шаг графика"
          value={grain}
          set={setChosen}
          options={[
            ['day', 'Дни', !size('day')],
            ['week', 'Недели', !size('week')],
            ['month', 'Месяцы', !size('month')],
          ]}
        />
      </div>
      <div className="legend">
        <span>
          <i />
          {big.some(Boolean) ? 'Остальные расходы' : 'Расходы после возвратов'}
        </span>
        {big.some(Boolean) && (
          <span>
            <i className="big" />
            Крупные разовые покупки
          </span>
        )}
      </div>
      <div className="chart">
        <div className="axis" aria-hidden>
          {marks.map((v) => (
            <span key={v} style={{ bottom: at(v) + '%' }}>
              {v.toLocaleString('ru-RU', { notation: 'compact', maximumFractionDigits: 1 })}
            </span>
          ))}
        </div>
        <div className="columns">
          {list.map((b, i) => (
            <button
              key={b.start}
              aria-label={name(b) + ' · ' + round(b.net)}
              className={i < list.length / 3 ? 'left' : i >= (list.length * 2) / 3 ? 'right' : ''}
              onClick={() =>
                show({
                  title: 'Расходы · ' + name(b),
                  test: (t) => included(t) && t.date >= b.start && t.date <= b.end,
                })
              }
            >
              {values[i] !== Number(big[i]) / 100 && (
                <i
                  className={values[i] < 0 ? 'below' : big[i] ? 'under' : ''}
                  style={{
                    bottom: at(Math.min(0, values[i])) + '%',
                    height: height(values[i] - Number(big[i]) / 100),
                  }}
                />
              )}
              {big[i] > 0n && (
                <i
                  className="big"
                  style={{
                    bottom: at(values[i] - Number(big[i]) / 100) + '%',
                    height: height(Number(big[i]) / 100),
                  }}
                />
              )}
              <span className="tip" aria-hidden>
                {name(b)}
                <b>{round(b.net)}</b>
                {big[i] > 0n && 'из них разовые ' + round(String(big[i]))}
              </span>
              {i % every === 0 && (i === 0 || i < list.length - every / 2) && (
                <small aria-hidden className={(i / every) % 2 ? 'extra' : ''}>
                  {grain === 'month' ? month(b.start, data.months) : day(b.start)}
                </small>
              )}
            </button>
          ))}
        </div>
      </div>
      <p className="footnote">
        {peak ? (
          <>
            Максимум · {name(peak)} · <b>{round(peak.net)}</b>. Нажмите на столбец, чтобы открыть операции.
          </>
        ) : (
          'Нет расходов за период'
        )}
      </p>
    </section>
  )
}

const size = 2 * Math.PI * 49
function Categories({ data, show }: Props) {
  const [all, setAll] = useState(false)
  const [active, setActive] = useState('')
  const paid = data.categories.filter((c) => c.gross !== '0')
  const top = paid.slice(0, colors.length)
  const rest = paid.slice(colors.length)
  // Крупнейшие за всё время категории сохраняют цвет в любом периоде.
  const free = colors.filter((_, i) => !top.some((c) => c.name === data.leaders[i]))
  const slices = top.map((c) => ({
    ...c,
    color: data.leaders.includes(c.name) ? colors[data.leaders.indexOf(c.name)] : free.shift()!,
    test: (t: Entry) => included(t) && category(t) === c.name,
  }))
  if (rest.length) {
    const known = new Set(top.map((c) => c.name))
    slices.push({
      name: 'Остальные',
      net: '0',
      gross: String(rest.reduce((sum, c) => sum + BigInt(c.gross), 0n)),
      share: 1000 - top.reduce((sum, c) => sum + c.share!, 0),
      color: other,
      test: (t) => included(t) && !known.has(category(t)),
    })
  }
  const list = all
    ? data.categories.map((c) => ({
        ...c,
        color: slices.find((s) => s.name === c.name)?.color || other,
        test: (t: Entry) => included(t) && category(t) === c.name,
      }))
    : slices
  const focus = slices.find((s) => s.name === active)
  let turn = 0
  return (
    <section>
      <div className="spread">
        <h2>Категории</h2>
        {rest.length > 0 && (
          <button className="link" onClick={() => setAll(!all)}>
            {all ? 'Свернуть' : 'Все категории'}
          </button>
        )}
      </div>
      <small>Доли от суммы до возвратов</small>
      {!slices.length && <p>Нет покупок за период</p>}
      {slices.length > 0 && (
        <div className="donut">
          <svg viewBox="0 0 120 120" aria-hidden>
            {slices.map((s) => {
              const part = (s.share! / 1000) * size
              const start = turn
              turn += part
              return (
                <circle
                  key={s.name}
                  cx="60"
                  cy="60"
                  r="49"
                  stroke={s.color}
                  opacity={focus && focus !== s ? 0.35 : 1}
                  strokeDasharray={Math.max(part - (slices.length > 1 ? 1.6 : 0), 0.4) + ' ' + size}
                  strokeDashoffset={-start}
                  onMouseEnter={() => setActive(s.name)}
                  onMouseLeave={() => setActive('')}
                  onClick={() => show({ title: s.name, test: s.test })}
                />
              )
            })}
          </svg>
          <div>
            <b>{focus ? percent(focus.share!) : paid.length}</b>
            <small>
              {focus
                ? focus.name
                : plural(paid.length, 'категория', 'категории', 'категорий').replace(/^\S+ /, '')}
            </small>
          </div>
        </div>
      )}
      {list.map((c) => (
        <button
          key={c.name}
          className="item share"
          onMouseEnter={() => setActive(c.name)}
          onMouseLeave={() => setActive('')}
          onClick={() => show({ title: c.name, test: c.test })}
        >
          <span>
            <i style={{ background: c.color }} />
            {c.name}
          </span>
          <b>{round(c.gross)}</b>
          <span>{percent(c.share!)}</span>
        </button>
      ))}
    </section>
  )
}

function Sellers({ data, show, all }: Props & { all: () => void }) {
  const [by, setBy] = useState<'gross' | 'count'>('gross')
  const list = [...data.merchants].sort((a, b) => (by === 'count' ? b.count - a.count : 0)).slice(0, 6)
  const max = by === 'count' ? BigInt(list[0]?.count || 1) : BigInt(list[0]?.gross || 1)
  return (
    <section>
      <div className="spread">
        <h2>Где платил</h2>
        <Segments
          label="Порядок продавцов"
          value={by}
          set={setBy}
          options={[
            ['gross', 'По сумме'],
            ['count', 'По частоте'],
          ]}
        />
      </div>
      <small>Суммы до возвратов</small>
      {!list.length && <p>Нет покупок за период</p>}
      {list.map((m) => (
        <button
          key={m.key}
          className="item rank"
          onClick={() => show({ title: m.name, test: (t) => purchase(t) && t.merchant_key === m.key })}
        >
          <span>
            {m.name} <span className="muted">{m.count} ×</span>
          </span>
          <b>{round(m.gross)}</b>
          <div className="track">
            <div style={{ width: String((BigInt(by === 'count' ? m.count : m.gross) * 100n) / max) + '%' }} />
          </div>
        </button>
      ))}
      {data.merchants.length > list.length && (
        <button className="link" onClick={all}>
          Все продавцы · {data.merchants.length}
        </button>
      )}
    </section>
  )
}

function Largest({ data, show, open, exclude }: Props & { exclude: (id: number) => void }) {
  const list = data.rows
    .filter((t) => t.selected && !t.excluded && purchase(t))
    .sort((a, b) => Number(BigInt(a.amount) - BigInt(b.amount)))
    .slice(0, 6)
  return (
    <section>
      <div className="spread">
        <h2>Крупнейшие платежи</h2>
        <button className="link" onClick={() => show({ title: 'Все расходы', test: included })}>
          Все расходы
        </button>
      </div>
      <small>Исключить — посмотреть расходы без этой покупки. Вернуть её можно переключателем вверху.</small>
      {!list.length && <p>Нет покупок за период</p>}
      {list.map((t) => (
        <div key={t.id} className="marked">
          <button className="row" onClick={() => open(t.id)}>
            <span>
              {day(t.date)}
              <small>{t.time.slice(0, 5)}</small>
            </span>
            <span>
              <b>{t.merchant}</b>
              <small>{place(t)}</small>
            </span>
            <span>{category(t)}</span>
            <span>
              <b>{money(t.amount)}</b>
              <small>{kinds[t.kind]}</small>
            </span>
          </button>
          <button
            className="mark"
            aria-label={'Исключить · ' + t.merchant + ' · ' + money(t.amount)}
            onClick={() => exclude(t.id)}
          >
            Исключить
          </button>
        </div>
      ))}
    </section>
  )
}

function Months({ data, show }: Props) {
  const c = data.comparison
  return (
    <section>
      <h2>По месяцам</h2>
      <small>За все месяцы, с учётом возвратов по дате зачисления</small>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Месяц</th>
              <th>Оплат</th>
              <th>Расходы</th>
              <th>В день</th>
            </tr>
          </thead>
          <tbody>
            {data.months.map((m) => (
              <tr key={m.start}>
                <th>
                  {month(m.start, data.months, true)}
                  <small>{m.loaded ? plural(m.days, 'день', 'дня', 'дней') : 'Нет выписок'}</small>
                </th>
                <td>{m.loaded ? m.purchases : '—'}</td>
                <td>
                  <button
                    disabled={!m.loaded}
                    onClick={() =>
                      show({
                        title: 'Расходы · ' + month(m.start, data.months, true),
                        test: included,
                        range: [m.start, m.end],
                      })
                    }
                  >
                    <b>{m.loaded ? round(m.net_expenses) : '—'}</b>
                  </button>
                </td>
                <td>{m.loaded ? round(m.per_day) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="notice">
        {!c ? (
          'Для сравнения нужны выписки за предыдущий месяц, загруженные с первого числа.'
        ) : c.change === '0' ? (
          'Расходы не изменились.'
        ) : (
          <>
            {range(c.after.start, c.after.end)} к {range(c.before.start, c.before.end)}. Расходы{' '}
            {BigInt(c.change) > 0n ? 'выросли' : 'снизились'} на{' '}
            <b>
              {round(String(abs(BigInt(c.change))))}
              {c.percent !== null && ' · ' + percent(c.percent)}
            </b>
            .
          </>
        )}
        {!!c?.gaps.length && ' Выписки не за все дни · ' + c.gaps.join(', ') + '.'}
      </div>
    </section>
  )
}

function Comparison({ data, show }: Props) {
  const c = data.comparison
  if (!c) return null
  const side = (s: typeof c.after) => (
    <button
      className="item"
      onClick={() => show({ title: 'Расходы', test: included, range: [s.start, s.end] })}
    >
      <span>{range(s.start, s.end)}</span>
      <b>{round(s.net)}</b>
    </button>
  )
  const moves = (title: string, icon: 'up' | 'down', list: Move[]) => (
    <div>
      <h3>
        <Icon name={icon} />
        {title}
      </h3>
      {!list.length && <p>Таких категорий нет</p>}
      {list.map((m) => (
        <button
          key={m.name}
          className="item"
          onClick={() =>
            show({
              title: m.name,
              // У неполного месяца между отрезками остаются дни, которых в сравнении нет.
              test: (t) =>
                included(t) &&
                category(t) === m.name &&
                [c.before, c.after].some((s) => t.date >= s.start && t.date <= s.end),
              range: [c.before.start, c.after.end],
            })
          }
        >
          <span>
            {m.name}
            <small>{m.was === '0' ? 'Раньше не было' : round(m.was) + ' → ' + round(m.now)}</small>
          </span>
          <b>{signed(m.change)}</b>
        </button>
      ))}
    </div>
  )
  return (
    <section>
      <h2>Что изменилось</h2>
      <div className="columns3">
        <div>
          <h3>
            <Icon name="clock" />
            {month(c.after.start, data.months, true)} и предыдущий месяц
          </h3>
          {side(c.after)}
          {side(c.before)}
        </div>
        {moves('Больше всего выросли', 'up', c.up)}
        {moves('Больше всего снизились', 'down', c.down)}
      </div>
    </section>
  )
}

function Matrix({ data, show }: Props) {
  const [all, setAll] = useState(false)
  const list = all ? data.matrix : data.matrix.slice(0, 6)
  const max = Math.max(1, ...data.matrix.flatMap((c) => c.cells.map((v) => Math.abs(Number(v)))))
  return (
    <section>
      <div className="spread">
        <h2>Сравнение категорий</h2>
        {data.matrix.length > 6 && (
          <button className="link" onClick={() => setAll(!all)}>
            {all ? 'Свернуть' : 'Все категории · ' + data.matrix.length}
          </button>
        )}
      </div>
      <small>За все месяцы, после возвратов. Минус означает, что возвраты превысили оплаты.</small>
      <Table
        data={data}
        title="Категория"
        exact={false}
        tint={(v) =>
          v === '0'
            ? undefined
            : `rgb(${Number(v) < 0 ? '199 86 99' : '12 137 118'} / ${0.05 + (0.13 * Math.abs(Number(v))) / max})`
        }
        rows={list.map((c) => ({
          name: c.name,
          cells: c.cells,
          total: c.total,
          test: (t) => included(t) && category(t) === c.name,
        }))}
        show={show}
      />
    </section>
  )
}

type Line = { name: string; cells: string[]; total: string; test: (t: Entry) => boolean; sum?: boolean }
function Table({
  data,
  title,
  rows,
  exact,
  tint,
  show,
}: {
  data: Report
  title: string
  rows: Line[]
  exact: boolean
  tint?: (v: string) => string | undefined
  show: Props['show']
}) {
  const whole: [string, string] = [data.months[0].start, data.months[data.months.length - 1].end]
  const cell = (r: Line, v: string, name: string, span: [string, string]) =>
    v === '0' ? (
      '—'
    ) : (
      <button onClick={() => show({ title: r.name + ' · ' + name, test: r.test, range: span })}>
        {money(v, exact)}
      </button>
    )
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th>{title}</th>
            {data.months.map((m) => (
              <th key={m.start}>{month(m.start, data.months)}</th>
            ))}
            <th>Итого</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name} className={r.sum ? 'sum' : ''}>
              <th>{r.name}</th>
              {r.cells.map((v, i) => {
                const m = data.months[i]
                return (
                  <td key={m.start} style={{ background: tint?.(v) }}>
                    {cell(r, v, month(m.start, data.months, true), [m.start, m.end])}
                  </td>
                )
              })}
              <td>
                <b>{cell(r, r.total, 'все месяцы', whole)}</b>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Loans({ data, show }: Props) {
  if (!data.loans.length) return null
  const add = (list: string[]) => String(list.reduce((sum, v) => sum + BigInt(v), 0n))
  const paid = (t: Entry) =>
    (t.kind === 'loan_payment' || t.kind === 'card_payment') && !t.pair && BigInt(t.amount) < 0n
  const rows: Line[] = data.loans.map((p) => ({
    name: p.bank + ' · ' + kinds[p.kind].toLowerCase(),
    cells: p.cells,
    total: p.total,
    test: (t) => paid(t) && t.bank === p.bank && t.kind === p.kind,
  }))
  const total = add(data.loans.map((p) => p.total))
  if (rows.length > 1)
    rows.push({
      name: 'Итого',
      cells: data.months.map((_, i) => add(data.loans.map((p) => p.cells[i]))),
      total,
      test: paid,
      sum: true,
    })
  return (
    <section>
      <div className="spread">
        <h2>Погашение кредитов</h2>
        <button
          className="link"
          onClick={() =>
            show({
              title: 'Погашение кредитов',
              test: paid,
              range: [data.months[0].start, data.months[data.months.length - 1].end],
            })
          }
        >
          Все платежи
        </button>
      </div>
      <small>
        Отдельно от расходов, за все месяцы. Банк, со счёта которого заплатили. Погашение своей кредитки
        уходит отсюда, когда найдена пара.
      </small>
      <strong>{money(total)}</strong>
      <Table data={data} title="Банк" exact rows={rows} show={show} />
    </section>
  )
}

function Recurring({ data, show }: Props) {
  if (!data.recurring.length) return null
  const whole: [string, string] = [data.months[0].start, data.months[data.months.length - 1].end]
  return (
    <section>
      <h2>Повторяющиеся платежи</h2>
      <small>
        За все месяцы. Одинаковая сумма у одного продавца минимум в три разных дня. Это могут быть обычные
        повторные покупки.
      </small>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Получатель</th>
              <th>Платёж</th>
              <th>Раз</th>
              <th>Даты</th>
              <th>Всего</th>
            </tr>
          </thead>
          <tbody>
            {data.recurring.map((r) => (
              <tr key={r.key + r.amount}>
                <th>{r.name}</th>
                <td>{money(String(abs(BigInt(r.amount))))}</td>
                <td>{r.count}</td>
                <td>
                  {r.dates.length > 5 && 'ещё ' + (r.dates.length - 5) + ', '}
                  {r.dates.slice(-5).map(day).join(', ')}
                </td>
                <td>
                  <button
                    onClick={() =>
                      show({
                        title: r.name + ' · по ' + money(String(abs(BigInt(r.amount)))),
                        test: (t) => purchase(t) && t.merchant_key === r.key && t.amount === r.amount,
                        range: whole,
                      })
                    }
                  >
                    <b>{money(r.total)}</b>
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function Overview({
  data,
  show,
  open,
  go,
  exclude,
  banner,
}: Props & {
  go: (page: 'Продавцы' | 'На разбор') => void
  exclude: (id: number) => void
  banner: ReactNode
}) {
  const m = data.metrics
  const props = { data, show, open }
  const cards: [string, string, (t: Entry) => boolean, string, Selection['metric'], keyof typeof icons][] = [
    [
      'Расходы',
      round(m.net_expenses!),
      included,
      'После возвратов на ' + round(m.refunds!),
      'net_expenses',
      'wallet',
    ],
    [
      'В среднем за день',
      money(m.per_day, false),
      included,
      plural(m.days_with_purchases, 'день', 'дня', 'дней') + ' с покупками',
      'per_day',
      'calendar',
    ],
    [
      'Медианный чек',
      money(m.median_purchase, false),
      purchase,
      'Средний чек ' + money(m.average_purchase, false),
      'median_purchase',
      'receipt',
    ],
    [
      'Покупки',
      String(m.purchases),
      purchase,
      'До возвратов ' + round(m.gross_purchases!),
      'purchases',
      'cart',
    ],
  ]
  const turns: [string, string | null, (t: Entry) => boolean][] = [
    ['Списания', m.debits, (t) => BigInt(t.amount) < 0n],
    ['Зачисления', m.credits, (t) => BigInt(t.amount) > 0n],
    ['Возвраты', m.refunds, (t) => t.kind === 'refund'],
    ['По подсказке импорта', m.by_hint, (t) => t.origin === 'Подсказка импорта' && included(t)],
  ]
  const unclear = (t: Entry) => t.status === 'unresolved' && BigInt(t.amount) < 0n
  return (
    <>
      <div className="cards">
        {cards.map(([title, value, test, subtitle, metric, icon]) => (
          <button key={title} onClick={() => show({ title, test, metric })}>
            <span>
              {title}
              <i>
                <Icon name={icon} />
              </i>
            </span>
            <strong>{value}</strong>
            <small>{subtitle}</small>
          </button>
        ))}
      </div>
      {banner}
      <div className="two wide">
        <Dynamics {...props} />
        <Categories {...props} />
      </div>
      <Comparison {...props} />
      <Loans {...props} />
      <div className="two">
        <Sellers {...props} all={() => go('Продавцы')} />
        {data.months.length > 0 && <Months {...props} />}
      </div>
      {data.matrix.length > 0 && <Matrix {...props} />}
      <Recurring {...props} />
      <Largest {...props} exclude={exclude} />
      <section>
        <div className="spread">
          <h2>Что осталось за пределами расходов</h2>
          <button className="link" onClick={() => go('На разбор')}>
            Разобрать
          </button>
        </div>
        <p>
          <button className="link" onClick={() => show({ title: 'Списания без назначения', test: unclear })}>
            {money(m.unresolved_outgoing)}
          </button>{' '}
          — списания без установленного назначения. Пока они не разобраны, нельзя сказать, сколько из них
          потрачено.
        </p>
        <div className="line turns">
          {turns.map(([title, value, test]) => (
            <button key={title} onClick={() => show({ title, test })}>
              {title} · {money(value)}
            </button>
          ))}
        </div>
      </section>
    </>
  )
}
