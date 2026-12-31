import { useState } from 'react'
import { api, date, matched, money, type Entry, type Report } from './shared'

const minutes = (gap: number | null) =>
  gap === null
    ? 'время не указано'
    : gap < 60
      ? 'разница ' + gap + ' мин'
      : 'разница ' + Math.floor(gap / 60) + ' ч ' + (gap % 60) + ' мин'

// Компонент получает новый key при изменении списка, поэтому выбор не относится к старым парам.
export function Pairs({
  data,
  rows,
  open,
  show,
  reload,
}: {
  data: Report
  rows: Entry[]
  open: (id: number) => void
  show: (title: string, test: (t: Entry) => boolean) => void
  reload: () => Promise<void>
}) {
  const visible = new Set(rows.map((t) => t.id))
  const all = new Map(data.rows.map((t) => [t.id, t]))
  const list = data.clear_pairs.filter((p) => visible.has(p.a) || visible.has(p.b))
  const [chosen, setChosen] = useState(new Set(list.filter((p) => p.sure).map((p) => p.a)))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const found = rows.filter((t) => matched(t) && BigInt(t.amount) < 0n).length
  const done = found > 0 && (
    <p className="notice">
      Переводы между своими счетами приложение свело само, пар · {found}. В расходы они не входят.{' '}
      <button className="link" onClick={() => show('Найденные пары', matched)}>
        Показать
      </button>
    </p>
  )
  if (!list.length) return done
  const picked = list.filter((p) => chosen.has(p.a))
  const side = (t: Entry) => (
    <button onClick={() => open(t.id)}>
      {date(t.date)} {t.time} · {t.account} · {t.description} ↗
    </button>
  )
  return (
    <>
      {done}
      <section>
        <h2>Вероятные пары переводов · {list.length}</h2>
        <p>
          Суммы встречные, но в переводе есть чужое имя или телефон, назван другой счёт либо совпала только
          дата, поэтому решаете вы. После подтверждения приложение запомнит имя и телефон как ваши.
        </p>
        <fieldset disabled={busy}>
          <div className="bars">
            {list.map((p) => {
              const a = all.get(p.a)!
              const b = all.get(p.b)!
              return (
                <article key={p.a}>
                  <label>
                    <input
                      type="checkbox"
                      checked={chosen.has(p.a)}
                      onChange={(e) => {
                        const next = new Set(chosen)
                        if (e.target.checked) next.add(p.a)
                        else next.delete(p.a)
                        setChosen(next)
                      }}
                    />
                    <b>{money(b.amount)}</b> ·{' '}
                    {a.account === b.account ? 'Отмена перевода' : a.account + ' → ' + b.account} ·{' '}
                    {p.why || minutes(p.gap)}
                  </label>
                  <div className="two">
                    {side(a)}
                    {side(b)}
                  </div>
                </article>
              )
            })}
          </div>
          <button
            className="primary"
            disabled={!picked.length}
            onClick={async () => {
              setBusy(true)
              setError('')
              try {
                await api('pairs', { pairs: picked.map((p) => [p.a, p.b]) })
                await reload()
              } catch (e) {
                setError((e as Error).message)
              }
              setBusy(false)
            }}
          >
            Подтвердить выбранные · {picked.length}
          </button>
          <button
            onClick={() => setChosen(new Set(picked.length === list.length ? [] : list.map((p) => p.a)))}
          >
            {picked.length === list.length ? 'Снять все' : 'Выбрать все'}
          </button>
        </fieldset>
        {error && <p role="alert">{error}</p>}
      </section>
    </>
  )
}
