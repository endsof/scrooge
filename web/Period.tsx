import { useEffect, useRef, useState } from 'react'
import { Icon } from './Overview'
import { day, month, range, shift, turn, weeks } from './shared'

type Days = [string, string]
const weekdays = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const steps: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }
function today() {
  const now = new Date()
  return new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())).toISOString().slice(0, 10)
}

function Calendar({ value, pick, last }: { value: Days; pick: (v: Days) => void; last?: string }) {
  const [at, setAt] = useState(value[1] || last || today())
  const [first, setFirst] = useState('')
  const [over, setOver] = useState('')
  const grid = useRef<HTMLDivElement>(null)
  // Фокус следует за стрелками, но не отбирается у кнопок смены месяца.
  const follow = useRef(true)
  useEffect(() => {
    if (follow.current) grid.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus()
    follow.current = false
  }, [at])
  const [from, to] = first ? [first, over || first].sort() : value
  const quick: [string, string][] = last
    ? [
        ['7 дней', shift(last, -6)],
        ['30 дней', shift(last, -29)],
        [last.slice(0, 4) + ' год', last.slice(0, 4) + '-01-01'],
      ]
    : []
  const turns = (list: [string, string, number][]) =>
    list.map(([sign, name, months]) => (
      <button key={name} type="button" aria-label={name} onClick={() => setAt(turn(at, months))}>
        {sign}
      </button>
    ))
  return (
    <div className="calendar" role="group" aria-label="Календарь">
      <div className="spread">
        {turns([
          ['«', 'Предыдущий год', -12],
          ['‹', 'Предыдущий месяц', -1],
        ])}
        <b aria-live="polite">{month(at, [], true) + ' ' + at.slice(0, 4)}</b>
        {turns([
          ['›', 'Следующий месяц', 1],
          ['»', 'Следующий год', 12],
        ])}
      </div>
      <div
        className="month"
        ref={grid}
        onKeyDown={(e) => {
          const next = steps[e.key]
            ? shift(at, steps[e.key])
            : e.key === 'PageUp'
              ? turn(at, -1)
              : e.key === 'PageDown'
                ? turn(at, 1)
                : ''
          if (!next) return
          e.preventDefault()
          follow.current = true
          setAt(next)
          setOver(next)
        }}
      >
        {weekdays.map((name) => (
          <small key={name}>{name}</small>
        ))}
        {weeks(at).map((d) => (
          <button
            key={d}
            type="button"
            tabIndex={d === at ? 0 : -1}
            aria-label={day(d) + ' ' + d.slice(0, 4)}
            aria-pressed={!!from && d >= from && d <= to}
            aria-current={d === today() ? 'date' : undefined}
            className={
              (d.slice(0, 7) === at.slice(0, 7) ? '' : 'aside ') + (d === from || d === to ? 'edge' : '')
            }
            onMouseEnter={() => setOver(d)}
            onClick={() => {
              if (first) return pick([first, d].sort() as Days)
              setFirst(d)
              setOver(d)
            }}
          >
            {Number(d.slice(8))}
          </button>
        ))}
      </div>
      <small aria-live="polite">{first ? 'Теперь выберите конец' : 'Выберите начало'}</small>
      {last && (
        <div className="quick">
          {quick.map(([name, start]) => (
            <button key={name} type="button" onClick={() => pick([start, last])}>
              {name}
            </button>
          ))}
          <small>
            Данные по {day(last)} {last.slice(0, 4)}
          </small>
        </div>
      )}
    </div>
  )
}

// last — последний день с данными, от него считаются быстрые кнопки.
export function Period({
  label,
  value,
  set,
  open,
  toggle,
  last,
}: {
  label: string
  value: Days
  set: (v: Days) => void
  open: boolean
  toggle: (open: boolean) => void
  last?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const field = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    // Клик мимо или уход по Tab. На нажатие не реагируем: форма сдвинулась бы до клика по её кнопке.
    const outside = (e: Event) => {
      if (!box.current?.contains(e.target as Node)) toggle(false)
    }
    const events = ['click', 'keyup']
    events.forEach((name) => document.addEventListener(name, outside, true))
    return () => events.forEach((name) => document.removeEventListener(name, outside, true))
  }, [open])
  function close() {
    toggle(false)
    field.current?.focus()
  }
  const text = value[0] ? range(...value) + ' ' + value[1].slice(0, 4) : 'Выбрать даты'
  return (
    <div
      className="period"
      ref={box}
      onKeyDown={(e) => {
        if (!open || e.key !== 'Escape') return
        // Иначе вместе с календарём закроется и окно, в котором он стоит.
        e.preventDefault()
        close()
      }}
    >
      <button
        type="button"
        ref={field}
        aria-label={label + ' · ' + text}
        aria-expanded={open}
        onClick={() => toggle(!open)}
      >
        <Icon name="calendar" />
        {text}
      </button>
      {open && (
        <Calendar
          value={value}
          last={last}
          pick={(days) => {
            close()
            set(days)
          }}
        />
      )}
    </div>
  )
}
