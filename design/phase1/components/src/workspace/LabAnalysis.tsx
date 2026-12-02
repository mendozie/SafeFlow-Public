import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import ObservedGraphView from "./ObservedGraphView"
import { labFailureMessage } from "../api/lab-messages"
import { ApiError, api, errorMessage } from "../api/http"
import { bankFetch } from "../api/origin-key"
import { analysisQuery } from "../api/lab-analysis-query"
import { latestRequest } from "../api/latest-request"
import { buildLabReport } from "../api/lab-report"
import DetectorSeries from "./DetectorSeries"
import { sandboxBody } from "../api/sandbox-command"
import { summarizeSeries } from "../api/series-analysis"
import { releaseActions } from "../api/release-capabilities"
import { focusLabSection } from "./lab-section-focus"
import type { ReleaseCapabilities } from "../api/release-capabilities"
import type {
  AnalysisFilters,
  Comparison,
  Episode,
  EventDetail,
  EventPage,
  EventRow,
  ObservedGraph,
  Outcome,
  Passport,
  QueueResult,
  RunSummary,
  SandboxJob,
  SandboxResult,
} from "../api/lab-analysis"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import "./lab-analysis.css"

type SavedRun = {
  id: string
  state: string
  world: string | null
  total: number
  config: {
    seed: number
    mode: string
    series_id?: string
    series_plan?: {
      parameter: string
      values: (string | number)[]
      seeds: number[]
    }
    fraud_ratio?: string
    clients?: number
    duration_days?: number
  }
  metrics?: {
    rules?: { fraud_rows: number; recall: number; confusion_matrix: number[][] }
  }
  manifest: Record<string, unknown>
}
const empty: AnalysisFilters = {}
const rub = (minor: number) =>
  `${(minor / 100).toLocaleString("ru-RU", { maximumFractionDigits: 2 })} ₽`
const dayLabel = (day: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(day)
    ? `${day.slice(8, 10)}-${day.slice(5, 7)}-${day.slice(0, 4)}`
    : day
const timestampLabel = (value: string | null) => {
  if (value === null) return "Нет данных"
  const date = new Date(value)
  return Number.isNaN(date.valueOf())
    ? value
    : `${new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(date).replaceAll(".", "-").replace(",", "")} UTC`
}
const pct = (rate: number | null, denominator: number) =>
  rate === null || !denominator
    ? "Недоступно (0 в знаменателе)"
    : `${(rate * 100).toFixed(1)}% из ${denominator}`
const scenarioName: Record<string, string> = {
  ato: "Захват доступа (ATO)",
  social_engineering: "Обман владельца (APP)",
  legitimate: "Обычная попытка",
  unknown: "Неизвестно",
}
const roleName: Record<string, string> = {
  educational_probe: "Учебная проба",
  educational: "Учебный набор",
  development_series: "Серия для разработки",
  development: "Разработка",
  validation: "Проверка",
  final_test: "Финальная проверка",
}
const settingName: Record<string, string> = {
  attempts: "Попытки",
  fraud_attempts: "Мошеннические попытки",
  seed: "Seed",
  period_days: "Длительность, дней",
  fraud_ratio: "Заданная доля мошеннических попыток",
  mode: "Режим",
  artifact_id: "Артефакт модели",
  n: "Число попыток",
  run_size: "Число попыток",
  clients: "Участники",
  duration_days: "Продолжительность, дней",
  fraud_scenario: "Механизм мошенничества",
  ato_fraction: "Доля ATO среди мошеннических попыток",
  purpose: "Назначение данных",
  data_role: "Назначение данных",
  label_noise_ratio: "Доля изменённых наблюдаемых меток",
  label_missing_ratio: "Доля недоступных наблюдаемых меток",
  signal_missing_ratio: "Доля недоступных сведений",
}
const configurationText = (key: string, value: unknown) => {
  if (value == null)
    return key === "ato_fraction"
      ? "Автоматическая смесь / не применяется"
      : "Не задано"
  if (key === "fraud_scenario")
    return value === "mixed"
      ? "Смесь ATO и APP"
      : (scenarioName[String(value)] ?? String(value))
  if (key === "mode")
    return value === "analytical"
      ? "Учебный анализ"
      : value === "banking"
        ? "Банковский поток"
        : String(value)
  if (key === "purpose" || key === "data_role")
    return roleName[String(value)] ?? String(value)
  if (
    [
      "fraud_ratio",
      "ato_fraction",
      "label_noise_ratio",
      "label_missing_ratio",
      "signal_missing_ratio",
    ].includes(key)
  )
    return `${Number(value) * 100}%`
  return String(value)
}
const warningName: Record<string, string> = {
  same_seed_does_not_prove_event_pairing:
    "Одинаковый seed не доказывает соответствие отдельных событий.",
  generator_versions_differ: "Версии генератора различаются.",
  different_selected_sizes: "Размер выбранных срезов различается.",
  unknown_truth_labels: "Часть исходных меток неизвестна.",
  snapshot_hashes_missing:
    "Для исторического набора сохранён только хеш событий; целостность меток и оценок не подтверждается отдельными хешами.",
  unknown_episode_truth_excluded:
    "Эпизоды с неизвестной или противоречивой меткой исключены из оценки обнаружения; они не считаются обычными.",
  configured_actual_fraud_differs:
    "Полученное число мошеннических попыток отличается от заданного.",
  diagnostic_only: "Это учебная диагностика, а не оценка качества для банка.",
  hypothetical_not_bank_activation:
    "Гипотетический вариант не активирован в банке.",
  offline_snapshot_at_cutoff:
    "Очередь рассчитана на сохранённом снимке к выбранному времени.",
  only_saved_rule_alerts_ranked:
    "В очередь попали только тревоги сохранённых правил. Score меняет их порядок, но не добавляет другие операции.",
}
const warningText = (value: string) =>
  warningName[value] ??
  (value.startsWith("different_")
    ? `Условия сравнения различаются: ${settingName[value.slice(10)] ?? value.slice(10).replaceAll("_", " ")}.`
    : "Есть дополнительное ограничение сохранённого результата; проверьте manifest.")
const ruleNames: Record<string, string> = {
  "new_recipient_device.v1": "Новый получатель и устройство",
  "new_recipient_amount.v1": "Новый получатель и сумма",
  "new_recipient_velocity.v1": "Новый получатель и частота",
}
const ruleIds = Object.keys(ruleNames)
function ruleConfigText(value: unknown) {
  if (!value || typeof value !== "object") return "параметры не сохранены"
  const config = value as {
    enabled?: unknown
    amount_threshold_rub?: unknown
    velocity_count_1h?: unknown
  }
  if (!Array.isArray(config.enabled)) return "параметры не сохранены"
  const names = config.enabled.map(
    (id: unknown) => ruleNames[String(id)] ?? String(id)
  )
  return `правила: ${names.length ? names.join(", ") : "нет"}; сумма от ${String(config.amount_threshold_rub ?? "?")} ₽; частота от ${String(config.velocity_count_1h ?? "?")} за час`
}
function outcome(rows: Outcome) {
  const { tp, fp, fn, tn } = rows.counts
  return (
    <dl className="lab-analysis-outcome">
      <div>
        <dt>Тревоги</dt>
        <dd>{rows.alerts}</dd>
      </div>
      <div>
        <dt>Верные тревоги</dt>
        <dd>{tp}</dd>
      </div>
      <div>
        <dt>Ложные тревоги</dt>
        <dd>{fp}</dd>
      </div>
      <div>
        <dt>Пропуски</dt>
        <dd>{fn}</dd>
      </div>
      <div>
        <dt>Верно без тревоги</dt>
        <dd>{tn}</dd>
      </div>
      <div>
        <dt>Неизвестная метка</dt>
        <dd>{rows.unknown_labels}</dd>
      </div>
      <div>
        <dt>Доля обнаруженных мошеннических попыток</dt>
        <dd>{pct(rows.rates.recall, rows.denominators.recall)}</dd>
      </div>
      <div>
        <dt>Ложные тревоги среди обычных</dt>
        <dd>
          {pct(
            rows.rates.false_positive_rate,
            rows.denominators.false_positive_rate
          )}
        </dd>
      </div>
      <div>
        <dt>Верные среди тревог</dt>
        <dd>{pct(rows.rates.precision, rows.denominators.precision)}</dd>
      </div>
    </dl>
  )
}
function BarChart({
  title,
  categories,
  left,
  right,
  onPick,
}: {
  title: string
  categories: string[]
  left: number[]
  right: number[]
  onPick: (index: number) => void
}) {
  const maximum = Math.max(1, ...left, ...right)
  return (
    <div className="lab-analysis-chart" aria-label={title}>
      <h4>{title}</h4>
      <p className="lab-caption">
        Одна шкала для обоих запусков: 0-{maximum} попыток. A - исходный, Б -
        второй.
      </p>
      <div className="lab-analysis-bars">
        {categories.map((category, index) => (
          <button
            type="button"
            key={category}
            className="lab-analysis-bar-row"
            onClick={() => onPick(index)}
            aria-label={`${category}: запуск А ${left[index] ?? 0}, запуск Б ${right[index] ?? 0}. Выбрать диапазон`}
          >
            <span className="lab-analysis-bar-label">{category}</span>
            <span className="lab-analysis-pair">
              <span className="lab-analysis-track">
                <span
                  className="lab-analysis-fill lab-analysis-fill-a"
                  style={{ width: `${(100 * (left[index] ?? 0)) / maximum}%` }}
                />
              </span>
              <strong>A {left[index] ?? 0}</strong>
            </span>
            <span className="lab-analysis-pair">
              <span className="lab-analysis-track">
                <span
                  className="lab-analysis-fill lab-analysis-fill-b"
                  style={{ width: `${(100 * (right[index] ?? 0)) / maximum}%` }}
                />
              </span>
              <strong>Б {right[index] ?? 0}</strong>
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}
function runLabel(run: SavedRun) {
  return `${run.id.slice(0, 8)} · seed ${run.config.seed ?? "не задано"} · ${run.total} попыток`
}
function Summary({ label, data }: { label: string; data: RunSummary }) {
  return (
    <div className="lab-analysis-summary">
      <h4>
        {label} · {data.run_id.slice(0, 8)}
      </h4>
      <dl>
        <div>
          <dt>Выбрано попыток</dt>
          <dd>{data.attempts}</dd>
        </div>
        <div>
          <dt>Сумма</dt>
          <dd>{rub(data.amount_minor_total)}</dd>
        </div>
        <div>
          <dt>Мошеннические попытки по эталону</dt>
          <dd>{data.fraud_attempts}</dd>
        </div>
        <div>
          <dt>Метка неизвестна</dt>
          <dd>{data.unknown_labels}</dd>
        </div>
      </dl>
      {outcome(data.metrics.rules)}
    </div>
  )
}
function ThresholdChart({
  points,
  selected,
  onPick,
}: {
  points: ({ threshold: number } & Outcome)[]
  selected: number | null
  onPick: (value: number) => void
}) {
  return (
    <div className="lab-analysis-chart">
      <h4>Порог на сохранённых scores</h4>
      <p className="lab-caption">
        Каждая строка - расчёт на том же наборе. Шкала долей 0-100%; пропуски и
        ложные тревоги доступны числами. Выбор точки меняет поле варианта, новый
        расчёт запускается кнопкой.
      </p>
      <div className="lab-analysis-thresholds">
        {points.map((point) => (
          <button
            type="button"
            key={point.threshold}
            className="lab-analysis-threshold-row"
            data-selected={point.threshold === selected}
            onClick={() => onPick(point.threshold)}
            aria-label={`Порог ${point.threshold}: обнаружено ${point.counts.tp} из ${point.denominators.recall} мошеннических попыток; ложных тревог ${point.counts.fp} из ${point.denominators.false_positive_rate} обычных`}
          >
            <strong>{point.threshold.toFixed(3)}</strong>
            <span className="lab-analysis-threshold-pair">
              <span className="lab-analysis-track">
                <span
                  className="lab-analysis-fill lab-analysis-fill-a"
                  style={{ width: `${(point.rates.recall ?? 0) * 100}%` }}
                />
              </span>
              Найдено{" "}
              {point.rates.recall === null
                ? "нет знаменателя"
                : `${(point.rates.recall * 100).toFixed(1)}%`}
            </span>
            <span className="lab-analysis-threshold-pair">
              <span className="lab-analysis-track">
                <span
                  className="lab-analysis-fill lab-analysis-fill-b"
                  style={{
                    width: `${(point.rates.false_positive_rate ?? 0) * 100}%`,
                  }}
                />
              </span>
              Ложные{" "}
              {point.rates.false_positive_rate === null
                ? "нет знаменателя"
                : `${(point.rates.false_positive_rate * 100).toFixed(1)}%`}
            </span>
            <span>
              TP {point.counts.tp} · FP {point.counts.fp} · FN {point.counts.fn}
            </span>
          </button>
        ))}
      </div>
      <p className="lab-caption">
        Ложные тревоги - обычные переводы, которые вариант отметил как
        подозрительные. Нулевые знаменатели показаны как недоступные доли.
      </p>
    </div>
  )
}
function EventFacts({ row }: { row: EventRow }) {
  return (
    <dl className="lab-analysis-facts">
      <div>
        <dt>Время попытки</dt>
        <dd>{timestampLabel(row.event.occurred_at)}</dd>
      </div>
      <div>
        <dt>Сумма</dt>
        <dd>{rub(Number(row.event.money.amount_minor))}</dd>
      </div>
      <div>
        <dt>Новый получатель</dt>
        <dd>
          {row.event.recipient_new === null
            ? "Неизвестно"
            : row.event.recipient_new
              ? "Да"
              : "Нет"}
        </dd>
      </div>
      <div>
        <dt>Устройство изменилось</dt>
        <dd>
          {row.event.device_changed === null
            ? "Неизвестно"
            : row.event.device_changed
              ? "Да"
              : "Нет"}
        </dd>
      </div>
      <div>
        <dt>Правила при проверке</dt>
        <dd>
          {row.assessment.rules.flagged ? "Тревога" : "Без тревоги"}; сработало{" "}
          {row.assessment.rules.score}
        </dd>
      </div>
      <div>
        <dt>Score модели</dt>
        <dd>
          {row.assessment.model_score == null
            ? "Нет сохранённой оценки"
            : `${row.assessment.model_score} (не вероятность fraud)`}
        </dd>
      </div>
      <div>
        <dt>Платёж</dt>
        <dd>{row.payment_id ?? "Не создавался"}</dd>
      </div>
      <div>
        <dt>Эпизод</dt>
        <dd>{row.truth.episode_id ?? "Нет связи"}</dd>
      </div>
    </dl>
  )
}

type PendingSandbox = {
  idempotency_key: string
  body: Record<string, unknown>
  jobId?: string
  path?: string
  uncertain?: boolean
}
const sandboxStateText = (state: SandboxJob["state"]) =>
  ({
    queued: "В очереди",
    running: "Выполняется",
    succeeded: "Завершён",
    failed: "Ошибка",
    cancelled: "Отменён",
    interrupted: "Прерван: связь с worker потеряна",
  })[state]
export default function LabAnalysis({
  runs,
  userId,
  capabilities,
  selectionRequest,
}: {
  runs: SavedRun[]
  userId: string
  capabilities?: ReleaseCapabilities
  selectionRequest?: { id: string; sequence: number } | null
}) {
  const complete = useMemo(
    () => runs.filter((run) => run.state === "succeeded"),
    [runs]
  )
  const [leftChoice, setLeft] = useState("")
  const [rightChoice, setRight] = useState("")
  const appliedSelection = useRef<typeof selectionRequest>(null)
  const left = complete.some((run) => run.id === leftChoice)
    ? leftChoice
    : (complete[0]?.id ?? "")
  const right = complete.some((run) => run.id === rightChoice)
    ? rightChoice
    : ((complete[1] ?? complete[0])?.id ?? "")
  const actions = releaseActions(
    capabilities,
    "",
    left,
    complete.find((run) => run.id === left)?.world
  )
  const [draft, setDraft] = useState<AnalysisFilters>(empty)
  const [filters, setFilters] = useState<AnalysisFilters>(empty)
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const [passport, setPassport] = useState<Passport | null>(null)
  const [page, setPage] = useState<EventPage | null>(null)
  const [offset, setOffset] = useState(0)
  const [detail, setDetail] = useState<EventDetail | null>(null)
  const [pair, setPair] = useState<EventDetail | null>(null)
  const [episode, setEpisode] = useState<Episode | null>(null)
  const [graph, setGraph] = useState<ObservedGraph | null>(null)
  const [graphFocus, setGraphFocus] = useState("")
  const [graphAccount, setGraphAccount] = useState("")
  const [graphBusy, setGraphBusy] = useState(false)
  const [seriesChoice, setSeriesChoice] = useState("")
  const [error, setError] = useState("")
  const [loading, setLoading] = useState(false)
  const [revision, setRevision] = useState(0)
  const request = useRef(0)
  const activeRun = useRef(left)
  const eventRequest = useRef(latestRequest())
  const episodeRequest = useRef(latestRequest())
  const graphRequest = useRef(latestRequest())
  const queueRequest = useRef(latestRequest())
  const restoreRequest = useRef(latestRequest())
  useEffect(() => {
    activeRun.current = left
    eventRequest.current.invalidate()
    episodeRequest.current.invalidate()
    graphRequest.current.invalidate()
    queueRequest.current.invalidate()
    restoreRequest.current.invalidate()
  }, [left])
  const [basis, setBasis] = useState<"rules" | "ml" | "hybrid">("rules")
  const [enabled, setEnabled] = useState(ruleIds)
  const [hiddenSignals, setHiddenSignals] = useState<string[]>([])
  const [amount, setAmount] = useState("5000")
  const [velocity, setVelocity] = useState("3")
  const [threshold, setThreshold] = useState("0.5")
  const [sandbox, setSandbox] = useState<SandboxResult | null>(null)
  const [sandboxJob, setSandboxJob] = useState<SandboxJob | null>(null)
  const [sandboxHistory, setSandboxHistory] = useState<SandboxJob[]>([])
  const [pendingSandbox, setPendingSandbox] = useState<PendingSandbox | null>(
    null
  )
  const [sandboxError, setSandboxError] = useState("")
  const [sandboxBusy, setSandboxBusy] = useState(false)
  const sandboxFlight = useRef(false)
  const [sandboxDirty, setSandboxDirty] = useState(false)
  const sandboxDraftRevision = useRef(0)
  const [capacity, setCapacity] = useState("20")
  const [order, setOrder] = useState<"arrival" | "score">("arrival")
  const [cutoff, setCutoff] = useState("")
  const [queue, setQueue] = useState<QueueResult | null>(null)
  const [queueError, setQueueError] = useState("")
  const [queueBusy, setQueueBusy] = useState(false)
  useEffect(() => {
    if (!left || !right) return
    const controller = new AbortController()
    const id = ++request.current
    const query = analysisQuery(filters)
    const tail = query.toString()
    queueMicrotask(() => {
      if (controller.signal.aborted) return
      setComparison(null)
      setPassport(null)
      setPage(null)
      setDetail(null)
      setPair(null)
      setEpisode(null)
      setGraph(null)
      setGraphFocus("")
      setGraphBusy(false)
      setQueue(null)
      setQueueBusy(false)
      graphRequest.current.invalidate()
      queueRequest.current.invalidate()
      setLoading(true)
      setError("")
    })
    void Promise.all([
      api<Comparison>(
        `/api/lab/compare/?left=${encodeURIComponent(left)}&right=${encodeURIComponent(right)}${tail ? `&${tail}` : ""}`,
        undefined,
        controller.signal
      ),
      api<Passport>(
        `/api/lab/runs/${left}/passport/`,
        undefined,
        controller.signal
      ),
      api<EventPage>(
        `/api/lab/runs/${left}/events/?offset=${offset}&limit=50${tail ? `&${tail}` : ""}`,
        undefined,
        controller.signal
      ),
    ])
      .then(([nextComparison, nextPassport, nextPage]) => {
        if (id !== request.current || controller.signal.aborted) return
        setComparison(nextComparison)
        setPassport(nextPassport)
        setPage(nextPage)
      })
      .catch((cause) => {
        if (id === request.current && !controller.signal.aborted)
          setError(errorMessage(cause))
      })
      .finally(() => {
        if (id === request.current && !controller.signal.aborted)
          setLoading(false)
      })
    return () => controller.abort()
  }, [left, right, filters, offset, revision])
  const query = useMemo(() => {
    try {
      return analysisQuery(filters).toString()
    } catch {
      return ""
    }
  }, [filters])
  const exportUrl = left
    ? `/api/lab/runs/${left}/events/?export=csv${query ? `&${query}` : ""}`
    : ""
  const sandboxStorageKey = `safeflow.lab.sandbox:${userId}:${left}`
  async function downloadEvents() {
    if (!exportUrl) return
    try {
      const response = await bankFetch(exportUrl)
      if (!response.ok) throw new Error("Не удалось скачать CSV. Проверьте сессию и повторите запрос.")
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement("a")
      link.href = url
      link.download = `lab-${left}-events.csv`
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }
  const restoreSandboxInputs = useCallback((job: SandboxJob) => {
    sandboxDraftRevision.current += 1
    const config = job.config
    const rules = config.rules as {
      enabled?: string[]
      amount_threshold_rub?: number
      velocity_count_1h?: number
    } | null
    if (
      config.basis === "rules" ||
      config.basis === "ml" ||
      config.basis === "hybrid"
    )
      setBasis(config.basis)
    setEnabled(Array.isArray(rules?.enabled) ? rules.enabled : ruleIds)
    setAmount(String(rules?.amount_threshold_rub ?? 5000))
    setVelocity(String(rules?.velocity_count_1h ?? 3))
    setThreshold(String(config.threshold ?? 0.5))
    setHiddenSignals(
      Array.isArray(config.hidden_signals) ? config.hidden_signals : []
    )
  }, [])
  useEffect(() => {
    if (!left) return
    let alive = true
    const draftRevision = sandboxDraftRevision.current
    queueMicrotask(() => {
      if (alive) {
        setSandbox(null)
        setSandboxJob(null)
        setSandboxHistory([])
        setSandboxBusy(false)
        setSandboxDirty(false)
      }
    })
    let pending: PendingSandbox | null = null
    try {
      pending = JSON.parse(
        sessionStorage.getItem(sandboxStorageKey) ?? "null"
      ) as PendingSandbox | null
      if (pending) pending.uncertain = true
    } catch {
      sessionStorage.removeItem(sandboxStorageKey)
    }
    queueMicrotask(() => {
      if (alive) setPendingSandbox(pending)
    })
    void api<SandboxJob[]>(`/api/lab/runs/${left}/sandboxes/`)
      .then((history) => {
        if (!alive) return
        setSandboxHistory(history)
        const saved = pending?.jobId
          ? history.find((job) => job.id === pending.jobId)
          : history[0]
        if (saved) {
          setSandboxJob(saved)
          setSandbox(saved.result)
          setSandboxError(
            saved.state === "failed" ? labFailureMessage(saved.error) : ""
          )
          if (sandboxDraftRevision.current === draftRevision)
            restoreSandboxInputs(saved)
          else setSandboxDirty(true)
        }
      })
      .catch((cause) => {
        if (alive) setSandboxError(errorMessage(cause))
      })
    return () => {
      alive = false
    }
  }, [left, sandboxStorageKey, restoreSandboxInputs])
  const pollingSandboxId =
    sandboxJob && ["queued", "running"].includes(sandboxJob.state)
      ? sandboxJob.id
      : null
  useEffect(() => {
    if (!pollingSandboxId) return
    const id = pollingSandboxId
    const source = left
    const abort = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const saved = await api<SandboxJob>(
          `/api/lab/sandbox/${id}/`,
          undefined,
          abort.signal
        )
        if (abort.signal.aborted || activeRun.current !== source) return
        setSandboxJob(saved)
        setSandbox(saved.result)
        setSandboxHistory((current) => [
          saved,
          ...current.filter((row) => row.id !== saved.id),
        ])
        setSandboxError(
          saved.state === "failed" ? labFailureMessage(saved.error) : ""
        )
        if (["queued", "running"].includes(saved.state))
          timer = setTimeout(() => void poll(), 1000)
      } catch (cause) {
        if (abort.signal.aborted) return
        setSandboxError(errorMessage(cause))
        timer = setTimeout(() => void poll(), 3000)
      }
    }
    timer = setTimeout(() => void poll(), 500)
    return () => {
      abort.abort()
      clearTimeout(timer)
    }
  }, [pollingSandboxId, left])
  async function showEvent(eventId: string, asPair = false) {
    const runId = left
    setError("")
    await eventRequest.current.run(
      api<EventDetail>(
        `/api/lab/runs/${runId}/events/${encodeURIComponent(eventId)}/`
      ),
      (row) => {
        if (runId !== activeRun.current) return
        if (asPair) setPair(row)
        else {
          setDetail(row)
          setPair(null)
        }
      },
      (cause) => setError(errorMessage(cause))
    )
  }
  async function showEpisode(episodeId: string) {
    const runId = left
    setError("")
    await episodeRequest.current.run(
      api<Episode>(
        `/api/lab/runs/${runId}/episodes/${encodeURIComponent(episodeId)}/`
      ),
      (data) => {
        if (runId === activeRun.current) setEpisode(data)
      },
      (cause) => setError(errorMessage(cause))
    )
  }
  async function showGraph(focus = graphFocus) {
    const runId = left
    if (!focus) {
      setError("Сначала выберите операцию для просмотра связей.")
      return
    }
    setGraphBusy(true)
    setError("")
    await graphRequest.current.run(
      api<ObservedGraph>(
        `/api/lab/runs/${runId}/graph/?focus_event=${encodeURIComponent(focus)}${query ? `&${query}` : ""}`
      ),
      (data) => {
        if (runId === activeRun.current) setGraph(data)
      },
      (cause) => setError(errorMessage(cause)),
      () => setGraphBusy(false)
    )
  }
  function applyFilters(next: AnalysisFilters) {
    try {
      analysisQuery(next)
      graphRequest.current.invalidate()
      queueRequest.current.invalidate()
      setGraph(null)
      setQueue(null)
      setGraphBusy(false)
      setQueueBusy(false)
      setComparison(null)
      setPage(null)
      setDraft(next)
      setFilters({ ...next })
      setOffset(0)
      setError("")
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }
  const chooseLeft = useCallback((id: string) => {
    if (id === activeRun.current) return
    activeRun.current = id
    eventRequest.current.invalidate()
    episodeRequest.current.invalidate()
    graphRequest.current.invalidate()
    queueRequest.current.invalidate()
    restoreRequest.current.invalidate()
    setComparison(null)
    setPassport(null)
    setPage(null)
    setDetail(null)
    setPair(null)
    setEpisode(null)
    setGraph(null)
    setQueue(null)
    setSandbox(null)
    setSandboxJob(null)
    setLeft(id)
    setOffset(0)
  }, [])
  useEffect(() => {
    if (
      !selectionRequest ||
      selectionRequest === appliedSelection.current ||
      !complete.some((run) => run.id === selectionRequest.id)
    )
      return
    let active = true
    queueMicrotask(() => {
      if (!active) return
      appliedSelection.current = selectionRequest
      chooseLeft(selectionRequest.id)
      focusLabSection("lab-analysis-comparison")
    })
    return () => {
      active = false
    }
  }, [selectionRequest, complete, chooseLeft])
  function markSandboxDirty() {
    sandboxDraftRevision.current += 1
    restoreRequest.current.invalidate()
    setSandboxDirty(true)
  }
  async function runSandbox(retryId?: string) {
    if (sandboxFlight.current || !actions.sandboxRules) return
    sandboxFlight.current = true
    setSandboxError("")
    setSandboxBusy(true)
    const source = left
    const draftRevision = sandboxDraftRevision.current
    try {
      const body =
        pendingSandbox?.body ??
        (retryId
          ? {}
          : sandboxBody({
              basis,
              amount,
              velocity,
              threshold,
              enabled,
              hiddenSignals,
            }))
      const pending = pendingSandbox ?? {
        idempotency_key: crypto.randomUUID(),
        body,
        path: retryId
          ? `/api/lab/sandbox/${retryId}/retry/`
          : `/api/lab/runs/${source}/sandbox/`,
        uncertain: false,
      }
      sessionStorage.setItem(
        sandboxStorageKey,
        JSON.stringify({ ...pending, uncertain: true })
      )
      setPendingSandbox(pending)
      const result = await api<SandboxJob>(
        pending.path ?? `/api/lab/runs/${source}/sandbox/`,
        {
          ...body,
          idempotency_key: pending.idempotency_key,
        }
      )
      if (source === activeRun.current) {
        setSandboxJob(result)
        setSandbox(result.result)
        setSandboxDirty(sandboxDraftRevision.current !== draftRevision)
        setSandboxHistory((current) => [
          result,
          ...current.filter((job) => job.id !== result.id),
        ])
        setPendingSandbox(null)
      }
      sessionStorage.removeItem(sandboxStorageKey)
    } catch (cause) {
      if (
        !pendingSandbox?.uncertain &&
        cause instanceof ApiError &&
        cause.status >= 400 &&
        cause.status < 500 &&
        cause.status !== 409
      ) {
        sessionStorage.removeItem(sandboxStorageKey)
        if (source === activeRun.current) setPendingSandbox(null)
      } else if (source === activeRun.current) {
        setPendingSandbox((current) =>
          current ? { ...current, uncertain: true } : current
        )
      }
      if (source === activeRun.current) setSandboxError(errorMessage(cause))
    } finally {
      sandboxFlight.current = false
      if (source === activeRun.current) setSandboxBusy(false)
    }
  }
  async function cancelSandbox() {
    if (!sandboxJob || !actions.sandboxRules) return
    const job = sandboxJob
    setSandboxBusy(true)
    try {
      const saved = await api<SandboxJob>(
        `/api/lab/sandbox/${job.id}/cancel/`,
        {}
      )
      if (saved.run_id === activeRun.current) {
        setSandboxJob(saved)
        setSandbox(saved.result)
        setSandboxHistory((current) => [
          saved,
          ...current.filter((row) => row.id !== saved.id),
        ])
      }
    } catch (cause) {
      if (job.run_id === activeRun.current) setSandboxError(errorMessage(cause))
    } finally {
      if (job.run_id === activeRun.current) setSandboxBusy(false)
    }
  }
  async function restoreSandbox(id: string) {
    setSandboxError("")
    await restoreRequest.current.run(
      api<SandboxJob>(`/api/lab/sandbox/${id}/`),
      (saved) => {
        if (saved.run_id !== activeRun.current) return
        setSandboxJob(saved)
        setSandbox(saved.result)
        restoreSandboxInputs(saved)
        setSandboxError(
          saved.state === "failed" ? labFailureMessage(saved.error) : ""
        )
        setSandboxDirty(false)
      },
      (cause) => setSandboxError(errorMessage(cause))
    )
  }
  async function runQueue() {
    if (!actions.privateCompute || !actions.runWrite) return
    setQueueError("")
    setQueueBusy(true)
    const source = left
    const number = Number(capacity)
    if (!Number.isInteger(number) || number < 0) {
      setQueueError("Вместимость должна быть целым числом от 0.")
      setQueueBusy(false)
      return
    }
    await queueRequest.current.run(
      api<QueueResult>(`/api/lab/runs/${source}/queue/`, {
        capacity: number,
        order,
        cutoff: cutoff ? analysisQuery({ to: cutoff }).get("to") : null,
      }),
      (result) => {
        if (source === activeRun.current) setQueue(result)
      },
      (cause) => setQueueError(errorMessage(cause)),
      () => setQueueBusy(false)
    )
  }
  const days = comparison
    ? [
        ...new Set([
          ...Object.keys(comparison.left.days),
          ...Object.keys(comparison.right.days),
        ]),
      ].sort()
    : []
  const buckets = comparison?.left.amount_buckets ?? []
  const graphEdges =
    graph?.edges.filter(
      (edge) =>
        !graphAccount ||
        edge.source.includes(graphAccount) ||
        edge.target.includes(graphAccount)
    ) ?? []
  const seriesIds = [
    ...new Set(
      runs.map((run) => run.config.series_id).filter((id): id is string => !!id)
    ),
  ]
  const activeSeriesId = seriesIds.includes(seriesChoice)
    ? seriesChoice
    : seriesIds[0]
  const series = activeSeriesId ? summarizeSeries(runs, activeSeriesId) : null
  function downloadReport() {
    if (!comparison || !passport) return
    try {
      const report = buildLabReport({
        generatedAt: new Date().toISOString(),
        comparison,
        passport,
        filters,
        eventPage: page,
        selectedEvent: detail,
        pairedEvent: pair,
        episode,
        sandbox,
        sandboxDirty,
        queue,
        graph,
      })
      const objectUrl = URL.createObjectURL(
        new Blob([JSON.stringify(report, null, 2)], {
          type: "application/json",
        })
      )
      const link = document.createElement("a")
      link.href = objectUrl
      link.download = `lab-report-${left.slice(0, 8)}-${right.slice(0, 8)}.json`
      document.body.append(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(objectUrl), 0)
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }
  return (
    <section className="lab-analysis" aria-label="Анализ сохранённых запусков">
      {series && (
        <Card id="lab-analysis-series">
          <CardHeader>
            <CardTitle>Серия одного параметра</CardTitle>
            <CardDescription>
              Отдельные запуски одной сохранённой серии. Диапазоны показывают
              разброс по повторным seed, а не эффект одного события или качество
              на финальной проверке.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Field>
              <FieldLabel htmlFor="series-result-choice">Серия</FieldLabel>
              <NativeSelect
                id="series-result-choice"
                value={activeSeriesId}
                onChange={(event) => setSeriesChoice(event.target.value)}
              >
                {seriesIds.map((id) => (
                  <NativeSelectOption key={id} value={id}>
                    {id.slice(0, 12)}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <p role="status">
              {series.complete
                ? "Все повторы завершены."
                : "Серия ещё не полная; диапазоны относятся только к завершённым повторам."}{" "}
              Менялся параметр:{" "}
              {settingName[series.parameter] ??
                series.parameter.replaceAll("_", " ")}
              .
            </p>
            <div className="lab-analysis-series-grid">
              {series.groups.map((group) => (
                <div
                  className="lab-analysis-series-item"
                  key={String(group.value)}
                >
                  <h4>{String(group.value)}</h4>
                  <p>
                    {group.completed} из {group.planned} повторов завершено
                  </p>
                  <div className="lab-analysis-range-label">
                    Обнаруженные мошеннические попытки:{" "}
                    {group.recallRange
                      ? `${(group.recallRange[0] * 100).toFixed(1)}-${(group.recallRange[1] * 100).toFixed(1)}%`
                      : "нет подходящего знаменателя"}
                  </div>
                  <div className="lab-analysis-range-track" aria-hidden="true">
                    {group.recallRange && (
                      <span
                        style={{
                          left: `${group.recallRange[0] * 100}%`,
                          width: `${Math.max(1, (group.recallRange[1] - group.recallRange[0]) * 100)}%`,
                        }}
                      />
                    )}
                  </div>
                  <p className="lab-caption">
                    Шкала 0-100%. Ложных тревог:{" "}
                    {group.falseAlertsRange
                      ? `${group.falseAlertsRange[0]}-${group.falseAlertsRange[1]}`
                      : "нет результата"}
                    .
                  </p>
                  <div className="lab-analysis-actions">
                    {group.runIds.map((id) => (
                      <Button
                        key={id}
                        variant="link"
                        onClick={() => {
                          chooseLeft(id)
                          document
                            .getElementById("lab-analysis-comparison")
                            ?.scrollIntoView({ behavior: "auto" })
                        }}
                      >
                        Запуск {id.slice(0, 8)}
                      </Button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
            <p className="lab-caption">
              Количество тревог и доли сравниваются только вместе с размером и
              составом набора. Один seed не гарантирует парное соответствие
              событий при изменении настройки.
            </p>
          </CardContent>
        </Card>
      )}
      <Card id="lab-analysis-comparison">
        <CardHeader>
          <CardTitle>Сравнение сохранённых потоков</CardTitle>
          <CardDescription>
            Только завершённые запуски. Графики и таблица используют один срез;
            шкалы общие. Сравнение групп не означает, что отдельные строки
            образуют пары.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {!complete.length ? (
            <p>
              Завершённых потоков пока нет. После сохранения полного результата
              здесь появятся паспорт и сравнение.
            </p>
          ) : (
            <>
              <FieldGroup className="lab-analysis-controls">
                <Field>
                  <FieldLabel htmlFor="analysis-left">Запуск А</FieldLabel>
                  <NativeSelect
                    id="analysis-left"
                    value={left}
                    onChange={(event) => {
                      chooseLeft(event.target.value)
                    }}
                  >
                    {complete.map((run) => (
                      <NativeSelectOption key={run.id} value={run.id}>
                        {runLabel(run)}
                      </NativeSelectOption>
                    ))}
                  </NativeSelect>
                </Field>
                <Field>
                  <FieldLabel htmlFor="analysis-right">Запуск Б</FieldLabel>
                  <NativeSelect
                    id="analysis-right"
                    value={right}
                    onChange={(event) => {
                      if (event.target.value === right) return
                      setComparison(null)
                      setRight(event.target.value)
                      setOffset(0)
                    }}
                  >
                    {complete.map((run) => (
                      <NativeSelectOption key={run.id} value={run.id}>
                        {runLabel(run)}
                      </NativeSelectOption>
                    ))}
                  </NativeSelect>
                </Field>
              </FieldGroup>
              <div
                className="lab-analysis-context"
                aria-label="Выбранные запуски"
                role="status"
              >
                <span>
                  <strong>А</strong>{" "}
                  {runLabel(complete.find((run) => run.id === left)!)}
                </span>
                <span>
                  <strong>Б</strong>{" "}
                  {runLabel(complete.find((run) => run.id === right)!)}
                </span>
                <small>Разбор событий и песочница используют запуск А.</small>
              </div>
              <details className="lab-analysis-disclosure">
                <summary>
                  Срез сравнения ·{" "}
                  {Object.values(filters).some(
                    (value) => value !== undefined && value !== ""
                  )
                    ? "фильтры применены"
                    : "все попытки"}
                </summary>
                <div className="lab-analysis-filters">
                  <Field>
                    <FieldLabel htmlFor="analysis-from">С даты, UTC</FieldLabel>
                    <Input
                      id="analysis-from"
                      type="date"
                      value={draft.from ?? ""}
                      onChange={(event) =>
                        setDraft({ ...draft, from: event.target.value })
                      }
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="analysis-to">По дату, UTC</FieldLabel>
                    <Input
                      id="analysis-to"
                      type="date"
                      value={draft.to ?? ""}
                      onChange={(event) =>
                        setDraft({ ...draft, to: event.target.value })
                      }
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="analysis-amount-min">
                      Сумма от, ₽
                    </FieldLabel>
                    <Input
                      id="analysis-amount-min"
                      inputMode="decimal"
                      value={draft.amountMinRub ?? ""}
                      onChange={(event) =>
                        setDraft({ ...draft, amountMinRub: event.target.value })
                      }
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="analysis-amount-max">
                      Сумма до, ₽
                    </FieldLabel>
                    <Input
                      id="analysis-amount-max"
                      inputMode="decimal"
                      value={draft.amountMaxRub ?? ""}
                      onChange={(event) =>
                        setDraft({ ...draft, amountMaxRub: event.target.value })
                      }
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="analysis-scenario">
                      Сценарий
                    </FieldLabel>
                    <NativeSelect
                      id="analysis-scenario"
                      value={draft.scenario ?? ""}
                      onChange={(event) =>
                        setDraft({ ...draft, scenario: event.target.value })
                      }
                    >
                      <NativeSelectOption value="">Все</NativeSelectOption>
                      {Object.entries(scenarioName)
                        .filter(([key]) => key !== "unknown")
                        .map(([key, name]) => (
                          <NativeSelectOption key={key} value={key}>
                            {name}
                          </NativeSelectOption>
                        ))}
                    </NativeSelect>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="analysis-decision">
                      Решение правил
                    </FieldLabel>
                    <NativeSelect
                      id="analysis-decision"
                      value={draft.decision ?? ""}
                      onChange={(event) =>
                        setDraft({ ...draft, decision: event.target.value })
                      }
                    >
                      <NativeSelectOption value="">Все</NativeSelectOption>
                      <NativeSelectOption value="flagged">
                        Тревога
                      </NativeSelectOption>
                      <NativeSelectOption value="unflagged">
                        Без тревоги
                      </NativeSelectOption>
                    </NativeSelect>
                  </Field>
                  <div className="lab-analysis-actions">
                    <Button onClick={() => applyFilters(draft)}>
                      Применить срез
                    </Button>
                    <Button
                      variant="outline"
                      onClick={() => applyFilters(empty)}
                    >
                      Сбросить
                    </Button>
                    <Button
                      variant="outline"
                      onClick={() => setRevision((value) => value + 1)}
                    >
                      Обновить
                    </Button>
                  </div>
                </div>
              </details>
              {error && (
                <Alert variant="destructive" role="alert">
                  <AlertTitle>Анализ недоступен</AlertTitle>
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
              {loading && (
                <p role="status">Загружаем сохранённые результаты…</p>
              )}
              {comparison && (
                <>
                  {left === right && (
                    <Alert>
                      <AlertTitle>Выбран один запуск дважды</AlertTitle>
                      <AlertDescription>
                        Выберите другой запуск Б, чтобы увидеть различия.
                      </AlertDescription>
                    </Alert>
                  )}
                  {(!comparison.compatible.generator ||
                    !comparison.compatible.filter_basis) && (
                    <Alert>
                      <AlertTitle>Ограниченная сопоставимость</AlertTitle>
                      <AlertDescription>
                        Версия генератора или основа фильтра различается. Числа
                        показаны отдельно, причинный вывод по разнице
                        недопустим.
                      </AlertDescription>
                    </Alert>
                  )}
                  <p className="lab-caption">
                    Версия А: {comparison.left.generator ?? "не указана"};
                    версия Б: {comparison.right.generator ?? "не указана"}.
                    Назначение данных: А{" "}
                    {roleName[comparison.left.data_role ?? ""] ?? "не указано"},
                    Б{" "}
                    {roleName[comparison.right.data_role ?? ""] ?? "не указано"}
                    . Парное соответствие событий:{" "}
                    {comparison.paired_events
                      ? "подтверждено"
                      : "не подтверждено"}
                    .
                  </p>
                  {comparison.warnings.length > 0 && (
                    <p className="lab-caption">
                      Ограничения сравнения:{" "}
                      {comparison.warnings.map(warningText).join(" ")}
                    </p>
                  )}
                  <Button variant="outline" onClick={downloadReport}>
                    Скачать отчёт анализа (JSON)
                  </Button>
                  <p className="lab-caption">
                    Отчёт содержит текущие фильтры, сохранённые числовые
                    источники графиков и выбранный разбор. Таблица событий
                    включается только в объёме открытой страницы; полный срез
                    доступен отдельным CSV.
                  </p>
                  <div className="lab-analysis-two">
                    <Summary label="А" data={comparison.left} />
                    <Summary label="Б" data={comparison.right} />
                  </div>
                  <div className="lab-analysis-review-route">
                    <Button
                      variant="outline"
                      disabled={!page || page.run_id !== left}
                      aria-controls="lab-analysis-events"
                      onClick={() => focusLabSection("lab-analysis-events")}
                    >
                      Разобрать ошибки запуска А
                    </Button>
                    <p className="lab-caption">
                      Перейдите к операциям и сопоставьте эталон генератора с
                      решением правил. Для разбора Б сначала выберите его как А.
                    </p>
                  </div>
                  <details className="lab-analysis-disclosure">
                    <summary>Настройки А и Б</summary>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Настройка</TableHead>
                          <TableHead>А</TableHead>
                          <TableHead>Б</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {[
                          "n",
                          "seed",
                          "fraud_ratio",
                          "fraud_scenario",
                          "ato_fraction",
                          "duration_days",
                          "clients",
                          "mode",
                        ].map((key) => (
                          <TableRow key={key}>
                            <TableCell>{settingName[key]}</TableCell>
                            <TableCell>
                              {configurationText(
                                key,
                                comparison.left.config[key]
                              )}
                            </TableCell>
                            <TableCell>
                              {configurationText(
                                key,
                                comparison.right.config[key]
                              )}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </details>
                  <p className="lab-caption">
                    Разница наблюдаемых количеств может быть связана с размером
                    или настройками потока. При нескольких изменениях нельзя
                    приписать результат одному параметру.
                  </p>
                  <div className="lab-analysis-two">
                    <BarChart
                      title="Попытки по дням, UTC"
                      categories={days.map(dayLabel)}
                      left={days.map((day) => comparison.left.days[day] ?? 0)}
                      right={days.map((day) => comparison.right.days[day] ?? 0)}
                      onPick={(index) =>
                        applyFilters({
                          ...filters,
                          from: days[index],
                          to: days[index],
                        })
                      }
                    />
                    <BarChart
                      title="Распределение сумм"
                      categories={buckets.map(
                        (bucket) =>
                          `${rub(bucket.min_minor)}-${bucket.max_minor === null ? "выше" : rub(bucket.max_minor)}`
                      )}
                      left={buckets.map((bucket) => bucket.count)}
                      right={comparison.right.amount_buckets.map(
                        (bucket) => bucket.count
                      )}
                      onPick={(index) =>
                        applyFilters({
                          ...filters,
                          amountMinRub: String(buckets[index].min_minor / 100),
                          amountMaxRub:
                            buckets[index].max_minor === null
                              ? ""
                              : String((buckets[index].max_minor - 1) / 100),
                        })
                      }
                    />
                  </div>
                </>
              )}
            </>
          )}
        </CardContent>
      </Card>
      {passport && (
        <details className="lab-analysis-passport">
          <summary>
            <span>Паспорт набора А · {left.slice(0, 8)}</span>
            <small>
              {[
                passport.checks.complete,
                passport.checks.hash_valid,
                passport.checks.aligned,
                passport.checks.structure_valid,
              ].every((value) => value === true)
                ? "Целостность проверена"
                : "Целостность не полностью подтверждена"}
              {passport.checks.problem_count > 0 &&
                ` · проблем: ${passport.checks.problem_count}`}
              {passport.warnings.length > 0 &&
                ` · ограничений: ${passport.warnings.length}`}
            </small>
          </summary>
          <CardContent>
            <p className="lab-caption">
              Заданные и фактические значения. Истина генератора доступна только
              в исследовательском разборе.
            </p>
            <p className="lab-caption">
              Проверка сохранённой целостности:{" "}
              {passport.checks.hash_scope === "events_truth_assessments"
                ? "события, эталон и оценки"
                : "только события; для эталона и оценок исторические хеши отсутствуют"}
              .
            </p>
            <div className="lab-analysis-two">
              <div>
                <h4>Задано</h4>
                <dl className="lab-analysis-facts">
                  {Object.entries(passport.configured).map(([key, value]) => (
                    <div key={key}>
                      <dt>{settingName[key] ?? key}</dt>
                      <dd>{configurationText(key, value)}</dd>
                    </div>
                  ))}
                </dl>
              </div>
              <div>
                <h4>Получилось</h4>
                <dl className="lab-analysis-facts">
                  <div>
                    <dt>Попытки</dt>
                    <dd>{passport.actual.attempts}</dd>
                  </div>
                  <div>
                    <dt>Мошеннические попытки</dt>
                    <dd>{passport.actual.fraud_attempts}</dd>
                  </div>
                  <div>
                    <dt>Эпизоды</dt>
                    <dd>{passport.actual.episodes}</dd>
                  </div>
                  <div>
                    <dt>Неизвестные метки</dt>
                    <dd>{passport.actual.unknown_labels}</dd>
                  </div>
                  <div>
                    <dt>Период</dt>
                    <dd>
                      {timestampLabel(passport.actual.period.from)} -{" "}
                      {timestampLabel(passport.actual.period.to)}
                    </dd>
                  </div>
                  {Object.entries(passport.actual.by_scenario).map(
                    ([key, value]) => (
                      <div key={key}>
                        <dt>{scenarioName[key] ?? key}</dt>
                        <dd>{value}</dd>
                      </div>
                    )
                  )}
                </dl>
              </div>
            </div>
            <p className="lab-caption">
              Полнота, хеш и соответствие строк:{" "}
              {[
                passport.checks.complete,
                passport.checks.hash_valid,
                passport.checks.aligned,
                passport.checks.structure_valid,
              ].every((value) => value === true)
                ? "проверены"
                : "не все подтверждены"}
              . Проблемных событий: {passport.checks.problem_count}. Неизвестные
              сигналы: {JSON.stringify(passport.actual.unknown_signals)}.
            </p>
            {passport.problem_events.length > 0 && (
              <details>
                <summary>
                  Проблемные события ({passport.checks.problem_count})
                </summary>
                <div className="lab-analysis-changes">
                  {passport.problem_events.map((problem, index) => (
                    <Button
                      key={`${problem.event_id}:${problem.reason}:${index}`}
                      variant="link"
                      onClick={() => void showEvent(problem.event_id)}
                    >
                      {problem.event_id.slice(0, 8)} · {problem.reason}
                    </Button>
                  ))}
                </div>
                {passport.problem_events_truncated && (
                  <p>Список ограничен первыми 500 проблемами.</p>
                )}
              </details>
            )}
            {passport.warnings.length > 0 && (
              <p role="status">
                Ограничения: {passport.warnings.map(warningText).join(" ")}
              </p>
            )}
            <details>
              <summary>Полный manifest</summary>
              <pre className="lab-analysis-json">
                {JSON.stringify(passport.manifest, null, 2)}
              </pre>
            </details>
          </CardContent>
        </details>
      )}
      {page && (
        <Card id="lab-analysis-events" tabIndex={-1}>
          <CardHeader>
            <CardTitle>Операции запуска А · {left.slice(0, 8)}</CardTitle>
            <CardDescription>
              В текущем срезе {page.selected} из {page.total}; показаны{" "}
              {page.rows.length} начиная с {page.offset + 1}. Экспорт использует
              те же фильтры и все строки среза.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <p className="lab-caption">
              Здесь весь текущий срез А; отдельного фильтра FP/FN нет. Для
              проверки ошибки откройте операцию и сопоставьте эталон генератора
              с сохранённым решением правил.
            </p>
            <div className="lab-analysis-actions">
              <button type="button" className="lab-analysis-export" disabled={!exportUrl} onClick={downloadEvents}>
                Скачать CSV текущего среза
              </button>
              <Button
                variant="outline"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - 50))}
              >
                Назад
              </Button>
              <Button
                variant="outline"
                disabled={offset + 50 >= page.selected}
                onClick={() => setOffset(offset + 50)}
              >
                Далее
              </Button>
            </div>
            {page.rows.length === 0 ? (
              <p>В этом срезе операций нет.</p>
            ) : (
              <div className="lab-analysis-table-wrap">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>№ / событие</TableHead>
                      <TableHead>Время</TableHead>
                      <TableHead>Сумма</TableHead>
                      <TableHead>Сценарий</TableHead>
                      <TableHead>Правила</TableHead>
                      <TableHead>Эпизод</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {page.rows.map((row) => (
                      <TableRow key={row.event.event_id}>
                        <TableCell>
                          <Button
                            variant="link"
                            onClick={() => void showEvent(row.event.event_id)}
                          >
                            {row.position + 1} ·{" "}
                            {row.event.event_id.slice(0, 8)}
                          </Button>
                        </TableCell>
                        <TableCell>
                          {timestampLabel(row.event.occurred_at)}
                        </TableCell>
                        <TableCell>
                          {rub(Number(row.event.money.amount_minor))}
                        </TableCell>
                        <TableCell>
                          {scenarioName[row.truth.scenario] ??
                            row.truth.scenario}
                        </TableCell>
                        <TableCell>
                          {row.assessment.rules.flagged
                            ? "Тревога"
                            : "Без тревоги"}
                        </TableCell>
                        <TableCell>
                          {row.truth.episode_id?.slice(0, 8) ?? "-"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
      )}
      {detail && (
        <Card>
          <CardHeader>
            <CardTitle>
              Разбор события {detail.event.event_id.slice(0, 8)}
            </CardTitle>
            <CardDescription>
              Сохранённые наблюдения и решение на момент проверки отдельно от
              исследовательской метки.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <EventFacts row={detail} />
            <details>
              <summary>Основания правил и доступные признаки</summary>
              <pre className="lab-analysis-json">
                {JSON.stringify(
                  {
                    reasons: detail.assessment.rules.reasons,
                    features: detail.assessment.features,
                  },
                  null,
                  2
                )}
              </pre>
            </details>
            <details>
              <summary>
                Эталон генератора - только исследовательский разбор
              </summary>
              <p>
                {scenarioName[detail.truth.scenario] ?? detail.truth.scenario};
                метка:{" "}
                {detail.truth.is_fraud === null
                  ? "неизвестна"
                  : detail.truth.is_fraud
                    ? "fraud"
                    : "обычная попытка"}
                . Заключение аналитика не заменяет этот эталон.
              </p>
            </details>
            <div className="lab-analysis-actions">
              <Button
                variant="outline"
                onClick={() => {
                  eventRequest.current.invalidate()
                  setDetail(null)
                }}
              >
                К таблице
              </Button>
              {detail.context?.previous?.map((row) => (
                <Button
                  key={row.event.event_id}
                  variant="outline"
                  onClick={() => void showEvent(row.event.event_id)}
                >
                  Предыдущее
                </Button>
              ))}
              {detail.context?.next?.map((row) => (
                <Button
                  key={row.event.event_id}
                  variant="outline"
                  onClick={() => void showEvent(row.event.event_id)}
                >
                  Следующее
                </Button>
              ))}
            </div>
            {detail.truth.episode_id && (
              <Button
                variant="outline"
                onClick={() => void showEpisode(detail.truth.episode_id!)}
              >
                Эпизод {detail.truth.episode_id.slice(0, 8)}
              </Button>
            )}
            <p className="lab-caption">
              Для пары выберите обычную операцию вручную в таблице. Похожесть не
              установлена автоматически.
            </p>
            {page?.rows
              .filter(
                (row) =>
                  row.truth.scenario === "legitimate" &&
                  row.event.event_id !== detail.event.event_id
              )
              .slice(0, 10)
              .map((row) => (
                <Button
                  key={row.event.event_id}
                  variant="link"
                  onClick={() => void showEvent(row.event.event_id, true)}
                >
                  Сравнить с обычной №{row.position + 1}
                </Button>
              ))}
            {pair && (
              <div className="lab-analysis-pair-detail">
                <h4>Выбранная вручную обычная операция</h4>
                <EventFacts row={pair} />
                <p className="lab-caption">
                  Это сопоставление наблюдений, а не подтверждённая причинная
                  пара.
                </p>
              </div>
            )}
          </CardContent>
        </Card>
      )}
      {episode && (
        <Card>
          <CardHeader>
            <CardTitle>События эпизода</CardTitle>
            <CardDescription>
              {episode.rows.length} связанных попыток из сохранённого запуска А.
              Связь задана генератором и доступна только в исследовательском
              разборе.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="lab-analysis-changes">
              {episode.rows.map((row) => (
                <Button
                  key={row.event.event_id}
                  variant="link"
                  onClick={() => void showEvent(row.event.event_id)}
                >
                  №{row.position + 1} · {timestampLabel(row.event.occurred_at)}{" "}
                  · {rub(Number(row.event.money.amount_minor))}
                </Button>
              ))}
            </div>
            <details>
              <summary>
                Наблюдения до эпизода ({episode.prior_observations.length})
              </summary>
              <div className="lab-analysis-changes">
                {episode.prior_observations.map((row) => (
                  <Button
                    key={row.event.event_id}
                    variant="link"
                    onClick={() => void showEvent(row.event.event_id)}
                  >
                    №{row.position + 1} ·{" "}
                    {timestampLabel(row.event.occurred_at)}
                  </Button>
                ))}
              </div>
              <p className="lab-caption">
                Для этих ранних наблюдений эталон здесь не раскрыт.
              </p>
            </details>
            <Button
              variant="outline"
              onClick={() => {
                episodeRequest.current.invalidate()
                setEpisode(null)
              }}
            >
              Закрыть эпизод
            </Button>
          </CardContent>
        </Card>
      )}
      {passport && (
        <Card>
          <CardHeader>
            <CardTitle>Связи счетов в срезе</CardTitle>
            <CardDescription>
              Рёбра построены только из наблюдаемых переводов. Общий получатель
              сам по себе не доказывает сговор.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="lab-analysis-actions">
              <Field>
                <FieldLabel htmlFor="graph-focus">Операция в центре</FieldLabel>
                <NativeSelect
                  id="graph-focus"
                  value={graphFocus}
                  onChange={(event) => {
                    setGraphFocus(event.target.value)
                    setGraph(null)
                    graphRequest.current.invalidate()
                    setGraphBusy(false)
                  }}
                >
                  <NativeSelectOption value="">
                    Выберите событие
                  </NativeSelectOption>
                  {detail &&
                    !page?.rows.some(
                      (row) => row.event.event_id === detail.event.event_id
                    ) && (
                      <NativeSelectOption value={detail.event.event_id}>
                        Открытое №{detail.position + 1}
                      </NativeSelectOption>
                    )}
                  {page?.rows.map((row) => (
                    <NativeSelectOption
                      key={row.event.event_id}
                      value={row.event.event_id}
                    >
                      №{row.position + 1} · {row.event.event_id.slice(0, 8)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </Field>
              <Button
                variant="outline"
                disabled={graphBusy || !graphFocus}
                onClick={() => void showGraph()}
              >
                {graphBusy ? "Загружаем…" : "Показать связи среза"}
              </Button>
              <Field>
                <FieldLabel htmlFor="graph-account">Счёт в фокусе</FieldLabel>
                <Input
                  id="graph-account"
                  value={graphAccount}
                  onChange={(event) => setGraphAccount(event.target.value)}
                  placeholder="ID счёта или часть"
                />
              </Field>
            </div>
            {graph && (
              <>
                <p>
                  Центр: событие {graph.focus_event_id.slice(0, 8)}. Локально{" "}
                  {graph.total_local_events} попыток, {graph.total_nodes} счетов
                  и {graph.total_edges} связей. В ответе {graph.nodes.length}{" "}
                  счетов и {graph.edges.length} связей; пропущено{" "}
                  {graph.omitted_nodes} счетов и {graph.omitted_edges} связей
                  из-за ограничения размера. После фильтра счёта видно{" "}
                  {graphEdges.length} связей.
                </p>
                <ObservedGraphView
                  edges={graphEdges}
                  onAccount={setGraphAccount}
                />
                {graphAccount && (
                  <Button variant="outline" onClick={() => setGraphAccount("")}>
                    Показать все счета среза
                  </Button>
                )}
                <div className="lab-analysis-changes">
                  {graphEdges.slice(0, 30).map((edge) => (
                    <div
                      className="lab-analysis-edge"
                      key={`${edge.source}:${edge.target}`}
                    >
                      <strong>
                        {edge.source.slice(0, 8)} → {edge.target.slice(0, 8)}
                      </strong>
                      <span>
                        {edge.count} переводов · {rub(edge.amount_minor_total)}
                      </span>
                      {edge.event_ids.slice(0, 3).map((id) => (
                        <Button
                          key={id}
                          variant="link"
                          onClick={() => void showEvent(id)}
                        >
                          Событие {id.slice(0, 8)}
                        </Button>
                      ))}
                      {edge.truncated && (
                        <small>
                          Часть подтверждающих событий не включена в ответ.
                        </small>
                      )}
                    </div>
                  ))}
                </div>
                {graphEdges.length > 30 && (
                  <p className="lab-caption">
                    Показаны первые 30 связей. Уточните счёт, чтобы сузить вид.
                  </p>
                )}
              </>
            )}
          </CardContent>
        </Card>
      )}
      {passport && (
        <Card id="lab-analysis-sandbox">
          <CardHeader>
            <CardTitle>Песочница решений</CardTitle>
            <CardDescription>
              Проверка на сохранённых оценках запуска А. Изменение здесь не
              активирует банковские правила или модель и не меняет исторические
              решения.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {!actions.privateCompute && (
              <p className="lab-caption">
                {actions.sandboxRules
                  ? "Учебная проверка только правил: меняйте порог суммы и число попыток за час. Модель и пересчёт наблюдений закрыты."
                  : "Сохранённый запуск доступен для чтения. Для новой проверки выберите учебный запуск в поле «Запуск А»."}
              </p>
            )}
            <FieldGroup className="lab-analysis-controls">
              <Field>
                <FieldLabel htmlFor="sandbox-basis">Основа решения</FieldLabel>
                <NativeSelect
                  id="sandbox-basis"
                  value={basis}
                  onChange={(event) => {
                    setBasis(event.target.value as typeof basis)
                    if (event.target.value !== "rules") setHiddenSignals([])
                    markSandboxDirty()
                  }}
                >
                  <NativeSelectOption value="rules">Правила</NativeSelectOption>
                  <NativeSelectOption
                    value="ml"
                    disabled={!actions.privateCompute}
                  >
                    Модель
                  </NativeSelectOption>
                  <NativeSelectOption
                    value="hybrid"
                    disabled={!actions.privateCompute}
                  >
                    Правила или модель
                  </NativeSelectOption>
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="sandbox-threshold">
                  Порог сохранённого score
                </FieldLabel>
                <Input
                  id="sandbox-threshold"
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  value={threshold}
                  disabled={basis === "rules"}
                  onChange={(event) => {
                    setThreshold(event.target.value)
                    markSandboxDirty()
                  }}
                />
                <FieldDescription>
                  Score не считается вероятностью fraud. Нужен совместимый
                  сохранённый score.
                </FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor="sandbox-amount">Порог суммы, ₽</FieldLabel>
                <Input
                  id="sandbox-amount"
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={amount}
                  disabled={basis === "ml"}
                  onChange={(event) => {
                    setAmount(event.target.value)
                    markSandboxDirty()
                  }}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="sandbox-velocity">
                  Число попыток за час
                </FieldLabel>
                <Input
                  id="sandbox-velocity"
                  type="number"
                  min="1"
                  step="1"
                  value={velocity}
                  disabled={basis === "ml"}
                  onChange={(event) => {
                    setVelocity(event.target.value)
                    markSandboxDirty()
                  }}
                />
              </Field>
            </FieldGroup>
            <fieldset disabled={basis === "ml"} className="lab-analysis-rules">
              <legend>Включённые правила</legend>
              {ruleIds.map((id) => (
                <label key={id}>
                  <input
                    type="checkbox"
                    checked={enabled.includes(id)}
                    onChange={(event) => {
                      setEnabled((current) =>
                        event.target.checked
                          ? [...current, id]
                          : current.filter((item) => item !== id)
                      )
                      markSandboxDirty()
                    }}
                  />{" "}
                  {ruleNames[id]}
                </label>
              ))}
            </fieldset>
            <fieldset className="lab-analysis-rules">
              <legend>Отключить сведения в отдельной проверке</legend>
              {["recipient_new", "device_changed"].map((signal) => (
                <label key={signal}>
                  <input
                    type="checkbox"
                    checked={hiddenSignals.includes(signal)}
                    disabled={basis !== "rules" || !actions.privateCompute}
                    onChange={(event) => {
                      setHiddenSignals((current) =>
                        event.target.checked
                          ? [...current, signal]
                          : current.filter((item) => item !== signal)
                      )
                      markSandboxDirty()
                    }}
                  />{" "}
                  {signal === "recipient_new"
                    ? "Известность получателя"
                    : "Смена устройства"}
                </label>
              ))}
              <p className="lab-caption">
                При отсутствии сведений признаки пересчитываются на тех же
                событиях. Сохранённые scores модели для изменённых наблюдений
                неприменимы.
              </p>
            </fieldset>
            <Button
              disabled={
                !actions.sandboxRules ||
                (!actions.privateCompute &&
                  (basis !== "rules" || hiddenSignals.length > 0)) ||
                sandboxBusy ||
                Boolean(
                  sandboxJob && ["queued", "running"].includes(sandboxJob.state)
                )
              }
              onClick={() => void runSandbox()}
            >
              {sandboxBusy
                ? "Проверяем…"
                : pendingSandbox
                  ? "Уточнить прежнюю проверку"
                  : "Проверить вариант"}
            </Button>
            {sandboxJob && ["queued", "running"].includes(sandboxJob.state) && (
              <Button
                variant="outline"
                disabled={sandboxBusy || !actions.sandboxRules}
                onClick={() => void cancelSandbox()}
              >
                Отменить проверку
              </Button>
            )}
            {sandboxJob &&
              ["failed", "cancelled", "interrupted"].includes(
                sandboxJob.state
              ) && (
                <Button
                  variant="outline"
                  disabled={
                    sandboxBusy ||
                    Boolean(pendingSandbox) ||
                    !actions.sandboxRules
                  }
                  onClick={() => {
                    restoreSandboxInputs(sandboxJob)
                    void runSandbox(sandboxJob.id)
                  }}
                >
                  Повторить сохранённую проверку
                </Button>
              )}
            {sandboxError && <p role="alert">{sandboxError}</p>}
            {pendingSandbox && (
              <p role="status">
                Уточните исход прежней проверки с теми же параметрами. Новый
                вариант можно запустить после подтверждения результата.
              </p>
            )}
            {sandboxJob && (
              <p className="lab-caption">
                Опыт {sandboxJob.id.slice(0, 8)} ·{" "}
                {sandboxStateText(sandboxJob.state)} · версия{" "}
                {sandboxJob.input_version} · источник{" "}
                {sandboxJob.source_sha256.slice(0, 12)}
                {sandboxJob.resource_usage &&
                  ` · ${sandboxJob.resource_usage.rows_evaluated} событий, ${sandboxJob.resource_usage.elapsed_ms} мс расчёта`}
              </p>
            )}
            {sandboxHistory.length > 0 && (
              <details>
                <summary>
                  Сохранённые проверки ({sandboxHistory.length})
                </summary>
                <div className="lab-analysis-changes">
                  {sandboxHistory.map((job) => (
                    <Button
                      key={job.id}
                      variant="link"
                      disabled={sandboxBusy || Boolean(pendingSandbox)}
                      onClick={() => void restoreSandbox(job.id)}
                    >
                      {job.id.slice(0, 8)} · {sandboxStateText(job.state)} ·{" "}
                      {timestampLabel(job.created_at)}
                    </Button>
                  ))}
                </div>
              </details>
            )}
            {sandbox && (
              <>
                <p role="status">
                  {sandboxDirty
                    ? "Параметры изменены. Показан результат прежней проверки."
                    : "Измерено на сохранённом наборе; банковская активация не изменена."}
                </p>
                <p className="lab-caption">
                  {sandbox.basis === "ml"
                    ? "Проверяется только порог сохранённого score."
                    : `Правила до: ${ruleConfigText(sandbox.source_config.rules)}. Правила после: ${ruleConfigText(sandbox.variant_config.rules)}.`}
                  {sandbox.basis !== "rules" &&
                    ` Порог score: ${String(sandbox.source_config.saved_threshold ?? "не сохранён")} → ${String(sandbox.variant_config.threshold)}.`}
                </p>
                <div className="lab-analysis-two">
                  <div>
                    <h4>До</h4>
                    {outcome(sandbox.original)}
                  </div>
                  <div>
                    <h4>После</h4>
                    {outcome(sandbox.variant)}
                  </div>
                </div>
                <p>
                  Решение изменилось для {sandbox.changed.total} попыток
                  {sandbox.changed.truncated
                    ? "; список ограничен первыми 500"
                    : ""}
                  .
                </p>
                <div className="lab-analysis-changes">
                  {sandbox.changed.rows.map((row) => (
                    <Button
                      key={row.event_id}
                      variant="link"
                      onClick={() => void showEvent(row.event_id)}
                    >
                      №{row.position + 1}:{" "}
                      {row.before ? "тревога" : "без тревоги"} →{" "}
                      {row.after ? "тревога" : "без тревоги"}
                    </Button>
                  ))}
                </div>
                {sandbox.threshold_curve && (
                  <ThresholdChart
                    points={sandbox.threshold_curve}
                    selected={Number(sandbox.variant_config.threshold)}
                    onPick={(value) => {
                      setThreshold(String(value))
                      markSandboxDirty()
                    }}
                  />
                )}
                <details>
                  <summary>Разбор по группам</summary>
                  {Object.entries(sandbox.by_group).map(([name, group]) => (
                    <div key={name}>
                      <h4>{scenarioName[name] ?? name}</h4>
                      <div className="lab-analysis-two">
                        <div>До{outcome(group.original)}</div>
                        <div>После{outcome(group.variant)}</div>
                      </div>
                    </div>
                  ))}
                </details>
                <p className="lab-caption">
                  {sandbox.warnings.map(warningText).join(" ")}{" "}
                  {sandbox.observation_projection?.recomputed_features
                    ? "Признаки заново рассчитаны с выбранными недоступными сведениями на тех же событиях."
                    : "Использованы сохранённые наблюдения."}
                </p>
                <details>
                  <summary>Параметры и происхождение проверки</summary>
                  <pre>
                    {JSON.stringify(
                      {
                        source: sandbox.source_config,
                        variant: sandbox.variant_config,
                        observations: sandbox.observation_projection,
                      },
                      null,
                      2
                    )}
                  </pre>
                </details>
              </>
            )}
          </CardContent>
        </Card>
      )}
      {passport && actions.privateCompute && actions.runWrite && (
        <DetectorSeries
          runs={runs}
          sourceRunId={left}
          actor={userId}
          capabilities={capabilities}
        />
      )}
      {passport && (
        <Card>
          <CardHeader>
            <CardTitle>Условная очередь проверки</CardTitle>
            <CardDescription>
              Единица работы - отмеченная операция; вместимость задаёт число
              проверок, а не измеренную производительность аналитика. Порядок
              использует только поступившие тревоги сохранённых правил.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <FieldGroup className="lab-analysis-controls">
              <Field>
                <FieldLabel htmlFor="queue-capacity">Вместимость</FieldLabel>
                <Input
                  id="queue-capacity"
                  type="number"
                  min="0"
                  step="1"
                  value={capacity}
                  onChange={(event) => {
                    setCapacity(event.target.value)
                    setQueue(null)
                    queueRequest.current.invalidate()
                    setQueueBusy(false)
                  }}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="queue-order">Порядок</FieldLabel>
                <NativeSelect
                  id="queue-order"
                  value={order}
                  onChange={(event) => {
                    setOrder(event.target.value as typeof order)
                    setQueue(null)
                    queueRequest.current.invalidate()
                    setQueueBusy(false)
                  }}
                >
                  <NativeSelectOption value="arrival">
                    По поступлению
                  </NativeSelectOption>
                  <NativeSelectOption value="score">
                    По сохранённому score
                  </NativeSelectOption>
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="queue-cutoff">
                  Поступили по дату, UTC
                </FieldLabel>
                <Input
                  id="queue-cutoff"
                  type="date"
                  value={cutoff}
                  onChange={(event) => {
                    setCutoff(event.target.value)
                    setQueue(null)
                    queueRequest.current.invalidate()
                    setQueueBusy(false)
                  }}
                />
              </Field>
            </FieldGroup>
            {(!actions.privateCompute || !actions.runWrite) && (
              <p className="lab-caption">
                Новый расчёт условной очереди закрыт в режиме просмотра.
                Сохранённые оценки доступны в карточках выше.
              </p>
            )}
            <Button
              disabled={
                queueBusy || !actions.privateCompute || !actions.runWrite
              }
              onClick={() => void runQueue()}
            >
              {queueBusy ? "Считаем…" : "Оценить очередь"}
            </Button>
            {queueError && <p role="alert">{queueError}</p>}
            {queue && (
              <>
                <dl className="lab-analysis-outcome">
                  <div>
                    <dt>Поступило попыток</dt>
                    <dd>{queue.arrived}</dd>
                  </div>
                  <div>
                    <dt>Доступно тревог правил</dt>
                    <dd>{queue.available_alerts}</dd>
                  </div>
                  <div>
                    <dt>Условно проверено</dt>
                    <dd>{queue.reviewed}</dd>
                  </div>
                  <div>
                    <dt>Найдено эпизодов</dt>
                    <dd>
                      {queue.fraud_episodes_found} из{" "}
                      {queue.fraud_episodes_arrived}
                    </dd>
                  </div>
                  <div>
                    <dt>Доля эпизодов</dt>
                    <dd>
                      {pct(queue.episode_recall, queue.fraud_episodes_arrived)}
                    </dd>
                  </div>
                </dl>
                <p>
                  Обычные операции среди проверенных: {queue.false_reviews};
                  метка неизвестна: {queue.unknown_review_labels}; пропущено
                  эпизодов: {queue.missed_fraud_episodes}. Эпизоды без
                  достоверной метки: {queue.unknown_episodes_arrived}; из них
                  попали на проверку: {queue.unknown_episodes_reviewed}.
                  Операции без метки и эпизода: {queue.unknown_unlinked_rows}.
                </p>
                <div className="lab-analysis-chart">
                  <h4>Полезность при разной вместимости</h4>
                  <p className="lab-caption">
                    Длина полосы - найденные подтверждённые эпизоды из{" "}
                    {queue.fraud_episodes_arrived} поступивших. Числа доступны в
                    таблице ниже.
                  </p>
                  <div
                    className="lab-queue-bars"
                    aria-label="Найденные эпизоды по вместимости"
                  >
                    {queue.usefulness_by_capacity.map((point) => (
                      <div key={point.capacity} className="lab-queue-bar">
                        <span>{point.capacity} проверок</span>
                        <span className="lab-analysis-track">
                          <span
                            className="lab-analysis-fill lab-analysis-fill-a"
                            style={{
                              width: `${queue.fraud_episodes_arrived ? (point.fraud_episodes_found / queue.fraud_episodes_arrived) * 100 : 0}%`,
                            }}
                          />
                        </span>
                        <strong>{point.fraud_episodes_found}</strong>
                      </div>
                    ))}
                  </div>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Проверок доступно</TableHead>
                        <TableHead>Проверено</TableHead>
                        <TableHead>Найдено эпизодов</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {queue.usefulness_by_capacity.map((point) => (
                        <TableRow key={point.capacity}>
                          <TableCell>{point.capacity}</TableCell>
                          <TableCell>{point.reviews}</TableCell>
                          <TableCell>{point.fraud_episodes_found}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
                <p className="lab-caption">
                  {queue.warnings.map(warningText).join(" ")}. Эталон
                  использован только для итоговой оценки.{" "}
                  {queue.rows_truncated
                    ? "Список проверок усечён в ответе."
                    : ""}
                </p>
                <div className="lab-analysis-changes">
                  {queue.rows.map((row) => (
                    <Button
                      key={row.event_id}
                      variant="link"
                      onClick={() => void showEvent(row.event_id)}
                    >
                      №{row.position + 1} · {timestampLabel(row.occurred_at)} ·
                      эпизод {row.episode_id?.slice(0, 8) ?? "нет"}
                    </Button>
                  ))}
                </div>
              </>
            )}
          </CardContent>
        </Card>
      )}
    </section>
  )
}
