import { useState } from 'react'
import { api, type Report } from './shared'

const titles: Record<string, string> = {
  ЛИЦО: 'Человек',
  СЧЁТ: 'Счёт или карта',
  ТЕЛЕФОН: 'Телефон',
  НОМЕР: 'Номер',
}
export function Aliases({ data, reload }: { data: Report; reload: () => Promise<void> }) {
  const [error, setError] = useState('')
  if (!data.aliases.length) return null
  const list = [...data.aliases].sort((a, b) => Number(b.own) - Number(a.own))
  return (
    <section>
      <h2>Таблица подмен · {list.length}</h2>
      <p>
        Модель видит только метку. Одно значение получает одну метку во всех банках, поэтому переводы между
        своими счетами сводятся точнее. Таблица хранится только в вашей базе.
      </p>
      <details>
        <summary>Показать</summary>
        {list.map((a) => (
          <div key={a.name} className="row">
            <span>
              {a.name}
              <small>{titles[a.kind]}</small>
            </span>
            <b className="left">{a.shown}</b>
            <small>{a.account || ''}</small>
            <label>
              <input
                type="checkbox"
                checked={a.own}
                onChange={(e) =>
                  api('alias/own', { name: a.name, own: e.target.checked })
                    .then(reload)
                    .catch((err) => setError(err.message))
                }
              />
              Моё
            </label>
          </div>
        ))}
      </details>
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
