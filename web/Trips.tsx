import { useEffect, useRef, useState } from 'react'
import { api, category, day, included, money, percent, place, plural, range } from './shared'
import { type Entry, type Report, type Trip } from './shared'
import { Period } from './Period'

const colors = ['#0c8976', '#4f8ba3', '#7985d5', '#e09a4f']
export const dates = (t: Trip) => range(t.start.slice(0, 10), t.end.slice(0, 10))
// До поездки, во время неё или после. Без времени операция относится ко всему дню.
function when(t: Entry, trip: Trip) {
  const size = t.time ? 16 : 10
  const moment = (t.date + 'T' + t.time).slice(0, size)
  return moment < trip.start.slice(0, size) ? 'before' : moment > trip.end.slice(0, size) ? 'after' : 'during'
}
const sum = (rows: Entry[]) => money(String(rows.reduce((s, t) => s + BigInt(t.net), 0n)))

export function Mountains() {
  return (
    <svg className="mountains" viewBox="0 0 400 140" preserveAspectRatio="xMaxYMax" aria-hidden>
      <circle cx="274" cy="50" r="25" fill="#fff" />
      <path fill="#badce3" d="M0 140 86 55 130 90 208 13 267 90 316 52 400 140Z" />
      <path
        fill="#fff"
        d="m208 13-46 46 30-10 14 12 9-24 29 24ZM86 55 60 81l25-9 5 10 5-10 16 3ZM316 52l-23 18 19-3 7 9 5-10 14 7Z"
      />
      <path fill="#78afbd" d="M0 140 116 79 168 117 253 69 311 101 400 74V140Z" />
      <path fill="#508997" d="M0 139 98 117 175 136 273 97 400 130V140Z" />
    </svg>
  )
}

export function Banner({ trip, show }: { trip: Trip; show: () => void }) {
  const early = trip.before !== '0'
  return (
    <section className="banner">
      <Mountains />
      <div className="spread">
        <div>
          <h2>
            {trip.name} · {dates(trip)}
          </h2>
          <small>
            {plural(trip.days, 'день', 'дня', 'дней')}
            {early && ' и оплаченное заранее'}
          </small>
        </div>
        <div className="spread">
          <strong>{money(trip.metrics.net_expenses)}</strong>
          <button className="solid" onClick={show}>
            Разбор поездки
          </button>
        </div>
      </div>
    </section>
  )
}

export function TripForm({
  trip,
  close,
  saved,
}: {
  trip?: Trip
  close: () => void
  saved: (id?: number) => Promise<void>
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  const [name, setName] = useState(trip?.name || '')
  const [start, setStart] = useState((trip?.start || 'T00:00').split('T'))
  const [end, setEnd] = useState((trip?.end || 'T23:59').split('T'))
  const [picking, setPicking] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }
  const clock = (title: string, value: string[], set: (v: string[]) => void, spare: string) => (
    <label>
      {title}
      <input type="time" value={value[1]} onChange={(e) => set([value[0], e.target.value || spare])} />
    </label>
  )
  return (
    <dialog ref={ref} onCancel={close} aria-label="Поездка">
      <div className="spread">
        <h2>{trip ? 'Изменить поездку' : 'Новая поездка'}</h2>
        <button aria-label="Закрыть" onClick={close}>
          ×
        </button>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (!start[0]) return setError('Выберите даты поездки')
          run(async () => {
            const body = { id: trip?.id ?? null, name, start: start.join('T'), end: end.join('T') }
            await saved((await api<{ id: number }>('trip/save', body)).id)
          })
        }}
      >
        <fieldset disabled={busy}>
          <label>
            Название
            <input
              required
              maxLength={60}
              value={name}
              placeholder="Например, Горы зимой"
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <Period
            label="Даты поездки"
            value={[start[0], end[0]]}
            set={([a, b]) => {
              setStart([a, start[1]])
              setEnd([b, end[1]])
              setError('')
            }}
            open={picking}
            toggle={setPicking}
          />
          <div className="two">
            {clock('Время начала', start, setStart, '00:00')}
            {clock('Время конца', end, setEnd, '23:59')}
          </div>
          <p>
            Все расходы между началом и концом войдут в поездку сами. Билеты и другие платежи вне этих дат
            можно добавить потом, лишнее — убрать. Время сравнивается с тем, что указано в выписке.
          </p>
          {error && <p role="alert">{error}</p>}
          <button className="primary">{trip ? 'Сохранить' : 'Создать поездку'}</button>
          {trip && (
            <button
              type="button"
              onClick={() => {
                if (confirm('Удалить поездку «' + trip.name + '»? Сами операции останутся.'))
                  run(async () => {
                    await api('trip/delete/' + trip.id)
                    await saved()
                  })
              }}
            >
              Удалить поездку
            </button>
          )}
        </fieldset>
      </form>
    </dialog>
  )
}

type Pick = { title: string; test: (t: Entry) => boolean }
export function TripPage({
  trip,
  data,
  open,
  mark,
}: {
  trip: Trip
  data: Report
  open: (id: number) => void
  mark: (tx: number, member: boolean) => void
}) {
  const [pick, setPick] = useState<Pick>()
  const [query, setQuery] = useState('')
  const list = useRef<HTMLElement>(null)
  const byDate = (a: Entry, b: Entry) => (a.date + a.time).localeCompare(b.date + b.time)
  const rows = [...data.rows].sort(byDate)
  const members = rows.filter((t) => t.trips.includes(trip.id))
  const removed = rows.filter((t) => trip.removed.includes(t.id))
  const unclear = (t: Entry) => trip.unclear.includes(t.id)
  const chosen = pick ? rows.filter(pick.test) : members
  const choose = (title: string, test: Pick['test']) => {
    setPick({ title, test })
    list.current?.scrollIntoView({ behavior: 'smooth' })
  }
  const own = (test: Pick['test']) => (t: Entry) => t.trips.includes(trip.id) && test(t)
  const step = (['day', 'week', 'month'] as const).find((g) => {
    const n = trip.series[g]?.length || 0
    return n > 0 && (n <= 31 || g === 'month')
  })
  const spans = (step && trip.series[step]) || []
  const max = spans.reduce((m, s) => (BigInt(s.net) > m ? BigInt(s.net) : m), 1n)
  const text = query.trim().toLowerCase()
  const found = text
    ? rows.filter(
        (t) =>
          included(t) &&
          !t.trips.includes(trip.id) &&
          [t.merchant, t.description, category(t), t.city, day(t.date), money(t.amount)]
            .join(' ')
            .toLowerCase()
            .replace(/\s/g, ' ')
            .includes(text),
      )
    : []
  // Сначала ближайшие к поездке: билеты обычно покупают незадолго до неё.
  const far = (t: Entry) => Math.abs(Date.parse(t.date) - Date.parse(trip.start.slice(0, 10)))
  found.sort((a, b) => far(a) - far(b))
  const row = (t: Entry, action?: [string, boolean]) => (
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
          <b className={BigInt(t.amount) > 0n ? 'positive' : ''}>
            {BigInt(t.amount) > 0n && '+'}
            {money(t.amount)}
          </b>
        </span>
      </button>
      {action && (
        <button
          className="mark"
          aria-label={action[0] + ' · ' + t.merchant + ' · ' + money(t.amount)}
          onClick={() => mark(t.id, action[1])}
        >
          {action[0]}
        </button>
      )}
    </div>
  )
  const parts = (
    [
      ['before', 'До начала'],
      ['during', dates(trip)],
      ['after', 'После возвращения'],
    ] as const
  ).filter(([key]) => key === 'during' || trip[key] !== '0')
  return (
    <>
      <section className="banner dark">
        <Mountains />
        <div>
          <small>Стоимость поездки · {plural(members.length, 'операция', 'операции', 'операций')}</small>
          <strong>{money(trip.metrics.net_expenses)}</strong>
          <p>В среднем {money(trip.metrics.per_day, false)} в день</p>
        </div>
      </section>
      <div className="parts">
        {parts.map(([key, title]) => (
          <button
            key={key}
            onClick={() =>
              choose(
                title,
                own((t) => when(t, trip) === key),
              )
            }
          >
            <small>{title}</small>
            <b>{money(trip[key])}</b>
          </button>
        ))}
      </div>
      {trip.unclear.length > 0 && (
        <p className="notice warn">
          В эти даты есть списания без назначения на {money(trip.unresolved_outgoing)}. Если это траты
          поездки, выберите для них «Покупка», и они войдут в сумму.{' '}
          <button className="link" onClick={() => choose('Списания без назначения', unclear)}>
            Показать · {trip.unclear.length}
          </button>
        </p>
      )}
      <div className="two">
        <section>
          <h2>На что ушли деньги</h2>
          <small>Нажмите на категорию, чтобы увидеть платежи. Доли от суммы до возвратов</small>
          {trip.categories.map((c, i) => (
            <button
              key={c.name}
              className="item rank"
              onClick={() =>
                choose(
                  c.name,
                  own((t) => category(t) === c.name),
                )
              }
            >
              <span>
                {c.name}{' '}
                <span className="muted">{members.filter((t) => category(t) === c.name).length} ×</span>
              </span>
              <b>
                {money(c.gross)} <span className="muted">{percent(c.share || 0)}</span>
              </b>
              <div className="track">
                <div style={{ width: (c.share || 0) / 10 + '%', background: colors[i % colors.length] }} />
              </div>
            </button>
          ))}
          {!members.length && <p>В эти даты расходов нет</p>}
        </section>
        <section>
          <h2>{step === 'day' ? 'По дням' : step === 'week' ? 'По неделям' : 'По месяцам'}</h2>
          <small>По дате операции, без оплаченного до и после поездки</small>
          <div className="days">
            {spans.map((s) => (
              <button
                key={s.start}
                className="item"
                disabled={s.net === '0'}
                onClick={() =>
                  choose(
                    range(s.start, s.end),
                    own((t) => t.date >= s.start && t.date <= s.end),
                  )
                }
              >
                <span>{range(s.start, s.end)}</span>
                <span className="track">
                  <span style={{ width: Math.max(0, Number((BigInt(s.net) * 1000n) / max) / 10) + '%' }} />
                </span>
                <b>{money(s.net)}</b>
              </button>
            ))}
          </div>
        </section>
      </div>
      <section ref={list}>
        <div className="spread">
          <h2>{pick ? pick.title : 'Все расходы поездки'}</h2>
          {pick && (
            <button className="link" onClick={() => setPick(undefined)}>
              Показать все
            </button>
          )}
        </div>
        <small>
          {plural(chosen.length, 'операция', 'операции', 'операций')} · {sum(chosen)}
        </small>
        {chosen.map((t) => row(t, t.trips.includes(trip.id) ? ['Убрать', false] : undefined))}
      </section>
      <section>
        <h2>Добавить билеты и другие платежи</h2>
        <small>Найдите расход, оплаченный до или после поездки. Дата самой операции не изменится.</small>
        <div className="search">
          <input
            aria-label="Найти платёж"
            placeholder="Название, категория, дата или сумма"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        {found.slice(0, 8).map((t) => row(t, ['Добавить', true]))}
        {found.length > 8 && <p>Показаны 8 ближайших к поездке из {found.length}. Уточните запрос.</p>}
        {text && !found.length && <p>Ничего не найдено среди расходов вне поездки.</p>}
      </section>
      {removed.length > 0 && (
        <section>
          <h2>Убрано из поездки</h2>
          {removed.map((t) => row(t, ['Вернуть', true]))}
        </section>
      )}
    </>
  )
}
