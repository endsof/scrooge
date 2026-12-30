import { useEffect, useRef, useState } from 'react'
import { api, category, date, included, kinds, money, type Entry, type Report, type Rule } from './shared'

type State = { merchant: string; category: string; kind: string }
type Plan = {
  changes: {
    id: number
    date: string
    account: string
    description: string
    amount: string
    before: State
    after: State
  }[]
  kept: number
  delta: string
  token: string
}
export type Target = { key: string; name: string; category: string; named: boolean }
export const target = (t: Entry): Target => ({
  key: t.merchant_key,
  name: t.merchant,
  category: t.category_from === 'Владелец' ? '' : t.category,
  named: t.named,
})

export function RuleForm({ item, data, saved }: { item: Target; data: Report; saved: () => Promise<void> }) {
  const rule = data.rules.find((r) => r.merchant_key === item.key)
  const [name, setName] = useState(item.name)
  const [cat, setCat] = useState(rule?.category || item.category)
  const [kind, setKind] = useState(rule?.kind || '')
  const [plan, setPlan] = useState<{ body: object; result: Plan }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }
  const preview = (body: object) =>
    run(async () => setPlan({ body, result: await api<Plan>('rule/preview', body) }))
  const describe = (s: State) => [s.merchant, s.category || 'Без категории', kinds[s.kind]].join(' · ')
  return (
    <article>
      <h2>Все операции «{item.name}»</h2>
      {plan ? (
        <>
          <p>
            Изменится операций · {plan.result.changes.length}. Расходы за всё время ·{' '}
            {BigInt(plan.result.delta) > 0n && '+'}
            {money(plan.result.delta)}
            {plan.result.kept > 0 && '. Ручные решения сохранятся · ' + plan.result.kept}
          </p>
          <div className="bars">
            {plan.result.changes.map((c) => (
              <article key={c.id}>
                <b>
                  {date(c.date)} · {c.description} · {money(c.amount)}
                </b>
                <small>
                  Было — {describe(c.before)}
                  <br />
                  Станет — {describe(c.after)}
                </small>
              </article>
            ))}
          </div>
          <fieldset disabled={busy}>
            <button
              className="primary"
              onClick={() =>
                run(async () => {
                  await api('rule/save', { ...plan.body, token: plan.result.token })
                  await saved()
                })
              }
            >
              {'remove' in plan.body ? 'Удалить правило' : 'Сохранить правило'}
            </button>
            <button onClick={() => setPlan(undefined)}>Назад</button>
          </fieldset>
        </>
      ) : (
        <fieldset disabled={busy}>
          <p>Правило действует на прошлые и новые операции. Ручные решения важнее правила.</p>
          <div className="two">
            <label>
              Название продавца
              <input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />
            </label>
            <label>
              Категория продавца
              <input list="known" value={cat} maxLength={100} onChange={(e) => setCat(e.target.value)} />
            </label>
          </div>
          {item.named && (
            <label>
              Назначение для всех операций
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                <option value="">Не менять</option>
                {Object.entries(kinds)
                  .filter(([k]) => k !== 'unknown')
                  .map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
              </select>
            </label>
          )}
          <button
            className="primary"
            onClick={() =>
              preview({
                merchant_key: item.key,
                merchant: name.trim() !== item.name ? name.trim() : rule?.merchant || '',
                category: cat,
                kind,
              })
            }
          >
            Показать изменения
          </button>
          {rule && (
            <button onClick={() => preview({ merchant_key: item.key, remove: true })}>
              Удалить правило…
            </button>
          )}
        </fieldset>
      )}
      {error && <p role="alert">{error}</p>}
    </article>
  )
}

const about = (r: Rule) =>
  [r.merchant && 'название «' + r.merchant + '»', r.category, r.kind && kinds[r.kind]]
    .filter(Boolean)
    .join(' · ')

export function Merchants({
  data,
  rows,
  show,
  reload,
}: {
  data: Report
  rows: Entry[]
  show: (title: string, test: (t: Entry) => boolean) => void
  reload: () => Promise<void>
}) {
  const [view, setView] = useState('')
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<Target>()
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (open) ref.current?.showModal()
  }, [open])
  const groups = new Map<string, { rows: Entry[]; sum: bigint; categories: Set<string> }>()
  for (const t of rows.filter(included)) {
    const g = groups.get(t.merchant_key) || { rows: [], sum: 0n, categories: new Set<string>() }
    g.rows.push(t)
    g.sum += BigInt(t.net)
    g.categories.add(category(t))
    groups.set(t.merchant_key, g)
  }
  // Правило могло сработать по прежнему названию, до переименования.
  const ruled = (g: { rows: Entry[] }) => g.rows.some((t) => t.rule_keys.length > 0)
  const list = [...groups]
    .filter(
      ([, g]) =>
        (view !== 'empty' || g.rows.some((t) => !t.category)) &&
        (view !== 'free' || !ruled(g)) &&
        g.rows[0].merchant.toLowerCase().includes(query.trim().toLowerCase()),
    )
    .sort(([, a], [, b]) => (b.sum > a.sum ? 1 : b.sum < a.sum ? -1 : 0))
  return (
    <>
      <section>
        <p>
          Суммы после возвратов за выбранный период. Выберите продавца, чтобы задать название и категорию для
          всех его операций.
        </p>
        <div className="line">
          <label>
            Найти продавца
            <input value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          <label>
            Показать
            <select value={view} onChange={(e) => setView(e.target.value)}>
              <option value="">Всех</option>
              <option value="empty">Без категории</option>
              <option value="free">Без правила</option>
            </select>
          </label>
        </div>
        <p>Продавцов · {list.length}</p>
        {list.map(([key, g]) => {
          const same = g.categories.size === 1
          // Названное вручную не меняется правилами, поэтому открываем сами операции.
          const ruleable = g.rows.find((t) => !t.renamed_from)
          return (
            <button
              key={key}
              className="row flat"
              onClick={() =>
                ruleable
                  ? setOpen({ ...target(ruleable), named: g.rows.some((t) => t.named) })
                  : show(g.rows[0].merchant, (t) => t.merchant_key === key)
              }
            >
              <span>
                <b>{g.rows[0].merchant}</b>
                <small>Операций · {g.rows.length}</small>
              </span>
              <span>{same ? [...g.categories][0] : 'Разные · ' + [...g.categories].join(', ')}</span>
              <small>
                {!ruleable
                  ? 'Названо вручную'
                  : ruled(g)
                    ? 'Есть правило'
                    : ruleable.category_from || 'Нужна категория'}
              </small>
              <b>{money(String(g.sum))}</b>
            </button>
          )
        })}
      </section>
      <section>
        <h2>Правила · {data.rules.length}</h2>
        {!data.rules.length && <p>Здесь появятся сохранённые правила.</p>}
        {data.rules.map((r) => (
          <button
            key={r.id}
            className="row flat"
            onClick={() =>
              setOpen({ key: r.merchant_key, name: r.merchant || r.title, category: '', named: true })
            }
          >
            <span>
              <b>{r.title}</b>
            </span>
            <span>{about(r)}</span>
            <small>с {date(r.created.slice(0, 10))}</small>
            <b>Изменить</b>
          </button>
        ))}
      </section>
      {open && (
        <dialog ref={ref} onCancel={() => setOpen(undefined)} aria-label="Продавец">
          <div className="spread">
            <button onClick={() => show(open.name, (t) => t.merchant_key === open.key)}>Операции ↗</button>
            <button onClick={() => setOpen(undefined)}>Закрыть ×</button>
          </div>
          <RuleForm
            key={open.key}
            item={open}
            data={data}
            saved={async () => {
              await reload()
              setOpen(undefined)
            }}
          />
        </dialog>
      )}
    </>
  )
}
