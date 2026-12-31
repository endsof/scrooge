import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Import } from './Import'
import { Icon, Overview, Segments } from './Overview'
import { Insights } from './Insights'
import { Merchants, RuleForm, target } from './Merchants'
import { Pairs } from './Pairs'
import { Period } from './Period'
import { Banner, dates, TripForm, TripPage } from './Trips'
import {
  abs,
  api,
  category,
  date,
  day,
  download,
  explanation,
  included,
  kinds,
  matched,
  money,
  month,
  place,
  plural,
  range,
  reveal,
  statuses,
  type Report,
  type Entry,
  type Selection,
} from './shared'
import './style.css'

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
  const like = rows.find((o) => o.id === t.like)
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  const [kind, setKind] = useState(t.kind)
  const [cat, setCat] = useState(t.category)
  const [name, setName] = useState(t.merchant)
  const given = t.renamed_from || t.merchant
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
      {like && (
        <article>
          <b>Похоже на рассрочку</b>
          <p>
            Та же сумма ушла с этого счёта примерно за месяц до или после. Если это не она, смените
            назначение.
          </p>
          <button onClick={() => open(like.id)}>
            № {like.id} · {date(like.date)} · {like.description} · {money(like.amount)} ↗
          </button>
        </article>
      )}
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
              <p>
                {matched(t)
                  ? 'Приложение свело эти операции само. Если это разные платежи, разъедините их, и вместе они больше не окажутся.'
                  : 'Встречные суммы. Проверьте владельца и назначение.'}
              </p>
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
            <label>
              Название платежа
              <input
                value={name}
                maxLength={100}
                placeholder={given}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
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
            {kind === 'loan_payment' && (
              <p>
                Такие же переводы с этого счёта в соседние месяцы приложение тоже отметит. Отмена решения
                вернёт их на разбор.
              </p>
            )}
            {kind === 'expense' && (
              <label>
                <input type="checkbox" checked={once} onChange={(e) => setOnce(e.target.checked)} />
                Разовая покупка
              </label>
            )}
            <button
              className="primary"
              onClick={() =>
                act('edit', {
                  tx: t.id,
                  kind,
                  category: cat,
                  // Пустое или прежнее название возвращает то, что дали выписка и правила.
                  name: name.trim() === given ? '' : name.trim(),
                  once: kind === 'expense' && once,
                  reason,
                })
              }
            >
              Сохранить
            </button>
            {t.decision && <button onClick={() => act('undo/' + t.id)}>Отменить решение</button>}
          </article>
        )}
      </fieldset>
      {included(t) && data.trips.length > 0 && (
        <article>
          <h2>Поездка</h2>
          {data.trips.map((trip) => (
            <label key={trip.id}>
              <input
                type="checkbox"
                disabled={busy}
                checked={t.trips.includes(trip.id)}
                onChange={(e) => act('trip/mark', { trip: trip.id, tx: t.id, member: e.target.checked })}
              />
              {trip.name} · {dates(trip)}
            </label>
          ))}
        </article>
      )}
      {error && <p role="alert">{error}</p>}
      {!t.pair && !t.renamed_from && (t.named || included(t)) && (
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
              {h.at} UTC · {h.reason} · {h.value.name && '«' + h.value.name + '» · '}
              {kinds[h.value.kind]} · {h.value.category} {h.value.once && '· разовая'}
            </p>
          ))}
        </details>
      )}
    </dialog>
  )
}

function Help({ close }: { close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog ref={ref} onCancel={close} aria-label="Как считали расходы">
      <div className="spread">
        <h2>Как считали расходы</h2>
        <button aria-label="Закрыть" onClick={close}>
          ×
        </button>
      </div>
      <h3>Расходы</h3>
      <p>
        Покупки, комиссии и проценты за вычетом возвратов на дату зачисления. Переводы и неясные платежи не
        включены. Если банк не назвал тип операции, действует подсказка импорта, её вклад показан отдельно.
      </p>
      <h3>Средние</h3>
      <p>
        В день — делим на все дни периода. Медиана — середина упорядоченных покупок, при чётном количестве
        среднее двух центральных.
      </p>
      <h3>Периоды</h3>
      <p>
        Недели считаем от первого дня периода. Незаконченный месяц сравниваем с теми же числами предыдущего.
        Блоки с пометкой «За все месяцы» не зависят от выбранных дат, счёт и исключения в них учтены.
      </p>
      <h3>Крупные разовые покупки</h3>
      <p>
        Не меньше десяти медианных чеков, и у этого продавца такая покупка одна. Ещё сюда входят покупки,
        отмеченные вами как разовые.
      </p>
      <h3>Точность</h3>
      <p>Обзор округлён до рубля. Нажмите на сумму, чтобы открыть строки.</p>
    </dialog>
  )
}

const pages = ['Обзор', 'Операции', 'Продавцы', 'Поездки', 'Инсайты', 'На разбор', 'Импорт'] as const
type Page = (typeof pages)[number]
const titles: Record<Page, string> = {
  Обзор: 'Анализ расходов',
  Операции: 'Все операции',
  Продавцы: 'Продавцы',
  Поездки: 'Поездки',
  Инсайты: 'Инсайты',
  'На разбор': 'Разбор операций',
  Импорт: 'Импорт выписок',
}
const initial = { start: '', end: '', account: '', without: [] as number[], without_trips: [] as number[] }
function App() {
  const [data, setData] = useState<Report>()
  const [filters, setFilters] = useState(initial)
  const [page, setPage] = useState<Page>('Обзор')
  const [selection, setSelection] = useState<Selection>()
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [id, open] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState(false)
  const [sort, setSort] = useState('date')
  const [custom, setCustom] = useState(false)
  const [picking, setPicking] = useState(false)
  const [help, setHelp] = useState(false)
  const [tripId, setTripId] = useState<number>()
  const [form, setForm] = useState(false)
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
  async function save(path: string, body?: unknown) {
    await api(path, body)
    await load()
  }
  function filter(f: Partial<typeof filters>) {
    load({ ...filters, ...f }).catch((e) => setError(e.message))
  }
  const toggle = (list: number[], id: number) =>
    list.includes(id) ? list.filter((x) => x !== id) : [...list, id]
  const exclude = (id: number) => filter({ without: toggle(filters.without, id) })
  function navigate(next: Page, sel?: Selection) {
    const review = next === 'На разбор'
    setSelection(sel)
    setTripId(undefined)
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
  const chosen = data.rows.filter((t) => t.selected && !t.excluded)
  const pending = chosen.filter((t) => t.status === 'unresolved').length
  const own = selection?.range
  // Исключённые покупки видны всегда, чтобы их можно было вернуть из любого периода.
  const switches = [...new Set([...data.oneoffs, ...filters.without])]
    .map((id) => ({ ...data.rows.find((t) => t.id === id)!, off: filters.without.includes(id) }))
    .filter((t) => t.id && (t.off || t.selected))
  // Поездку показываем в обзоре, если в выбранном периоде есть её платежи или она исключена.
  const journeys = data.trips.filter(
    (trip) =>
      filters.without_trips.includes(trip.id) ||
      data.rows.some((t) => t.selected && t.trips.includes(trip.id)),
  )
  const trip = current === 'Поездки' ? data.trips.find((x) => x.id === tripId) : undefined
  const visit = (id: number) => {
    navigate('Поездки')
    setTripId(id)
  }
  const called = (id: number) => data.trips.find((x) => x.id === id)?.name || ''
  const filtered = own
    ? data.rows.filter(
        (t) =>
          !t.excluded &&
          (!filters.account || t.account === filters.account) &&
          t.date >= own[0] &&
          t.date <= own[1],
      )
    : chosen
  const rows = filtered.filter(
    (t) =>
      (!selection || selection.test(t)) &&
      (!kind || kind === t.kind) &&
      (!status || status === t.status) &&
      [t.merchant, t.description, t.city, category(t), t.account, t.bank, ...t.trips.map(called)]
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
  const years = new Set(data.months.map((m) => m.start.slice(0, 4))).size
  const [from, to] = own || data.period
  const covered = (a: string) => data.coverage[a].reduce((max, [, end]) => (end > max ? end : max), '')
  // Импорт и поездки не зависят от выбранных дат и счёта.
  const whole = current === 'Импорт' || current === 'Поездки'
  // Счета, выписки которых кончаются раньше периода.
  const early = active.filter((a) => to && covered(a) && covered(a) < to)
  const at = data.months.find((m) => m.start === filters.start && m.end === filters.end)
  const span = custom ? 'dates' : at ? at.start : filters.start || filters.end ? 'dates' : 'all'
  return (
    <>
      <header>
        <div className="wrap spread">
          <div className="brand">
            <span>
              <Icon name="logo" bold />
            </span>
            Мои расходы
          </div>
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
          <div className="spread">
            <button aria-label="Как считали" onClick={() => setHelp(true)}>
              <Icon name="info" />
              <span className="label">Как считали</span>
            </button>
            <button
              className="solid"
              disabled={current === 'Импорт' || (current === 'Поездки' && !trip)}
              onClick={() => download(trip ? data.rows.filter((t) => t.trips.includes(trip.id)) : rows)}
            >
              <Icon name="download" />
              Экспорт
            </button>
          </div>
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
        <div className="spread title">
          <div>
            <h1>{trip?.name || selection?.title || titles[current]}</h1>
            {trip && (
              <div className="sub">
                {dates(trip)} {trip.end.slice(0, 4)}
                {(trip.start.slice(11) !== '00:00' || trip.end.slice(11) !== '23:59') &&
                  ' · с ' + trip.start.slice(11) + ' до ' + trip.end.slice(11)}{' '}
                · {plural(trip.days, 'день', 'дня', 'дней')} · Все счета
              </div>
            )}
            {!whole && (
              <div className="sub">
                {from && to && range(from, to) + ' ' + to.slice(0, 4) + ' · '}
                {!own && plural(data.days, 'день', 'дня', 'дней') + ' · '}
                {plural((own ? filtered : chosen).length, 'операция', 'операции', 'операций')}
                <details>
                  <summary>
                    {active.some((a) => data.covered[a] !== data.days)
                      ? 'Неполное покрытие'
                      : 'Полное покрытие'}
                    {early.length > 0 &&
                      early.length < 3 &&
                      ' · ' + early.map((a) => a + ' по ' + day(covered(a))).join(', ')}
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
              </div>
            )}
          </div>
          {current === 'Поездки' && (
            <div className="filters">
              {trip && <button onClick={() => setTripId(undefined)}>← Все поездки</button>}
              <button className={trip ? '' : 'solid'} onClick={() => setForm(true)}>
                {trip ? 'Изменить' : 'Создать поездку'}
              </button>
            </div>
          )}
          {!whole && (
            <div className="filters">
              {selection && (
                <button onClick={() => navigate(selection.back || 'Обзор')}>
                  {selection.back ? '← К инсайтам' : '← К обзору'}
                </button>
              )}
              {!own && (
                <Segments
                  label="Период"
                  value={span}
                  options={[
                    ['all', 'Весь период'],
                    ...data.months
                      .slice(-6)
                      .map((m): [string, string] => [m.start, month(m.start, data.months)]),
                    ['dates', 'Даты'],
                  ]}
                  set={(value) => {
                    setCustom(value === 'dates')
                    setPicking(value === 'dates')
                    if (value === 'dates') return
                    const m = data.months.find((x) => x.start === value)
                    filter({ start: m?.start || '', end: m?.end || '' })
                  }}
                />
              )}
              {span === 'dates' && !own && (
                <Period
                  label="Период"
                  value={[from || '', to || '']}
                  set={([start, end]) => filter({ start, end })}
                  open={picking}
                  toggle={setPicking}
                  last={active.map(covered).sort().at(-1)}
                />
              )}
              <select
                aria-label="Счёт"
                value={filters.account}
                onChange={(e) => filter({ account: e.target.value })}
              >
                <option value="">Все счета</option>
                {accounts.map((a) => (
                  <option key={a}>{a}</option>
                ))}
              </select>
              <button
                onClick={() => {
                  setCustom(false)
                  filter(initial)
                  navigate(current)
                }}
              >
                Сбросить
              </button>
            </div>
          )}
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
        ) : trip ? (
          <TripPage
            key={trip.id}
            trip={trip}
            data={data}
            open={open}
            mark={(tx, member) =>
              save('trip/mark', { trip: trip.id, tx, member }).catch((e) => setError(e.message))
            }
          />
        ) : current === 'Поездки' ? (
          data.trips.length ? (
            data.trips.map((t) => <Banner key={t.id} trip={t} show={() => visit(t.id)} />)
          ) : (
            <section>
              <h2>Поездок пока нет</h2>
              <p>
                Укажите название, начало и конец. Все расходы за это время соберутся в одну сумму, а в обзоре
                появится переключатель, чтобы посмотреть траты без поездки.
              </p>
            </section>
          )
        ) : (
          <>
            {(switches.length > 0 || journeys.length > 0) && (
              <div className="switches">
                {journeys.map((t) => (
                  <label key={'trip' + t.id} title={dates(t)}>
                    <input
                      type="checkbox"
                      checked={filters.without_trips.includes(t.id)}
                      onChange={() => filter({ without_trips: toggle(filters.without_trips, t.id) })}
                    />
                    Без поездки «{t.name}» · {money(t.metrics.net_expenses, false)}
                  </label>
                ))}
                {switches.map((t) => (
                  <label key={t.id} title={date(t.date)}>
                    <input type="checkbox" checked={t.off} onChange={() => exclude(t.id)} />
                    Без «{t.merchant.length > 30 ? t.merchant.slice(0, 29).trim() + '…' : t.merchant}» ·{' '}
                    {money(t.net, false)}
                  </label>
                ))}
              </div>
            )}
            {current === 'Обзор' ? (
              <>
                {active.every((a) => data.covered[a] === 0) && !filtered.length ? (
                  <section>
                    <h2>Нет выписок за выбранный период</h2>
                    <p>Для расчёта расходов измените период или загрузите выписку.</p>
                  </section>
                ) : (
                  <Overview
                    data={data}
                    show={(item) => navigate('Операции', item)}
                    open={open}
                    go={navigate}
                    exclude={exclude}
                    banner={journeys.map((t) => (
                      <Banner key={t.id} trip={t} show={() => visit(t.id)} />
                    ))}
                  />
                )}
              </>
            ) : current === 'Инсайты' ? (
              <Insights data={data} filters={filters} show={(item) => navigate('Операции', item)} />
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
                    show={(title, test) => navigate('Операции', { title, test })}
                    reload={() => load()}
                  />
                )}
                <section>
                  <div className="controls">
                    <input
                      aria-label="Поиск"
                      placeholder="Поиск по названию, категории или счёту"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                    <select aria-label="Тип" value={kind} onChange={(e) => setKind(e.target.value)}>
                      <option value="">Все типы</option>
                      {Object.entries(kinds).map(([k, v]) => (
                        <option value={k} key={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                    <select aria-label="Статус" value={status} onChange={(e) => setStatus(e.target.value)}>
                      <option value="">Любой статус</option>
                      {['unresolved', 'confirmed', 'proposed'].map((s) => (
                        <option key={s} value={s}>
                          {statuses[s]}
                        </option>
                      ))}
                    </select>
                    <select aria-label="Порядок" value={sort} onChange={(e) => setSort(e.target.value)}>
                      <option value="date">Сначала новые</option>
                      <option value="amount">Сначала крупные</option>
                    </select>
                  </div>
                  {(selection?.metric === 'per_day' || selection?.metric === 'median_purchase') && (
                    <p>
                      {selection.title} за период · {money(data.metrics[selection.metric])}
                    </p>
                  )}
                  <p className="notice">
                    Операций · {rows.length} · Вклад в расходы{' '}
                    {money(String(rows.reduce((sum, t) => sum + BigInt(t.net), 0n)))}
                  </p>
                  {rows.map((t) => (
                    <button key={t.id} className="row" onClick={() => open(t.id)}>
                      <span>
                        {day(t.date)} {years > 1 && t.date.slice(0, 4)}
                        <small>{t.time.slice(0, 5)}</small>
                      </span>
                      <span>
                        <b>{t.merchant}</b>
                        <small>
                          {place(t)}
                          {t.merchant !== t.description && ' · ' + t.description}
                        </small>
                      </span>
                      <span>
                        {category(t)} {t.once && '· разовая'}
                        <small>
                          {explanation(t)}
                          {t.candidates.length > 0 && ' · есть встречный перевод'}
                        </small>
                      </span>
                      <span>
                        <b className={BigInt(t.amount) > 0n ? 'positive' : ''}>
                          {BigInt(t.amount) > 0n && '+'}
                          {money(t.amount)}
                        </b>
                        <small>{kinds[t.kind]}</small>
                      </span>
                    </button>
                  ))}
                  {!rows.length && <p>В этой выборке операций нет.</p>}
                </section>
              </>
            )}
          </>
        )}
        {form && (
          <TripForm
            trip={trip}
            close={() => setForm(false)}
            saved={async (saved) => {
              await load({ ...filters, without_trips: saved ? filters.without_trips : [] })
              setForm(false)
              setTripId(saved)
            }}
          />
        )}
        {help && <Help close={() => setHelp(false)} />}
        {detail && <Detail key={id} t={detail} data={data} open={open} reload={() => load()} save={save} />}
      </main>
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
