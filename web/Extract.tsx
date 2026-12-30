import { useEffect, useRef, useState } from 'react'
import { api, date } from './shared'

type Part = {
  key: string
  bank: string
  start: string
  end: string
  count: number
  account: string
  suggested: string
  notes: string[]
}
type Job = {
  id: number
  label: string
  status: string
  progress: string
  error: string
  model: string
  usage: { seconds?: number; input?: number; output?: number }
  parts: Part[]
}
type State = { jobs: Job[]; accounts: string[]; connected: Record<string, boolean> }
const models: Record<string, { name: string; where: string; command: string }> = {
  codex: {
    name: 'Codex',
    where: 'в OpenAI через вашу учётную запись',
    command: 'docker compose exec codex codex login --device-auth',
  },
  deepseek: {
    name: 'DeepSeek Flash',
    where: 'в DeepSeek по вашему ключу API',
    command: 'docker compose exec codex python service.py key',
  },
}
// Выбор общий для импорта и инсайтов.
export function useModel() {
  const [picked, setPicked] = useState(localStorage.getItem('model') || '')
  const set = (id: string) => {
    localStorage.setItem('model', id)
    setPicked(id)
  }
  return [models[picked] ? picked : 'codex', set] as const
}
export function ModelPicker({
  model,
  set,
  connected,
}: {
  model: string
  set: (id: string) => void
  connected?: Record<string, boolean>
}) {
  return (
    <>
      <div className="checks" role="radiogroup" aria-label="Модель">
        {Object.entries(models).map(([id, m]) => (
          <label key={id}>
            <input type="radio" name="model" checked={model === id} onChange={() => set(id)} />
            {m.name}
          </label>
        ))}
      </div>
      {connected && !connected[model] && (
        <div className="notice">
          <b>{models[model].name} не подключён.</b> Выполните один раз в папке проекта и обновите страницу
          <pre>{models[model].command}</pre>
        </div>
      )}
    </>
  )
}
export type Choice = { jobs: number[]; accounts: Record<string, string> }
type Files = { transactions: string; statements: string }

export function Extract({
  version,
  busy,
  check,
}: {
  version: number
  busy: boolean
  check: (files: Files, choice: Choice) => Promise<void>
}) {
  const [state, setState] = useState<State>()
  const [names, setNames] = useState<Record<string, string>>({})
  const [sending, setSending] = useState(false)
  const [model, setModel] = useModel()
  const connected = !!state?.connected[model]
  const [errors, setErrors] = useState<string[]>([])
  const shown = useRef('')
  const load = () =>
    api<State>('extract/state')
      .then(setState)
      .catch((e) => setErrors([e.message]))
  useEffect(() => {
    load()
  }, [version])
  const jobs = state?.jobs || []
  const running = jobs.some((j) => j.status === 'running')
  useEffect(() => {
    if (!running) return
    const timer = setInterval(load, 2000)
    return () => clearInterval(timer)
  }, [running])
  const ready = jobs.filter((j) => j.status === 'ready')
  const parts = ready.flatMap((j) => j.parts)
  const account = (p: Part) => names[p.key] ?? (p.account || p.suggested)
  async function start() {
    const choice = {
      jobs: ready.map((j) => j.id),
      accounts: Object.fromEntries(parts.map((p) => [p.key, account(p)])),
    }
    try {
      await check(await api<Files>('extract/build', choice), choice)
    } catch (e) {
      setErrors([(e as Error).message])
    }
  }
  // Если все счета уже известны, сверка открывается без лишнего нажатия.
  const known = parts.length > 0 && parts.every((p) => p.account)
  const batch = ready.map((j) => j.id).join()
  useEffect(() => {
    if (running || sending || !known || shown.current === batch) return
    shown.current = batch
    start()
  }, [running, sending, known, batch])
  async function send(files: FileList) {
    setSending(true)
    const failed: string[] = []
    for (const file of files) {
      try {
        const response = await fetch(
          '/api/extract/upload?model=' + model + '&name=' + encodeURIComponent(file.name),
          {
            method: 'POST',
            headers: { 'X-Fin': '1', 'Content-Type': 'application/pdf' },
            body: file,
          },
        )
        if (!response.ok) throw Error((await response.json()).detail || 'Ошибка загрузки')
      } catch (e) {
        failed.push(file.name + ' — ' + (e as Error).message)
      }
    }
    setErrors(failed)
    await load()
    setSending(false)
  }
  return (
    <section>
      <h2>Выписки PDF</h2>
      <p>
        Выберите одну или несколько выписок, {models[model].name} разберёт их сам. Текст уходит{' '}
        {models[model].where}. Имена, телефоны, номера счетов и карт перед этим заменяются метками. Сам PDF не
        сохраняется.
      </p>
      <ModelPicker model={model} set={setModel} connected={state?.connected} />
      <fieldset disabled={busy || sending || !connected}>
        <label>
          Файлы PDF
          <input
            type="file"
            accept="application/pdf,.pdf"
            multiple
            onChange={async (e) => {
              const input = e.target
              if (input.files?.length) await send(input.files)
              input.value = ''
            }}
          />
        </label>
      </fieldset>
      {errors.map((e) => (
        <p key={e} role="alert">
          {e}
        </p>
      ))}
      {jobs.map((j) => (
        <article key={j.id}>
          <div className="spread">
            <b>{j.label}</b>
            <button
              disabled={busy}
              onClick={async () => {
                await api('extract/remove/' + j.id).catch((e) => setErrors([e.message]))
                await load()
              }}
            >
              Убрать
            </button>
          </div>
          {j.status === 'running' && <p aria-live="polite">{j.progress}…</p>}
          {j.status === 'failed' && <p role="alert">{j.error}</p>}
          {j.status === 'ready' && (
            <small>
              {j.model} · {j.usage.seconds} с · токенов {j.usage.input?.toLocaleString('ru-RU')} на входе,{' '}
              {j.usage.output?.toLocaleString('ru-RU')} на выходе
            </small>
          )}
          {j.parts.map((p) => (
            <div key={p.key}>
              <p>
                {p.bank} · {date(p.start)} — {date(p.end)} · операций {p.count}
              </p>
              <label>
                Счёт{!p.account && ' · новый, выберите существующий или оставьте название'}
                <input
                  list="accounts"
                  maxLength={200}
                  value={account(p)}
                  onChange={(e) => setNames({ ...names, [p.key]: e.target.value })}
                />
              </label>
              {p.notes.map((n) => (
                <p key={n} className="warn">
                  {n}
                </p>
              ))}
            </div>
          ))}
        </article>
      ))}
      <datalist id="accounts">
        {state?.accounts.map((a) => (
          <option key={a}>{a}</option>
        ))}
      </datalist>
      {ready.length > 0 && (
        <button className="primary" disabled={busy || running || sending} onClick={start}>
          Сверить выписки · {ready.length}
        </button>
      )}
    </section>
  )
}
