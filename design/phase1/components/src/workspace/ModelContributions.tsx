import { useEffect, useId, useState, type PointerEvent } from "react"
import { CircleHelp } from "lucide-react"
import { Field, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { Button } from "@/components/ui/button"
import {
  contributionBreakdown,
  contributionStepHelp,
  thresholdHelp,
  featureFormula,
  featurePeriod,
  featureReading,
  featureTitle,
  findB179Features,
  type FeatureHelp,
  type TreeExplanation,
} from "../api/b179-feature-help"

const recallPercent = new Intl.NumberFormat("ru-RU", {style: "percent", minimumFractionDigits: 2, maximumFractionDigits: 2})
const compact = new Intl.NumberFormat("ru-RU", { maximumSignificantDigits: 5 })
const signed = (value: number) =>
  `${value > 0 ? "+" : ""}${compact.format(value)}`
const direction = (value: number) =>
  value > 0 ? "Повысил оценку" : value < 0 ? "Снизил оценку" : "Нулевой вклад"
const tone = (value: number) => (value > 0 ? "up" : value < 0 ? "down" : "zero")
const groups = {
  aggregates: "Перевод и счёт",
  payments: "Последние попытки переводов",
  inflows: "Последние поступления",
}

function FeatureRow({
  field,
  value,
  features,
  snapshot,
}: {
  field: FeatureHelp
  value: number
  features: Record<string, unknown>
  snapshot: unknown
}) {
  const [expanded, setExpanded] = useState(false)
  const reading = featureReading(field, features)
  return (
    <details
      className="contribution-row"
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary title={field.meaning}>
        <span>
          {featureTitle(field)}
          <small>{reading.display}</small>
        </span>
        <span data-tone={tone(value)}>
          {signed(value)}
          <small>{direction(value)}</small>
        </span>
      </summary>
      {expanded && (
        <div className="contribution-definition">
          <p>{field.meaning}</p>
          <dl>
            <div>
              <dt>Поле модели</dt>
              <dd>
                <code>{field.name}</code>
              </dd>
            </div>
            <div>
              <dt>Исходное значение</dt>
              <dd>
                <code>{reading.raw}</code> · {field.unit}
              </dd>
            </div>
            <div>
              <dt>Источник</dt>
              <dd>{field.source}</dd>
            </div>
            <div>
              <dt>Период</dt>
              <dd>{featurePeriod(field)}</dd>
            </div>
            <div>
              <dt>Расчёт признака</dt>
              <dd>{featureFormula(field, features, snapshot)}</dd>
            </div>
            <div>
              <dt>Вклад по деревьям</dt>
              <dd>
                {value > 0 ? "+" : ""}
                {value} (логиты)
              </dd>
            </div>
          </dl>
        </div>
      )}
    </details>
  )
}

function useContributionHints() {
  const [pinned, setPinned] = useState<number | null>(null)
  const [preview, setPreview] = useState<number | null>(null)
  const open = pinned !== null || preview !== null
  useEffect(() => {
    if (!open) return
    const dismiss = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPinned(null)
        setPreview(null)
      }
    }
    document.addEventListener("keydown", dismiss)
    return () => document.removeEventListener("keydown", dismiss)
  }, [open])
  const hidePreview = (index: number) => setPreview(current => current === index ? null : current)
  const hover = (event: PointerEvent, index: number) => {
    if (event.pointerType !== "touch") setPreview(index)
  }
  const trigger = (index: number, dismissOnBlur = true) => ({
    onFocus: () => setPreview(index),
    onBlur: dismissOnBlur ? () => hidePreview(index) : undefined,
    onPointerEnter: (event: PointerEvent) => hover(event, index),
    onClick: () => {
      setPinned(current => current === index ? null : index)
      setPreview(null)
    },
  })
  return {pinned, pin: setPinned, visible: pinned ?? preview, hidePreview, hover, trigger}
}

function ContributionChart({
  hints,
  chart,
  explanation,
  features,
}: {
  hints: ReturnType<typeof useContributionHints>
  chart: ReturnType<typeof contributionBreakdown>
  explanation: TreeExplanation
  features: Record<string, unknown>
}) {
  const chartId = useId()
  const { steps } = chart
  const min = Math.min(0, ...steps.flatMap((step) => [step.start, step.end]))
  const max = Math.max(0, ...steps.flatMap((step) => [step.start, step.end]))
  const position = (value: number) => ((value - min) / (max - min || 1)) * 100
  return (
    <figure className="contribution-chart">
      <figcaption>
        Как сложился итог модели{" "}
        <small>
          Внутренняя шкала, логиты. Нажмите на шаг, чтобы закрепить пояснение.
        </small>
      </figcaption>
      {steps.map(({ label, value, start, end }, index) => {
        const id = `${chartId}-${index}`
        const locked = hints.pinned === index
        const visible = hints.visible === index
        const help = contributionStepHelp(index, chart, explanation, features)
        return (
          <div
            className="contribution-chart-row"
            data-step={index === 0 ? "base" : index === 1 ? "first" : index === steps.length - 1 ? "total" : "factor"}
            data-direction={tone(value)}
            key={label}
            onPointerLeave={() => hints.hidePreview(index)}
          >
            <Button
              variant="ghost"
              type="button"
              className="contribution-step"
              aria-expanded={visible}
              aria-controls={id}
              aria-describedby={visible ? id : undefined}
              aria-label={`${label}, ${signed(value)}. Пояснение к шагу`}
              {...hints.trigger(index)}
            >
              <span className="contribution-step-name">
                <CircleHelp aria-hidden="true" />
                {label}
              </span>
              <span className="contribution-track" aria-hidden="true">
                <i
                  className="contribution-zero"
                  style={{ left: `${position(0)}%` }}
                />
                <i
                  className="contribution-bar"
                  data-tone={
                    index === 0 || index === steps.length - 1
                      ? "total"
                      : tone(value)
                  }
                  style={{
                    left: `${position(Math.min(start, end))}%`,
                    width: `${Math.abs(position(start) - position(end))}%`,
                  }}
                />
              </span>
              <strong>{signed(value)}</strong>
            </Button>
            <div
              id={id}
              hidden={!visible}
              className="contribution-help"
              data-pinned={locked}
              role={locked ? "region" : "tooltip"}
              aria-label={locked ? `Пояснение: ${label}` : undefined}
            >
              {help.observation && <p>{help.observation}</p>}
              <p>{help.description}</p>
              <p className="contribution-equation">{help.calculation}</p>
            </div>
          </div>
        )
      })}
      <p className="contribution-caution">Один логит даёт разное изменение оценки на шкале 0–1 в зависимости от исходного уровня.</p>
    </figure>
  )
}

export default function ModelContributions({
  explanation,
  threshold,
  features,
  snapshot,
}: {
  explanation: TreeExplanation
  threshold: number | null
  features: Record<string, unknown>
  snapshot: unknown
}) {
  const [query, setQuery] = useState("")
  const [group, setGroup] = useState("")
  const [filter, setFilter] = useState("all")
  const hints = useContributionHints()
  const thresholdId = useId()
  // The six chart steps use nonnegative indexes.
  const thresholdHint = -1
  const thresholdVisible = hints.visible === thresholdHint
  const help = thresholdHelp(explanation.model_sha256, threshold, explanation.score)
  const selection = help.selection
  const thresholdLabel = threshold === null ? "Не сохранён" : threshold.toLocaleString("ru-RU", {maximumFractionDigits: 6})
  const [opened, setOpened] = useState(false)
  const chart = contributionBreakdown(explanation)
  const { rows } = chart
  const matches = new Set(findB179Features(query))
  const filtered = rows.filter(
    ({ field, value }) =>
      matches.has(field) &&
      (!group || field.group === group) &&
      (filter === "all" ||
        (filter === "nonzero" && value !== 0) ||
        tone(value) === filter)
  )
  return (
    <section className="model-contributions" aria-label="Вклады признаков B179">
      <header className="contribution-verdict"
        onPointerLeave={() => hints.hidePreview(thresholdHint)}
        onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) hints.hidePreview(thresholdHint) }}
        onKeyDown={event => {
          if (event.key === "Escape" && event.target instanceof HTMLElement && event.target.closest(".contribution-threshold-help"))
            document.getElementById(thresholdId)?.focus()
        }}>

        <h3>{threshold === null ? "Сохранённая оценка модели" : explanation.score >= threshold ? "Оценка достигла порога проверки" : "Оценка ниже порога проверки"}</h3>
        <dl>
          <div><dt>Оценка B179 · шкала 0–1</dt><dd>{explanation.score.toLocaleString("ru-RU", {maximumFractionDigits: 6})}</dd></div>
          <div className="contribution-threshold" onPointerEnter={event => hints.hover(event, thresholdHint)}>
            <dt><label htmlFor={thresholdId}>Порог проверки</label></dt>
            <dd><button id={thresholdId} type="button"
              aria-label={`Почему выбран этот порог? ${thresholdLabel}`}
              aria-controls={thresholdId + "-help"} aria-expanded={thresholdVisible}
              aria-describedby={thresholdVisible ? thresholdId + "-reason" : undefined}
              {...hints.trigger(thresholdHint, false)}>
              {thresholdLabel}<CircleHelp aria-hidden="true" />
            </button></dd>
          </div>
        </dl>
        <div className="contribution-threshold-help" id={thresholdId + "-help"} hidden={!thresholdVisible}
          role="region" aria-label="Как выбрали порог проверки">
          <p id={thresholdId + "-reason"}>{help.description}</p>
          {help.calculation && <p className="threshold-difference"><strong>{help.calculation}</strong> · {help.decision}</p>}
          {selection && <details className="threshold-comparison" key={String(thresholdVisible)}>
            <summary onClick={() => hints.pin(thresholdHint)}>Сравнить три порога</summary>
            <table>
              <caption>Три соседних порога из {selection.count}. Показана средняя доля обнаруженных мошеннических переводов в четырёх учебных группах.</caption>
              <thead><tr><th scope="col">Порог</th><th scope="col">Обнаружено</th><th scope="col">Лимиты</th></tr></thead>
              <tbody>{selection.rows.map(row => <tr key={row.threshold} data-selected={row.threshold === threshold}>
                <th scope="row">{row.threshold.toLocaleString("ru-RU", {minimumFractionDigits: 6, maximumFractionDigits: 6})}
                  {row.threshold === threshold && <small>Выбран</small>}</th>
                <td>{recallPercent.format(row.recall)}</td>
                <td>{row.feasible ? "Соблюдены" : "Превышены"}</td>
              </tr>)}</tbody>
            </table>
            <p>Для выбранного порога</p>
            <p className="threshold-average">({selection.groupRecalls.map(value => recallPercent.format(value)).join(" + ")}) / {selection.groupRecalls.length} ≈ {recallPercent.format(selection.rows[1].recall)}</p>
          </details>}
        </div>
      </header>
      <h4 className="contribution-section-title">Три крупнейших вклада</h4>
      <ul className="contribution-leaders">
        {rows.slice(0, 3).map(({ field, value }) => (
          <li key={field.name} data-tone={tone(value)}>
            <span className="contribution-factor-name">{featureTitle(field)}</span>
            <span className="contribution-observed">Наблюдение: {featureReading(field, features).display}</span>
            <strong className="contribution-factor-impact">{signed(value)}<small>{direction(value)}</small></strong>
          </li>
        ))}
      </ul>
      <ContributionChart
        hints={hints}
        chart={chart}
        explanation={explanation}
        features={features}
      />
      <p>
        Вклад описывает расчёт этой модели для сохранённых данных. По нему
        нельзя установить мошенничество или предсказать результат изменения
        одного поля.
      </p>
      <details
        className="contribution-all"
        onToggle={(event) => setOpened(event.currentTarget.open)}
      >
        <summary>Все 179 признаков</summary>
        {opened && (
          <>
            <div className="contribution-filters">
              <Field>
                <FieldLabel htmlFor="b179-contribution-search">
                  Найти вход по названию или коду
                </FieldLabel>
                <Input
                  id="b179-contribution-search"
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="b179-contribution-group">
                  Группа
                </FieldLabel>
                <NativeSelect
                  id="b179-contribution-group"
                  value={group}
                  onChange={(event) => setGroup(event.target.value)}
                >
                  <option value="">Все группы</option>
                  {Object.entries(groups).map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="b179-contribution-direction">
                  Направление вклада
                </FieldLabel>
                <NativeSelect
                  id="b179-contribution-direction"
                  value={filter}
                  onChange={(event) => setFilter(event.target.value)}
                >
                  <option value="all">Все вклады</option>
                  <option value="up">Повысил оценку</option>
                  <option value="down">Снизил оценку</option>
                  <option value="nonzero">Без нулевых</option>
                  <option value="zero">Только нулевые</option>
                </NativeSelect>
              </Field>
            </div>
            <p role="status">
              {filtered.length
                ? `Показано ${filtered.length} из 179. По убыванию модуля вклада.`
                : "Ничего не найдено."}
            </p>
            {!filtered.length && (
              <Button
                variant="link"
                onClick={() => {
                  setQuery("")
                  setGroup("")
                  setFilter("all")
                }}
              >
                Сбросить фильтры
              </Button>
            )}
            {filtered.map(({ field, value }) => (
              <FeatureRow
                key={field.name}
                field={field}
                value={value}
                features={features}
                snapshot={snapshot}
              />
            ))}
          </>
        )}
      </details>
      <details className="assessment-technical">
        <summary>Метод и версия расчёта</summary>
        <dl className="assessment-identifiers">
          <div>
            <dt>Метод</dt>
            <dd>
              Точный {explanation.method}, XGBoost {explanation.xgboost_version}
            </dd>
          </div>
          <div>
            <dt>SHA-256 модели</dt>
            <dd>
              <code>{explanation.model_sha256}</code>
            </dd>
          </div>
          <div>
            <dt>SHA-256 снимка</dt>
            <dd>
              <code>{explanation.snapshot_sha256}</code>
            </dd>
          </div>
        </dl>
      </details>
    </section>
  )
}
