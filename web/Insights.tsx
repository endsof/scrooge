import { useEffect, useRef, useState } from 'react'
import { ModelPicker, useModel } from './Extract'
import { Icon } from './Overview'
import { api, plural, type Report, type Selection } from './shared'

type Part = string | number
type Fact = { label: string; text: string; rows: number[] }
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
    items: { section: string; title: string; parts: Part[] }[]
    facts: Record<string, Fact>
    dropped: number
  } | null
}
type State = {
  digest: string
  text: string
  last: Run | null
  ready: Run | null
  connected: Record<string, boolean>
}
// SQLite хранит время по Гринвичу.
const at = (created: string) =>
  new Date(created.replace(' ', 'T') + 'Z').toLocaleString('ru-RU', { dateStyle: 'long', timeStyle: 'short' })
const icons: Record<string, Parameters<typeof Icon>[0]['name']> = {
  'Что изменилось': 'up',
  Привычки: 'clock',
  'Крупные траты': 'cart',
  'Где сэкономить': 'wallet',
  'Доходы и кредиты': 'receipt',
  'Обратить внимание': 'info',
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
  const write = (parts: Part[]) =>
    parts.map((p, i) => {
      if (typeof p === 'string') return p
      const fact = facts[p]
      const ids = new Set(fact.rows)
      const found = data.rows.filter((t) => ids.has(t.id)).map((t) => t.date)
      if (!found.length)
        return (
          <b key={i} title={fact.label}>
            {fact.text}
          </b>
        )
      found.sort()
      return (
        <button
          key={i}
          className="link"
          title={fact.label + ' · открыть операции'}
          onClick={() =>
            show({
              title: fact.label,
              test: (t) => ids.has(t.id),
              range: [found[0], found[found.length - 1]],
              back: 'Инсайты',
            })
          }
        >
          {fact.text}
        </button>
      )
    })
  const sections = [...new Set(run?.result?.items.map((i) => i.section))].sort(
    (a, b) => Object.keys(icons).indexOf(a) - Object.keys(icons).indexOf(b),
  )
  const form = (
    <section>
      <h2>{run ? 'Обновить выводы' : 'Разбор расходов от ИИ'}</h2>
      <p>
        Приложение само считает показатели за выбранный период, а модель ищет в них главное и пишет выводы.
        Запрос уходит только по кнопке. Переключатели вверху действуют и здесь.
      </p>
      <ModelPicker model={model} set={setModel} connected={state.connected} />
      <details>
        <summary>Что уйдёт в модель</summary>
        <p>
          Только эти показатели, без выписок и описаний операций. Имена людей заменены метками, названия
          поездок и ваши названия платежей не передаются.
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
  if (!run?.result) return form
  return (
    <>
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
        {sections.map((name) => (
          <section key={name}>
            <h2>
              <Icon name={icons[name]} />
              {name}
            </h2>
            {run
              .result!.items.filter((i) => i.section === name)
              .map((item) => (
                <div key={item.title}>
                  <h3>{item.title}</h3>
                  <p>{write(item.parts)}</p>
                </div>
              ))}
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
