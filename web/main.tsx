import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Import } from './Import'
import { Merchants, RuleForm, target } from './Merchants'
import { Pairs } from './Pairs'
import {
  abs,
  api,
  category,
  date,
  download,
  explanation,
  included,
  kinds,
  money,
  reveal,
  statuses,
  type Report,
  type Entry,
} from './shared'
import './style.css'

type Selection = { title: string; test: (t: Entry) => boolean; metric?: keyof Report['metrics'] }
type Show = (item: Selection) => void
const purchase = (t: Entry) => t.kind === 'expense'
function Overview({ data, show }: { data: Report; show: Show }) {
  const m = data.metrics
  const cards: [string, Exclude<keyof Report['metrics'], 'purchases'>, (t: Entry) => boolean, string][] = [
    ['Расходы после возвратов', 'net_expenses', included, 'За выбранный период'],
    ['В день', 'per_day', included, 'Календарных дней · ' + data.days],
    ['Медианный чек', 'median_purchase', purchase, 'Покупок · ' + m.purchases],
    ['Возвраты', 'refunds', (t) => t.kind === 'refund', 'Уже вычтены'],
  ]
  function chart(title: string, values: Record<string, string>, daily = false) {
    const pairs = Object.entries(values)
    pairs.sort(([a, x], [b, y]) =>
      daily ? a.localeCompare(b) : BigInt(x) > BigInt(y) ? -1 : BigInt(x) < BigInt(y) ? 1 : 0,
    )
    const max = pairs.reduce((v, [, x]) => (abs(BigInt(x)) > v ? abs(BigInt(x)) : v), 1n)
    return (
      <section>
        <h2>{title}</h2>
        <small>После возвратов{daily ? ' · дни с операциями' : ''}</small>
        {!pairs.length && <p>Нет расходов за период</p>}
        <div className="bars">
          {pairs.map(([label, x]) => (
            <button
              key={label}
              onClick={() =>
                show({
                  title: daily ? date(label) : label,
                  test: (t) => included(t) && (daily ? t.date : category(t)) === label,
                })
              }
            >
              <div className="spread">
                <span>{daily ? date(label) : label}</span>
                <b>{money(x)}</b>
              </div>
              <div className="track">
                <div
                  style={{
                    width: String((abs(BigInt(x)) * 100n) / max) + '%',
                    background: BigInt(x) < 0n ? '#E7A24D' : daily ? '#7494CF' : '#138673',
                  }}
                />
              </div>
            </button>
          ))}
        </div>
      </section>
    )
  }
  return (
    <>
      <div className="cards">
        {cards.map(([title, key, test, subtitle]) => (
          <button key={key} onClick={() => show({ title, test, metric: key })}>
            {title}
            <strong>{money(m[key], false)}</strong>
            <small>{subtitle} ↗</small>
          </button>
        ))}
      </div>
      <div className="two">
        {chart('Категории', data.categories)}
        {chart('Динамика по дням', data.daily, true)}
      </div>
      <section>
        <h2>Обороты выборки</h2>
        <div className="spread">
          <button onClick={() => show({ title: 'Все списания', test: (t) => BigInt(t.amount) < 0n })}>
            Списания · {money(m.debits)} ↗
          </button>
          <button onClick={() => show({ title: 'Все зачисления', test: (t) => BigInt(t.amount) > 0n })}>
            Зачисления · {money(m.credits)} ↗
          </button>
          <button onClick={() => show({ title: 'Покупки', test: purchase })}>
            Покупки · {money(m.gross_purchases)} ↗
          </button>
          <button
            onClick={() =>
              show({
                title: 'На разбор · списания',
                test: (t) => t.status === 'unresolved' && BigInt(t.amount) < 0n,
              })
            }
          >
            Неясные списания · {money(m.unresolved_outgoing)} ↗
          </button>
          <button
            onClick={() =>
              show({
                title: 'Расходы по подсказке импорта',
                test: (t) => t.origin === 'Подсказка импорта' && included(t),
              })
            }
          >
            По подсказке импорта · {money(m.by_hint)} ↗
          </button>
        </div>
      </section>
    </>
  )
}

function Detail({
  t,
  data,
  open,
  save,
  reload,
}: {
  t: Entry
  data: Report
  open: (id: number | null) => void
  save: (path: string, body?: unknown) => Promise<void>
  reload: () => Promise<void>
}) {
  const rows = data.rows
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  const [kind, setKind] = useState(t.kind)
  const [cat, setCat] = useState(t.category)
  const [once, setOnce] = useState(t.once)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function act(path: string, body?: unknown) {
    setBusy(true)
    try {
      await save(path, body)
      open(null)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }
  return (
    <dialog ref={ref} onCancel={() => open(null)} aria-label="Операция">
      <div className="spread">
        <b>Операция № {t.id}</b>
        <button onClick={() => open(null)}>Закрыть ×</button>
      </div>
      <h2>{t.merchant}</h2>
      {t.merchant !== t.description && <p>{t.description}</p>}
      <strong>{money(t.amount)}</strong>
      <p>
        {date(t.date)} {t.time} · {t.bank} · {t.account}
        {t.city && ' · ' + t.city}
      </p>
      <div className="notice">
        {explanation(t)}
        <br />
        {t.origin} · {statuses[t.status]}
        <br />
        {category(t)}
        {t.category_from && ' · ' + t.category_from}
      </div>
      {t.events.length > 0 && <p>События · {t.events.join(', ')}</p>}
      {t.sources.map(({ row: r, label, batch, check, reason }) => (
        <article key={batch + '-' + label + '-' + r.statement_id + '-' + r.row_no}>
          <b>
            {label} · стр. {r.page} · строка {r.row_no}
          </b>
          <p>
            Партия № {batch} · {statuses[check]} {reason}
          </p>
          <small>
            {r.raw_type} · {reveal(r.description, data.aliases)} · {r.bank_tx_id || 'без ID'}
            <br />
            {r.date_basis === 'booking' ? 'Проводка' : 'Операция'} {date(r.date)} {r.time} ·{' '}
            {money(r.amount_minor)}
            {r.posted_date && ' · проведено ' + date(r.posted_date)}
            {(r.merchant || r.category) &&
              ' · подсказка ' +
                [reveal(r.merchant || '', data.aliases), r.category].filter(Boolean).join(', ')}
          </small>
        </article>
      ))}
      <fieldset disabled={busy}>
        {(t.pair ? [t.pair] : t.candidates).map((id) => {
          const other = rows.find((o) => o.id === id)!
          return (
            <article key={id}>
              <b>
                {other.account === t.account
                  ? 'Отмена перевода'
                  : t.pair
                    ? 'Своя пара'
                    : 'Возможный свой перевод'}
              </b>
              <p>Встречные суммы. Проверьте владельца и назначение.</p>
              <button onClick={() => open(id)}>
                № {id} · {other.account} · {date(other.date)} {other.time} · {other.description} ·{' '}
                {money(other.amount)} ↗
              </button>
              <button
                className="primary"
                onClick={() => act(t.pair ? 'unpair/' + t.id : 'pair/' + t.id + '/' + id)}
              >
                {t.pair ? 'Разъединить' : 'Подтвердить пару'}
              </button>
            </article>
          )
        })}
        {!t.pair && (
          <article>
            <h2>Только эта операция</h2>
            <p>Сохранение подтверждает назначение. Чтобы оставить вопрос открытым, выберите «Уточнить».</p>
            <div className="two">
              <label>
                Назначение
                <select value={kind} onChange={(e) => setKind(e.target.value)}>
                  {Object.entries(kinds).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Категория
                <input list="known" maxLength={100} value={cat} onChange={(e) => setCat(e.target.value)} />
              </label>
            </div>
            <label>
              Пояснение
              <input value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} />
            </label>
            {kind === 'expense' && (
              <label>
                <input type="checkbox" checked={once} onChange={(e) => setOnce(e.target.checked)} />
                Разовая покупка
              </label>
            )}
            <button
              className="primary"
              onClick={() =>
                act('edit', { tx: t.id, kind, category: cat, once: kind === 'expense' && once, reason })
              }
            >
              Сохранить
            </button>
            {t.history.length > 0 && <button onClick={() => act('undo/' + t.id)}>Отменить решение</button>}
          </article>
        )}
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {!t.pair && (t.named || included(t)) && (
        <RuleForm
          item={target(t)}
          data={data}
          saved={async () => {
            await reload()
            open(null)
          }}
        />
      )}
      {t.history.length > 0 && (
        <details>
          <summary>История решений</summary>
          {t.history.map((h, i) => (
            <p key={i}>
              {h.at} UTC · {h.reason} · {kinds[h.value.kind]} · {h.value.category}{' '}
              {h.value.once && '· разовая'}
            </p>
          ))}
        </details>
      )}
    </dialog>
  )
}

const pages = ['Обзор', 'Операции', 'Продавцы', 'На разбор', 'Импорт'] as const
type Page = (typeof pages)[number]
const initial = { start: '', end: '', account: '', without_once: false, without_events: false }
function App() {
  const [data, setData] = useState<Report>()
  const [filters, setFilters] = useState(initial)
  const [page, setPage] = useState<Page>('Обзор')
  const [selection, setSelection] = useState<Selection>()
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('unresolved')
  const [id, open] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState(false)
  const [sort, setSort] = useState('date')
  const seq = useRef(0)
  async function load(f = filters) {
    const request = ++seq.current
    const result = await api<Report>('report', { ...f, start: f.start || null, end: f.end || null })
    if (request === seq.current) {
      setError('')
      setData(result)
      setFilters(f)
    }
  }
  useEffect(() => {
    load().catch((e) => setError(e.message))
  }, [])
  function filter(f: Partial<typeof filters>) {
    load({ ...filters, ...f }).catch((e) => setError(e.message))
  }
  function navigate(next: Page, sel?: Selection) {
    const review = next === 'На разбор'
    setSelection(sel)
    setPage(next)
    setKind('')
    setQuery('')
    setStatus(review ? 'unresolved' : '')
    setSort(review ? 'amount' : 'date')
    setNotice(false)
    window.scrollTo(0, 0)
  }
  if (!data) return <main>{error || 'Загружаем данные…'}</main>
  const accounts = Object.keys(data.coverage)
  const empty = !accounts.length
  const current = empty ? 'Импорт' : page
  const active = accounts.filter((a) => !filters.account || filters.account === a)
  const filtered = data.rows.filter((t) => t.selected && !t.excluded)
  const pending = filtered.filter((t) => t.status === 'unresolved').length
  const rows = filtered.filter(
    (t) =>
      (!selection || selection.test(t)) &&
      (!kind || kind === t.kind) &&
      (!status || status === t.status) &&
      [t.merchant, t.description, t.city, category(t), t.account, t.bank, ...t.events]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  )
  rows.sort((a, b) =>
    sort === 'amount'
      ? abs(BigInt(b.amount)) > abs(BigInt(a.amount))
        ? 1
        : abs(BigInt(b.amount)) === abs(BigInt(a.amount))
          ? 0
          : -1
      : (b.date + b.time).localeCompare(a.date + a.time),
  )
  const detail = data.rows.find((t) => t.id === id)
  const period = data.period.map((v) => (v ? date(v) : '')).join(' — ')
  return (
    <>
      <header>
        <div className="wrap">
          <h1>
            <span>₽</span> Мои расходы
          </h1>
          <nav>
            {pages.map((p) => (
              <button
                key={p}
                disabled={empty && p !== 'Импорт'}
                aria-current={current === p ? 'page' : undefined}
                onClick={() => navigate(p)}
              >
                {p}
                {p === 'На разбор' && !!pending && ' · ' + pending}
              </button>
            ))}
          </nav>
          {current !== 'Импорт' && <button onClick={() => download(rows)}>Экспорт CSV ↓</button>}
        </div>
      </header>
      <main>
        <datalist id="known">
          {data.known_categories.map((x) => (
            <option key={x}>{x}</option>
          ))}
        </datalist>
        {error && <p role="alert">{error}</p>}
        {notice && (
          <div className="notice spread">
            Партия сохранена<button onClick={() => navigate('На разбор')}>На разбор · {pending} →</button>
          </div>
        )}
        <div className="spread">
          <h2 className="title">{selection?.title || current}</h2>
          {selection && <button onClick={() => navigate('Обзор')}>← К обзору</button>}
        </div>
        {current === 'Импорт' ? (
          <Import
            data={data}
            reload={async (done) => {
              await load(initial)
              if (done === null) return
              navigate(done ? 'Обзор' : 'Импорт')
              setNotice(done)
            }}
          />
        ) : (
          <>
            <section className="filters">
              <div className="line">
                <label>
                  С
                  <input
                    type="date"
                    value={filters.start}
                    onChange={(e) => filter({ start: e.target.value })}
                  />
                </label>
                <label>
                  По
                  <input type="date" value={filters.end} onChange={(e) => filter({ end: e.target.value })} />
                </label>
                <label>
                  Счёт
                  <select value={filters.account} onChange={(e) => filter({ account: e.target.value })}>
                    <option value="">Все счета</option>
                    {accounts.map((a) => (
                      <option key={a}>{a}</option>
                    ))}
                  </select>
                </label>
                <button
                  onClick={() => {
                    filter(initial)
                    navigate(current)
                  }}
                >
                  Сбросить
                </button>
              </div>
              <div className="line">
                <label>
                  <input
                    type="checkbox"
                    checked={filters.without_once}
                    onChange={(e) => filter({ without_once: e.target.checked })}
                  />
                  Без разовых покупок
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={filters.without_events}
                    onChange={(e) => filter({ without_events: e.target.checked })}
                  />
                  Без событий
                </label>
              </div>
              <details>
                <summary>
                  {period} · {active.length} сч. ·{' '}
                  {active.some((a) => data.covered[a] !== data.days)
                    ? 'Неполное покрытие'
                    : 'Полное покрытие'}
                  {active.some((a) =>
                    data.coverage[a].some(
                      ([lo, hi, s]) => s === 'unverified' && lo <= data.period[1]! && hi >= data.period[0]!,
                    ),
                  ) && ' · есть непроверенные'}
                </summary>
                {active.map((a) => (
                  <p key={a}>
                    {a} · {data.covered[a]} из {data.days} дн.
                    <br />
                    {data.coverage[a]
                      .map(([x, y, s]) => date(x) + ' — ' + date(y) + ' · ' + statuses[s])
                      .join(' / ')}
                  </p>
                ))}
              </details>
            </section>
            {current === 'Обзор' ? (
              <>
                <details className="help">
                  <summary>Как считали</summary>
                  <p>
                    Покупки, комиссии и проценты за вычетом возвратов на дату зачисления. Переводы и неясные
                    платежи не включены. Если банк не назвал тип операции, действует подсказка импорта, её
                    вклад показан отдельно. В день — делим на все дни периода. Медиана — середина
                    упорядоченных покупок, при чётном количестве среднее двух центральных. Карточки округлены
                    до рубля. Выберите показатель, чтобы открыть строки.
                  </p>
                </details>
                {active.every((a) => data.covered[a] === 0) && !filtered.length ? (
                  <section>
                    <h2>Нет выписок за выбранный период</h2>
                    <p>Для расчёта расходов измените период или загрузите выписку.</p>
                  </section>
                ) : (
                  <Overview data={data} show={(item) => navigate('Операции', item)} />
                )}
              </>
            ) : current === 'Продавцы' ? (
              <Merchants
                data={data}
                rows={filtered}
                show={(title, test) => navigate('Операции', { title, test })}
                reload={() => load()}
              />
            ) : (
              <>
                {current === 'На разбор' && (
                  <Pairs
                    key={data.clear_pairs.map((p) => p.a).join() + data.period.join() + filters.account}
                    data={data}
                    rows={filtered}
                    open={open}
                    reload={() => load()}
                  />
                )}
                <section>
                  <div className="line">
                    <label>
                      Поиск
                      <input
                        placeholder="Описание, категория…"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                      />
                    </label>
                    <label>
                      Тип
                      <select value={kind} onChange={(e) => setKind(e.target.value)}>
                        <option value="">Все типы</option>
                        {Object.entries(kinds).map(([k, v]) => (
                          <option value={k} key={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Статус
                      <select value={status} onChange={(e) => setStatus(e.target.value)}>
                        <option value="">Все</option>
                        {['unresolved', 'confirmed', 'proposed'].map((s) => (
                          <option key={s} value={s}>
                            {statuses[s]}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Сначала
                      <select value={sort} onChange={(e) => setSort(e.target.value)}>
                        <option value="date">Новые</option>
                        <option value="amount">Крупные</option>
                      </select>
                    </label>
                  </div>
                  {(selection?.metric === 'per_day' || selection?.metric === 'median_purchase') && (
                    <p>
                      {selection.title} за период · {money(data.metrics[selection.metric])}
                    </p>
                  )}
                  <p>
                    Операций · {rows.length} · Вклад в расходы{' '}
                    {money(String(rows.reduce((sum, t) => sum + BigInt(t.net), 0n)))}
                  </p>
                  {rows.map((t) => (
                    <button key={t.id} className="row" onClick={() => open(t.id)}>
                      <span>
                        {date(t.date)}
                        <small>
                          {t.bank} · {t.account}
                        </small>
                      </span>
                      <span>
                        <b>{t.merchant}</b>
                        <small>
                          {t.merchant !== t.description && t.description + ' · '}
                          {category(t)} {t.once && '· разовая'}
                        </small>
                      </span>
                      <span>
                        {kinds[t.kind]}
                        <small>
                          {explanation(t)}
                          {t.candidates.length > 0 && ' · есть встречный перевод'}
                        </small>
                      </span>
                      <b className={BigInt(t.amount) > 0n ? 'positive' : ''}>
                        {BigInt(t.amount) > 0n && '+'}
                        {money(t.amount)} ↗
                      </b>
                    </button>
                  ))}
                  {!rows.length && <p>В этой выборке операций нет.</p>}
                </section>
              </>
            )}
          </>
        )}
        {detail && (
          <Detail
            key={id}
            t={detail}
            data={data}
            open={open}
            reload={() => load()}
            save={async (path, body) => {
              await api(path, body)
              await load()
            }}
          />
        )}
      </main>
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
