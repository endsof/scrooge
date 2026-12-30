import { useState } from 'react'
import { api, date, directory, money, statuses, type Doc, type Report, type Raw } from './shared'

type Preview = {
  token: string
  documents: Doc[]
  needs_reason: boolean
  empty: boolean
  blocked: boolean
  unresolved: boolean
  new_transactions: number
  matched_rows: number
  delta: string
}
type Upload = { transactions: string; statements: string; choices: Record<string, number> }
async function read(file: File) {
  const bytes = await file.arrayBuffer()
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    throw Error('Файл должен быть в UTF-8')
  }
}
function describe(row: Raw) {
  return [
    date(row.date),
    row.time,
    row.description,
    money(row.amount_minor),
    row.balance_after_minor !== null ? 'остаток ' + money(row.balance_after_minor) : '',
  ].join(' ')
}
function Document({ d, choose }: { d: Doc; choose?: (key: string, answer: number) => void }) {
  return (
    <article>
      <div className="spread">
        <b>
          {d.bank} · {d.account} · {d.label}
        </b>
        <span className={d.status === 'verified' ? 'badge' : 'warn'}>{statuses[d.status]}</span>
      </div>
      <p>
        {date(d.start)} — {date(d.end)} · строк {d.rows} · приход {money(d.credits)} · списание{' '}
        {money(d.debits)}
      </p>
      <small>Контроль по полям — {d.checks.join(', ')}</small>
      {[...d.errors, ...d.warnings].map((e, i) => (
        <p key={i} className="warn">
          {e}
        </p>
      ))}
      {d.repeat ? (
        <p>Документ уже загружен</p>
      ) : (
        <p>
          Новых {d.new} · совпадений {d.matched}
        </p>
      )}
      {d.matches.length > 0 && (
        <details>
          <summary>Совпадения</summary>
          {d.matches.map((m) => (
            <p key={m.position}>
              Строка {m.position} → {m.tx > 0 ? '№ ' + m.tx : 'новая операция в партии ' + -m.tx}
            </p>
          ))}
        </details>
      )}
      {choose &&
        d.questions.map((q) => (
          <div key={q.key} className="notice">
            <b>
              Строка {q.row.row_no} · {describe(q.row)}
            </b>
            <p>Совпадают дата и сумма. Это та же операция?</p>
            {[
              ...q.options.map((o) => ({
                id: o.tx,
                text:
                  (o.tx > 0 ? '№ ' + o.tx : 'В партии ' + -o.tx) +
                  ' · ' +
                  describe(o.row) +
                  (o.common.length ? ' · совпадает ' + o.common.join(', ') : ''),
              })),
              { id: 0, text: 'Отдельная операция' },
            ].map((o) => (
              <label key={o.id}>
                <input
                  type="radio"
                  name={q.key}
                  checked={q.answer === o.id}
                  onChange={() => choose(q.key, o.id)}
                />
                {o.text}
              </label>
            ))}
          </div>
        ))}
    </article>
  )
}
export function Import({ data, reload }: { data: Report; reload: (done: boolean) => Promise<void> }) {
  const [files, setFiles] = useState<Record<string, File | undefined>>({})
  const [upload, setUpload] = useState<Upload>()
  const [preview, setPreview] = useState<Preview>()
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const latest = data.batches.find((b) => !b.rolled_back)
  function reset() {
    setPreview(undefined)
    setUpload(undefined)
    setReason('')
    setError('')
  }
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  async function check(body: Upload) {
    const p = await api<Preview>('preview', body)
    setUpload(body)
    setPreview(p)
  }
  return (
    <>
      <section>
        <h2>Загрузка выписок</h2>
        <p>Выберите два файла одной партии. Проверка не меняет базу.</p>
        <fieldset disabled={busy}>
          <div className="two">
            {['transactions.csv', 'statements.json'].map((name, i) => (
              <label key={name}>
                {name}
                <input
                  type="file"
                  accept={i ? '.json' : '.csv'}
                  onChange={(e) => {
                    reset()
                    setFiles({ ...files, [i]: e.target.files?.[0] })
                  }}
                />
              </label>
            ))}
          </div>
          <button
            className="primary"
            disabled={!files[0] || !files[1]}
            onClick={() =>
              run(async () => {
                reset()
                await check({
                  transactions: await read(files[0]!),
                  statements: await read(files[1]!),
                  choices: {},
                })
              })
            }
          >
            Проверить файлы
          </button>
          {preview && upload && (
            <>
              {preview.documents.map((d, i) => (
                <Document
                  key={i}
                  d={d}
                  choose={(key, n) =>
                    run(async () => {
                      const choices: Record<string, number> = {}
                      // При изменении раннего ответа последующие кандидаты могли измениться.
                      for (const q of preview.documents.flatMap((doc) => doc.questions)) {
                        if (q.key === key) break
                        if (q.answer !== null) choices[q.key] = q.answer
                      }
                      choices[key] = n
                      await check({ ...upload, choices })
                    })
                  }
                />
              ))}
              <div className="notice">
                {preview.blocked ? (
                  'Партия заблокирована. Исправьте ошибки в файлах.'
                ) : preview.unresolved ? (
                  'Уточните возможные совпадения.'
                ) : preview.empty ? (
                  'Все документы уже загружены.'
                ) : (
                  <>
                    Новых операций {preview.new_transactions} · совпадений {preview.matched_rows} · изменение
                    потока {money(preview.delta)}
                  </>
                )}
              </div>
              {preview.needs_reason && (
                <label>
                  Недостаточно контроля. Укажите причину импорта без полной сверки
                  <input value={reason} onChange={(e) => setReason(e.target.value)} />
                </label>
              )}
              <button
                className="primary"
                disabled={
                  preview.empty ||
                  preview.blocked ||
                  preview.unresolved ||
                  (preview.needs_reason && !reason.trim())
                }
                onClick={() =>
                  run(async () => {
                    await api('confirm', { ...upload, token: preview.token, reason })
                    reset()
                    await reload(true)
                  })
                }
              >
                Подтвердить импорт
              </button>
              <button onClick={reset}>Отменить</button>
            </>
          )}
        </fieldset>
      </section>
      {error && <p role="alert">{error}</p>}
      {data.rows.length > 0 && (
        <section>
          <h2>Справочник для промпта</h2>
          <p>
            Вставьте его в промпт следующего месяца, чтобы названия счетов, продавцов и категорий не менялись.
            Проверьте текст, прежде чем отправлять его внешней модели.
          </p>
          <details>
            <summary>Показать текст</summary>
            <textarea readOnly rows={12} value={directory(data)} aria-label="Текст справочника" />
          </details>
          <button
            onClick={() =>
              run(async () => {
                await navigator.clipboard.writeText(directory(data))
                setCopied(true)
              })
            }
          >
            {copied ? 'Скопировано ✓' : 'Скопировать справочник'}
          </button>
        </section>
      )}
      <section>
        <h2>История партий</h2>
        {!data.batches.length && <p>Здесь появятся подтверждённые выписки.</p>}
        {data.batches.map((b) => (
          <article key={b.id}>
            <div className="spread">
              <b>
                № {b.id} · {b.created} UTC {b.rolled_back && '· отменена'}
              </b>
              {latest === b && (
                <button
                  disabled={busy}
                  onClick={() =>
                    run(async () => {
                      if (
                        confirm('Откатить последнюю партию? Связанные правки будут проверены перед откатом.')
                      ) {
                        await api('rollback/' + b.id)
                        reset()
                        await reload(false)
                      }
                    })
                  }
                >
                  Откатить партию
                </button>
              )}
            </div>
            <details>
              <summary>Документы · {b.documents.length}</summary>
              {b.reason}
              {b.documents.map((d, i) => (
                <Document key={i} d={d} />
              ))}
            </details>
          </article>
        ))}
      </section>
    </>
  )
}
