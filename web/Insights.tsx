import { useEffect, useRef, useState } from 'react'
import { ModelPicker, useModel } from './Extract'
import { Icon } from './Overview'
import { api, money, percent, plural, type Report, type Selection } from './shared'

type Part = string | number
type Fact = { label: string; text: string; rows: number[]; kind?: string }
type Run = {
  id: number
  scope: string
  status: string
  error: string
  created: string
  same: boolean
  model: string
  usage: { seconds?: number; input?: number; output?: number }
  result: {
    summary: Part[]
    // В первых разборах строк с числами ещё не было.
    items: { section: string; title: string; parts: Part[]; rows?: number[] }[]
    facts: Record<string, Fact>
    dropped: number
  } | null
}
type State = {
  headline: {
    days: number
    net: string
    usual: { net: string }
    all: { net: string }
    parts: { name: string; net: string; share: number | null; rows: number[] }[]
  } | null
  digest: string
  text: string
  last: Run | null
  ready: Run | null
  connected: Record<string, boolean>
}
// SQLite хранит время по Гринвичу.
const at = (created: string) =>
  new Date(created.replace(' ', 'T') + 'Z').toLocaleString('ru-RU', { dateStyle: 'long', timeStyle: 'short' })
const looks: Record<string, { icon: Parameters<typeof Icon>[0]['name']; color: string }> = {
  'Что изменилось': { icon: 'up', color: '#5f6cc4' },
  Привычки: { icon: 'clock', color: '#0c8976' },
  'Крупные траты': { icon: 'cart', color: '#c0762a' },
  'Где сэкономить': { icon: 'wallet', color: '#00745c' },
  'Доходы и кредиты': { icon: 'receipt', color: '#3f7f9a' },
  'Обратить внимание': { icon: 'info', color: '#b8556c' },
}
const shades: Record<string, string> = {
  'Крупные разовые покупки': '#7494cf',
  Поездки: '#e7a24d',
  'Обычные расходы': '#12806c',
}
const capital = (text: string) => text[0].toUpperCase() + text.slice(1)

// Полоски есть только у сумм одного вида, вид назначает сервер.
// Размер нужен лишь для рисования.
function chart(facts: Fact[]) {
  const names = facts.map((f) => f.label.split(' · '))
  const rest = names.map((n) => n.slice(1).join(' · '))
  const same = names.length > 1 && names.every((n) => n[0] === names[0][0])
  const alike = names.length > 1 && !same && rest.every((r) => r === rest[0])
  const kinds = facts.map((f) => f.kind)
  const count = (kind?: string) => kinds.filter((k) => k && k === kind).length
  const main = [...kinds].sort((a, b) => count(b) - count(a))[0]
  const size = (f: Fact) => Number(f.text.replace(/\D/g, '')) * (/^[−-]/.test(f.text) ? -1 : 1)
  const max = Math.max(1, ...facts.filter((_, i) => kinds[i] === main).map((f) => Math.abs(size(f))))
  return {
    caption: same ? names[0][0] : alike && rest[0] ? capital(rest[0]) : '',
    labels: names.map((n, i) => (same ? capital(rest[i] || 'всего') : alike ? n[0] : capital(n.join(' · ')))),
    bars: count(main) > 1 ? facts.map((f, i) => (kinds[i] === main ? (size(f) / max) * 100 : null)) : null,
    moves: main === 'изменение',
  }
}

export function Insights({
  data,
  filters,
  show,
}: {
  data: Report
  filters: { start: string; end: string }
  show: (item: Selection) => void
}) {
  const [state, setState] = useState<State>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [model, setModel] = useModel()
  const seq = useRef(0)
  const body = { ...filters, start: filters.start || null, end: filters.end || null }
  async function load() {
    const request = ++seq.current
    try {
      const next = await api<State>('insights/state', body)
      if (request === seq.current) setState(next)
    } catch (e) {
      setError((e as Error).message)
    }
  }
  useEffect(() => {
    setError('')
    load()
  }, [data])
  const running = state?.last?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = setInterval(load, 2000)
    return () => clearInterval(timer)
  }, [running, data])
  async function start() {
    setBusy(true)
    setError('')
    try {
      await api('insights/start', { filters: body, model, digest: state!.digest })
    } catch (e) {
      setError((e as Error).message)
    }
    await load()
    setBusy(false)
  }
  if (!state) return <section>{error ? <p role="alert">{error}</p> : <p>Считаем показатели…</p>}</section>
  const run = state.ready
  const facts = run?.result?.facts || {}
  function look(title: string, rows: number[]) {
    const ids = new Set(rows)
    const found = data.rows.filter((t) => ids.has(t.id)).map((t) => t.date)
    if (!found.length) return undefined
    found.sort()
    return () =>
      show({
        title,
        test: (t) => ids.has(t.id),
        range: [found[0], found[found.length - 1]],
        back: 'Инсайты',
      })
  }
  const write = (parts: Part[]) => parts.map((p) => (typeof p === 'string' ? p : facts[p].text)).join('')
  const order = Object.keys(looks)
  const items = [...(run?.result?.items || [])].sort(
    (a, b) => order.indexOf(a.section) - order.indexOf(b.section),
  )
  const table = (numbers: number[]) => {
    const list = numbers.map((n) => facts[n])
    const { caption, labels, bars, moves } = chart(list)
    return (
      <div className="facts">
        {caption && <small>{caption}</small>}
        {list.map((f, i) => {
          const go = look(f.label, f.rows)
          return (
            <button
              key={i}
              className={bars && bars[i] !== null ? 'bar' : ''}
              disabled={!go}
              title={go && 'Открыть операции'}
              onClick={go}
            >
              <span>{labels[i]}</span>
              {bars && bars[i] !== null && (
                <i className={moves ? 'moves' : ''}>
                  <i
                    className={bars[i]! < 0 ? 'less' : ''}
                    style={{ width: Math.abs(bars[i]!) / (moves ? 2 : 1) + '%' }}
                  />
                </i>
              )}
              <b>{f.text}</b>
            </button>
          )
        })}
      </div>
    )
  }
  const top = state.headline
  const hero = top && (
    <div className="hero">
      <div>
        <small>В среднем за 30 дней</small>
        <strong>{money(top.usual.net, false)}</strong>
        <p>
          {top.parts.length > 1 ? 'Обычные расходы без крупных разовых покупок и поездок' : 'После возвратов'}
        </p>
        {top.parts.length > 1 && (
          <div className="spread">
            <span>Со всеми тратами</span>
            <b>{money(top.all.net, false)}</b>
          </div>
        )}
      </div>
      <div>
        <div className="spread">
          <h2>Куда ушли деньги за {plural(top.days, 'день', 'дня', 'дней')}</h2>
          <b>{money(top.net, false)}</b>
        </div>
        <div className="stack" aria-hidden>
          {top.parts.map((p) => (
            <i key={p.name} style={{ flexGrow: p.share || 0, background: shades[p.name] }} />
          ))}
        </div>
        {top.parts.map((p) => (
          <button key={p.name} onClick={look(p.name, p.rows)}>
            <i style={{ background: shades[p.name] }} />
            <span>{p.name}</span>
            <b>{money(p.net, false)}</b>
            <small>{p.share !== null && percent(p.share)}</small>
          </button>
        ))}
      </div>
    </div>
  )
  const form = (
    <section className="ask">
      <h2>{run ? 'Обновить выводы' : 'Разбор расходов от ИИ'}</h2>
      <p>
        Приложение само считает показатели за выбранный период, а модель ищет в них главное и пишет выводы.
        Запрос уходит только по кнопке. Переключатели вверху действуют и здесь.
      </p>
      <ModelPicker model={model} set={setModel} connected={state.connected} />
      <details>
        <summary>Что уйдёт в модель</summary>
        <p>
          Только эти показатели, без выписок и описаний операций. Имена людей, в том числе заданные вами в
          правилах, заменены метками или псевдонимами из выписки. Названия поездок и ваши названия платежей
          не передаются.
        </p>
        <pre className="sent">{state.text || 'За этот период расходов нет'}</pre>
      </details>
      {error && <p role="alert">{error}</p>}
      {state.last?.status === 'failed' && <p role="alert">{state.last.error}</p>}
      <button
        className="primary"
        disabled={busy || running || !state.text || !state.connected[model]}
        onClick={start}
      >
        {running ? 'Модель пишет выводы…' : run ? 'Составить заново' : 'Составить выводы'}
      </button>
    </section>
  )
  if (!run?.result)
    return (
      <>
        {hero}
        {form}
      </>
    )
  return (
    <>
      {hero}
      {!run.same && (
        <p className="notice warn">
          Эти выводы составлены для другого набора данных: {run.scope}. Для текущего периода и операций
          обновите их внизу страницы.
        </p>
      )}
      {run.result.summary.length > 0 && (
        <section className="lead">
          <h2>Главное</h2>
          <p>{write(run.result.summary)}</p>
        </section>
      )}
      <div className="insights">
        {items.map((item) => (
          <section key={item.section + item.title}>
            <small style={{ color: looks[item.section].color }}>
              <Icon name={looks[item.section].icon} />
              {item.section}
            </small>
            <h2>{item.title}</h2>
            <p>{write(item.parts)}</p>
            {table(item.rows || [...new Set(item.parts.filter((p) => typeof p === 'number'))])}
          </section>
        ))}
      </div>
      <p className="footnote">
        {run.scope}. {run.model}, {at(run.created)}, {run.usage.seconds} с, токенов{' '}
        {run.usage.input?.toLocaleString('ru-RU')} на входе и {run.usage.output?.toLocaleString('ru-RU')} на
        выходе. Числа посчитало приложение, нажмите на число, чтобы увидеть операции. Формулировки и
        предположения принадлежат модели.
        {run.result.dropped > 0 &&
          ' ' +
            plural(run.result.dropped, 'вывод отброшен', 'вывода отброшено', 'выводов отброшено') +
            ', потому что числа в них не из расчётов.'}
      </p>
      {form}
    </>
  )
}
