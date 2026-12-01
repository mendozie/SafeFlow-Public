import { positionFloatingHint } from "./position-floating-hint"
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react"
import type { CSSProperties, KeyboardEvent } from "react"
import { createPortal } from "react-dom"
import { ArrowRight, EyeOff } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import type { Operation } from "./client-session.mjs"
import { cashFlow } from "./cash-flow.mjs"
import { isMotionReduced } from "./motion-preference"
import "./cash-flow.css"

type Day = { date: string; incoming: number; outgoing: number }
type Hint = { day: Day; x: number; y: number }
const currency = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
})
const money = (minor: number) =>
  currency
    .formatToParts(BigInt(minor) / 100n)
    .map((part) =>
      part.type === "fraction"
        ? String(minor % 100).padStart(2, "0")
        : part.value
    )
    .join("")
const signed = (minor: number, incoming: boolean) =>
  `${incoming ? "+" : "−"}${money(minor)}`
const dayDate = (value: string) => new Date(`${value}T12:00:00Z`)
const shortDate = (value: string) =>
  new Intl.DateTimeFormat("ru-RU", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(dayDate(value))
const fullDate = (value: string) => value.split("-").reverse().join("-")
const dayLabel = (day: Day) =>
  `${fullDate(day.date)}. Поступило ${signed(day.incoming, true)}. Потрачено ${signed(day.outgoing, false)}.`

function DailyChart({ days }: { days: Day[] }) {
  const [selected, setSelected] = useState(days.length - 1)
  const [hint, setHint] = useState<Hint | null>(null)
  const [visible, setVisible] = useState(false)
  const tooltip = useRef<HTMLDivElement>(null)
  const hintSource = useRef<"pointer" | "focus">("pointer")
  const buttons = useRef<(HTMLButtonElement | null)[]>([])
  const timers = useRef<{
    grace?: ReturnType<typeof setTimeout>
    exit?: ReturnType<typeof setTimeout>
  }>({})
  const hintId = useId()
  const rangeId = useId()
  const peak = Math.max(
    1,
    ...days.flatMap((day) => [day.incoming, day.outgoing])
  )
  const activeIndex = Math.min(selected, days.length - 1)
  const activeDay = days[activeIndex]
  const hintDay = days.find((day) => day.date === hint?.day.date)
  const scale = new Intl.NumberFormat("ru-RU", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(peak / 100)
  const cancelTimers = useCallback(() => {
    clearTimeout(timers.current.grace)
    clearTimeout(timers.current.exit)
    timers.current = {}
  }, [])
  const dismiss = useCallback((gap = false) => {
    if (gap && (timers.current.grace || timers.current.exit)) return
    clearTimeout(timers.current.grace)
    timers.current.grace = undefined
    if (timers.current.exit) return
    const finish = () => {
      timers.current.grace = undefined
      setVisible(false)
      if (isMotionReduced()) {
        setHint(null)
        return
      }
      timers.current.exit = setTimeout(() => {
        timers.current.exit = undefined
        setHint(null)
      }, 180)
    }
    if (gap && !isMotionReduced())
      timers.current.grace = setTimeout(finish, 100)
    else finish()
  }, [])
  useEffect(() => cancelTimers, [cancelTimers])
  useEffect(() => {
    const close = () => dismiss()
    const onScroll = () => {
      const point = buttons.current.find(
        (node) => node === document.activeElement
      )
      if (hintSource.current === "focus" && point) {
        const rect = point.getBoundingClientRect()
        setHint((current) =>
          current && rect.bottom > 0 && rect.top < window.innerHeight
            ? {
                ...current,
                x: rect.left + rect.width / 2,
                y: rect.top + rect.height / 2,
              }
            : null
        )
      } else close()
    }
    window.addEventListener("resize", close)
    window.addEventListener("scroll", onScroll, true)
    return () => {
      window.removeEventListener("resize", close)
      window.removeEventListener("scroll", onScroll, true)
    }
  }, [dismiss])
  useLayoutEffect(() => {
    const node = tooltip.current
    if (!node || !hint) return
    const width = node.offsetWidth,
      height = node.offsetHeight
    positionFloatingHint(
      node,
      Math.max(12, Math.min(hint.x + 14, window.innerWidth - width - 12)),
      Math.max(12, hint.y + height + 16 < window.innerHeight - 12 ? hint.y + 16 : hint.y - height - 16)
    )
  }, [hint, hintDay])
  function reveal(index: number, x?: number, y?: number) {
    cancelTimers()
    hintSource.current = x === undefined ? "focus" : "pointer"
    setSelected(index)
    const rect = buttons.current[index]?.getBoundingClientRect()
    setHint({
      day: days[index],
      x: x ?? (rect?.left ?? 0) + (rect?.width ?? 0) / 2,
      y: y ?? (rect?.top ?? 0) + (rect?.height ?? 0) / 2,
    })
    setVisible(true)
  }
  function navigate(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next =
      event.key === "ArrowRight"
        ? Math.min(days.length - 1, index + 1)
        : event.key === "ArrowLeft"
          ? Math.max(0, index - 1)
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? days.length - 1
              : null
    if (next !== null) {
      event.preventDefault()
      buttons.current[next]?.focus()
    }
    if (event.key === "Escape") dismiss()
  }
  return (
    <>
      <div className="cash-flow-chart" onPointerLeave={() => dismiss(true)}>
        <div className="cash-flow-axis" aria-hidden="true">
          <span>+{scale}</span>
          <span>0 ₽</span>
          <span>−{scale}</span>
        </div>
        <div
          className="cash-flow-plot"
          role="group"
          aria-label="Движения по дням. Выбирайте день стрелками влево и вправо."
        >
          <div className="cash-flow-grid" aria-hidden="true" />
          <div
            className="cash-flow-days"
            style={{ "--cash-days": days.length } as CSSProperties}
          >
            {days.map((day, index) => (
              <button
                key={day.date}
                type="button"
                className="cash-flow-day"
                ref={(node) => {
                  buttons.current[index] = node
                }}
                data-date={day.date}
                aria-label={dayLabel(day)}
                aria-describedby={
                  hint?.day.date === day.date && visible ? hintId : undefined
                }
                tabIndex={index === activeIndex ? 0 : -1}
                onFocus={() => reveal(index)}
                onBlur={() => dismiss(true)}
                onClick={() => reveal(index)}
                onPointerEnter={(event) =>
                  reveal(index, event.clientX, event.clientY)
                }
                onPointerMove={(event) =>
                  reveal(index, event.clientX, event.clientY)
                }
                onKeyDown={(event) => navigate(event, index)}
              >
                {day.incoming > 0 && (
                  <span
                    aria-hidden="true"
                    className="cash-flow-bar cash-flow-in"
                    style={{ height: `${(day.incoming / peak) * 50}%` }}
                  />
                )}
                {day.outgoing > 0 && (
                  <span
                    aria-hidden="true"
                    className="cash-flow-bar cash-flow-out"
                    style={{ height: `${(day.outgoing / peak) * 50}%` }}
                  />
                )}
              </button>
            ))}
          </div>
          <div className="cash-flow-dates" aria-hidden="true">
            <span>{shortDate(days[0].date)}</span>
            <span>
              {shortDate(days[Math.floor((days.length - 1) / 2)].date)}
            </span>
            <span>{shortDate(days[days.length - 1].date)}</span>
          </div>
        </div>
      </div>
      <div className="cash-flow-touch">
        <label htmlFor={rangeId}>
          День на графике <strong>{shortDate(activeDay.date)}</strong>
        </label>
        <input
          id={rangeId}
          type="range"
          min="0"
          max={days.length - 1}
          value={activeIndex}
          aria-valuetext={dayLabel(activeDay)}
          onChange={(event) => {
            setSelected(Number(event.target.value))
            dismiss()
          }}
        />
        <p>
          {signed(activeDay.incoming, true)} <span>поступило</span> ·{" "}
          {signed(activeDay.outgoing, false)} <span>потрачено</span>
        </p>
      </div>
      {hint &&
        hintDay &&
        createPortal(
          <div
            ref={tooltip}
            id={hintId}
            role={visible ? "tooltip" : undefined}
            aria-hidden={!visible}
            className="cash-flow-tooltip"
            data-state={visible ? "open" : "closed"}
          >
            <div key={hintDay.date} className="cash-flow-hint-content">
              <strong>{fullDate(hintDay.date)}</strong>
              <span className="cash-flow-income">
                {signed(hintDay.incoming, true)} <small>поступило</small>
              </span>
              <span>
                {signed(hintDay.outgoing, false)} <small>потрачено</small>
              </span>
            </div>
          </div>,
          document.body
        )}
    </>
  )
}

export default function CashFlow({
  operations,
  hidden = false,
}: {
  operations: Operation[]
  hidden?: boolean
}) {
  const [period, setPeriod] = useState<"week" | "month">("month")
  const result = useMemo(() => {
    try {
      return cashFlow(operations, period)
    } catch {
      return null
    }
  }, [operations, period])
  if (!result)
    return (
      <Card className="cash-flow" aria-label="Поступило и потрачено">
        <CardHeader>
          <CardTitle>Поступило / потрачено</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="cash-flow-empty">
            Сейчас не удалось рассчитать движения. Проверьте операции в истории.
          </p>
          <Button
            variant="ghost"
            render={<a href="#client/history" />}
            nativeButton={false}
          >
            Открыть историю
            <ArrowRight />
          </Button>
        </CardContent>
      </Card>
    )
  return (
    <Card className="cash-flow" aria-label="Поступило и потрачено">
      <CardHeader>
        <CardTitle>Поступило / потрачено</CardTitle>
      </CardHeader>
      <CardContent>
        <ToggleGroup
          className="cash-flow-period moving-segments"
          aria-label="Период движений"
          value={[period]}
          onValueChange={(values) => {
            if (values[0] === "week" || values[0] === "month")
              setPeriod(values[0])
          }}
        >
          <ToggleGroupItem value="week">Неделя</ToggleGroupItem>
          <ToggleGroupItem value="month">Месяц</ToggleGroupItem>
        </ToggleGroup>
        <p className="cash-flow-period-label">
          {fullDate(result.start)} - {fullDate(result.end)}
        </p>
        {hidden ? (
          <div className="cash-flow-hidden">
            <EyeOff aria-hidden="true" />
            <h3>Суммы и график скрыты</h3>
            <p>Включите показ баланса, чтобы увидеть поступления и списания.</p>
          </div>
        ) : (
          <>
            <dl className="cash-flow-totals">
              <div className="cash-flow-income">
                <dd>{signed(result.incoming, true)}</dd>
                <dt>Поступило</dt>
              </div>
              <div>
                <dd>{signed(result.outgoing, false)}</dd>
                <dt>Потрачено</dt>
              </div>
            </dl>
            {result.incoming === 0 && result.outgoing === 0 ? (
              <p className="cash-flow-empty">
                За выбранный период нет исполненных операций.
              </p>
            ) : (
              <DailyChart
                key={`${result.start}/${result.end}`}
                days={result.days}
              />
            )}
            {result.invalidCount > 0 && (
              <p className="cash-flow-note" role="note">
                Часть операций не включена: данные для расчёта некорректны.
              </p>
            )}
          </>
        )}
        <div className="cash-flow-footer">
          <div className="cash-flow-legend">
            <span>
              <i />
              Поступления
            </span>
            <span>
              <i />
              Списания
            </span>
          </div>
          <Button
            variant="ghost"
            render={<a href="#client/history" />}
            nativeButton={false}
          >
            Открыть историю
            <ArrowRight />
          </Button>
        </div>
        <p className="cash-flow-note">
          Только исполненные операции. Ожидание, резерв и отмена не входят в
          суммы.
        </p>
      </CardContent>
    </Card>
  )
}
