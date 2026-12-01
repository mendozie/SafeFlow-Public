import { positionFloatingHint } from "./position-floating-hint"
import { isMotionReduced } from "./motion-preference"
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react"
import { createPortal } from "react-dom"
import type { CSSProperties, FormEvent, ReactNode } from "react"
import {
  ArrowRightIcon,
  CheckIcon,
  FileTextIcon,
  InfoIcon,
  LayersIcon,
  PlayIcon,
  PlusIcon,
  RotateCcwIcon,
  ShieldCheckIcon,
  XIcon,
} from "lucide-react"
import { createLabSession } from "../../../refined/lab-state.mjs"
import type {
  LabConfig,
  LabOutcome,
  LabRun,
  LabStatus,
} from "../../../refined/lab-state.mjs"
import {
  compareDetectors,
  createDemonstrationEvaluation,
  DEMO_DETECTORS,
  summarizeAtThreshold,
} from "../../../workspace/lab-comparison.mjs"
import type {
  DetectorId,
  DetectorResult,
} from "../../../workspace/lab-comparison.mjs"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Field,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import "./lab.css"

const DEFAULT_CONFIG: LabConfig = {
  events: 30000,
  fraudPercent: 5,
  seed: 42,
  calibration: false,
}
// The session and its timer belong to this browser tab, not to a mounted role.
const SESSION = createLabSession(DEFAULT_CONFIG)
let sessionSnapshot = SESSION.getSnapshot()
const listeners = new Set<() => void>()
SESSION.subscribe((snapshot) => {
  sessionSnapshot = snapshot
  listeners.forEach((listener) => listener())
})
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
const getSnapshot = () => sessionSnapshot

type View = "metrics" | "errors" | "threshold"
type Metric = "precision" | "recall" | "ap"
type Detail = Metric | "tp" | "fp" | "fn" | "tn"
type Comparison = {
  selected: DetectorId[]
  thresholds: Record<DetectorId, number>
  active: DetectorId
  view: View
}
let comparisonSnapshot: Comparison = {
  selected: ["rules", "ml", "hybrid"],
  thresholds: { rules: 0.5, ml: 0.5, hybrid: 0.5 },
  active: "ml",
  view: "metrics",
}
const EVALUATION = createDemonstrationEvaluation()
const SAVED: LabRun = {
  id: "EXP-024",
  config: { ...DEFAULT_CONFIG, split: [60, 20, 20] },
  dataset: "world-024",
  status: "completed",
  stage: "completed",
  modelStatus: "unverified",
  hasResults: false,
  outcome: "completed",
}
const HISTORY: LabRun[] = [
  SAVED,
  { ...SAVED, id: "EXP-023", status: "cancelled", stage: "cancelled" },
  { ...SAVED, id: "EXP-022", status: "interrupted", stage: "interrupted" },
]
const STAGES = [
  ["queued", "В очереди"],
  ["preparing", "Подготовка данных"],
  ["training", "Обучение"],
  ["evaluating", "Оценка"],
  ["completed", "Завершение"],
] as const
const STATUS: Record<LabStatus, string> = {
  queued: "В очереди",
  running: "Выполняется",
  cancel_requested: "Отмена запрошена",
  cancelled: "Отменён",
  failed: "Ошибка",
  interrupted: "Прерван",
  completed: "Завершён",
}
const DESCRIPTIONS: Record<LabStatus, string> = {
  queued:
    "Демонстрационный запуск ожидает начала. Точное время и процент готовности не рассчитываются.",
  running:
    "Показываем этапы демонстрационного запуска. Обучение не выполняется; процент готовности не рассчитывается.",
  cancel_requested:
    "Запрос принят. Ждём подтверждения остановки; результат ещё не завершён.",
  cancelled:
    "Остановка подтверждена. Итоговых метрик и готового артефакта нет.",
  failed:
    "Демонстрация ошибки подготовки: в одной из частей отсутствует нужный класс. Конфигурация сохранена для проверки.",
  interrupted:
    "Демонстрация прерывания: процесс перестал отвечать. Успешного результата нет.",
  completed:
    "Этапы демонстрации завершены. Фактических измерений и готового артефакта модели нет.",
}
const number = (value: number) => new Intl.NumberFormat("ru-RU").format(value)
const decimal = (value: number) => value.toFixed(2).replace(".", ",")
const percent = (value: number) =>
  `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value * 100)}%`
const metricValue = (key: Metric, value: number) =>
  key === "ap" ? value.toFixed(3).replace(".", ",") : percent(value)
const meta = (id: DetectorId) => DEMO_DETECTORS.find((item) => item.id === id)!
const DETECTOR_PALETTE = {
  rules: { color: "#176d50", tint: "#eef6f0" },
  ml: { color: "#4f9b73", tint: "#f0f8f2" },
  hybrid: { color: "#708e83", tint: "#f1f6f4" },
}
const detectorStyle = (id: DetectorId) =>
  ({
    "--detector-color": DETECTOR_PALETTE[id].color,
    "--detector-tint": DETECTOR_PALETTE[id].tint,
  }) as CSSProperties
const isActive = (run?: LabRun) =>
  !!run && ["queued", "running", "cancel_requested"].includes(run.status)
const configSummary = (config: LabRun["config"]) =>
  `${number(config.events)} событий · fraud ${config.fraudPercent}% · seed ${config.seed} · ${config.split.join("/")}`

function StatusBadge({ status }: { status: LabStatus }) {
  return (
    <Badge
      variant={
        status === "failed"
          ? "destructive"
          : status === "completed"
            ? "secondary"
            : "outline"
      }
    >
      {STATUS[status]}
    </Badge>
  )
}

function Split({
  calibration,
  label,
}: {
  calibration: boolean
  label: string
}) {
  const parts = calibration
    ? ([
        ["train", "Обучение", 50],
        ["validation", "Валидация", 20],
        ["calibration", "Калибровка", 10],
        ["test", "Тест", 20],
      ] as const)
    : ([
        ["train", "Обучение", 60],
        ["validation", "Валидация", 20],
        ["test", "Тест", 20],
      ] as const)
  return (
    <div className="lab-split">
      <div className="lab-split-bar" aria-hidden="true">
        {parts.map(([part, , value]) => (
          <span key={part} data-part={part} style={{ flex: value }}>
            {value}%
          </span>
        ))}
      </div>
      <ul
        className="lab-split-legend"
        aria-label={`Временное разбиение ${label}`}
      >
        {parts.map(([part, title, value]) => (
          <li key={part}>
            <i data-part={part} aria-hidden="true" />
            <span>
              {title} <strong>{value}%</strong>
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function RunReport({ run }: { run: LabRun }) {
  const rows = [
    ["Эксперимент", run.id],
    ["Состояние", STATUS[run.status]],
    ["Данные", run.dataset || "новый синтетический мир"],
    [
      "Объём и разметка",
      `${number(run.config.events)} событий · fraud ${run.config.fraudPercent}%`,
    ],
    ["Seed", run.config.seed],
    [
      "Временное разбиение",
      `${run.config.split.join("/")} · ${run.config.calibration ? "train / validation / calibration / test" : "train / validation / test"}`,
    ],
    ["Вопрос переноса", "Будущие операции известных клиентов"],
    ["Признаки", "feature-contract-v1 · только наблюдаемая история"],
    ["Конфигурация сравнения", "Rules, LogisticRegression Pipeline, Hybrid"],
  ]
  return (
    <div className="lab-report">
      <Alert role="note">
        <InfoIcon />
        <AlertDescription>
          Это запись демонстрации запуска. Обучение не выполнялось; метрик и
          артефакта нет. LAB-DEMO-001 использует отдельные заданные scores.
        </AlertDescription>
      </Alert>
      <dl className="lab-details">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <h3>Что сохраняет протокол</h3>
      <p>
        Конкретные event IDs, версии генератора и признаков, конфигурацию и
        seed, исключённые пограничные эпизоды, выбор порога на validation и
        отдельный test. Контрольные суммы артефактов появятся после реального
        запуска.
      </p>
      <Alert role="note">
        <ShieldCheckIcon />
        <AlertDescription>
          Завершение обучения не активирует модель в банке. Перед активацией
          нужны проверка контракта, повторная загрузка и совпадение
          предсказаний.
        </AlertDescription>
      </Alert>
    </div>
  )
}

function DataReport() {
  return (
    <div className="lab-report">
      <Alert role="note">
        <InfoIcon />
        <AlertDescription>
          LAB-DEMO-001 - учебный пример с заранее заданными scores. Здесь нет
          обучения, инференса и измерения качества моделей SafeFlow.
        </AlertDescription>
      </Alert>
      <dl className="lab-details">
        <div>
          <dt>Общий состав</dt>
          <dd>1 000 операций: 100 с меткой fraud, 900 допустимых</dd>
        </div>
        <div>
          <dt>Оценки подходов</dt>
          <dd>
            Три заданных массива scores от 0 до 1; по одному значению на
            операцию
          </dd>
        </div>
        <div>
          <dt>Флаг</dt>
          <dd>score ≥ выбранный порог</dd>
        </div>
        <div>
          <dt>AP</dt>
          <dd>
            Σ (recallₙ − recallₙ₋₁) × precisionₙ. Одинаковые scores объединяются
            в одну точку.
          </dd>
        </div>
        <div>
          <dt>Нулевая выдача</dt>
          <dd>Precision показан как 0 при отсутствии положительных решений.</dd>
        </div>
        <div>
          <dt>Связь с экспериментами</dt>
          <dd>
            Пример не является test-частью EXP-024 и не меняется при настройке
            демонстрационного запуска.
          </dd>
        </div>
      </dl>
      <p>
        Все карточки, графики и таблицы пересчитываются из этих же массивов.
        Порог меняет флаги; AP относится ко всему ранжированию. Score здесь не
        трактуется как вероятность.
      </p>
    </div>
  )
}

function ActivationReport() {
  return (
    <div className="lab-report">
      <p>Обучение и активация - отдельные этапы.</p>
      <ol className="lab-checklist">
        <li>
          <strong>Входной контракт.</strong> Проверить состав, порядок и типы
          признаков, доступную историю и версии преобразований.
        </li>
        <li>
          <strong>Перенос артефакта.</strong> Сохранить полный Pipeline,
          загрузить в новом процессе и сопоставить предсказания.
        </li>
        <li>
          <strong>Разрешение и журнал.</strong> Назначить проверенную версию
          активной отдельным действием пользователя с соответствующими правами.
        </li>
      </ol>
      <Alert role="note">
        <InfoIcon />
        <AlertDescription>
          В этом прототипе артефакта нет. Проверки и активация не имитируются.
        </AlertDescription>
      </Alert>
    </div>
  )
}

function pointDetail(result: DetectorResult, key: Detail) {
  const details = {
    precision:
      result.predictedPositive === 0
        ? "Срабатываний нет. Precision показан как 0 по принятой договорённости для нулевой выдачи."
        : `Precision = TP / (TP + FP) = ${result.tp} / ${result.predictedPositive} = ${percent(result.precision)}.`,
    recall: `Recall = TP / (TP + FN) = ${result.tp} / ${result.positives} = ${percent(result.recall)}.`,
    ap: `AP = ${metricValue("ap", result.ap)}. Сумма precision на порогах с весами прироста recall; текущий порог её не меняет.`,
    tp: `TP: ${result.tp} из 100 fraud получили флаг.`,
    fp: `FP: ${result.fp} из 900 допустимых операций получили лишний флаг.`,
    fn: `FN: ${result.fn} из 100 fraud остались без флага.`,
    tn: `TN: ${result.tn} из 900 допустимых операций верно остались без флага.`,
  }
  return `${meta(result.id).name} · ${details[key]}`
}

function MetricReadout({ text, id }: { text: string; id: string }) {
  return (
    <Alert id={id} role="status" className="lab-readout">
      <InfoIcon />
      <AlertDescription>
        {text ||
          "Наведите на значение, нажмите его или выберите клавиатурой, чтобы увидеть расчёт."}
      </AlertDescription>
    </Alert>
  )
}

type HintMode = "cursor" | "bottom" | "both"
let hintModeSnapshot: HintMode = "cursor"
type ChartHint = { id: DetectorId; key: Detail; x: number; y: number }

function ChartHints({
  results,
  children,
}: {
  results: DetectorResult[]
  children: ReactNode
}) {
  const [mode, setMode] = useState<HintMode>(hintModeSnapshot)
  const [hint, setHint] = useState<ChartHint | null>(null)
  const [hintVisible, setHintVisible] = useState(false)
  const hintTimers = useRef<{
    grace?: ReturnType<typeof setTimeout>
    exit?: ReturnType<typeof setTimeout>
  }>({})
  const tooltip = useRef<HTMLDivElement>(null)
  const hintSource = useRef<"focus" | "pointer">("pointer")
  const result = results.find((item) => item.id === hint?.id)
  const text = hint && result ? pointDetail(result, hint.key) : ""

  const cancelHintTimers = useCallback(() => {
    clearTimeout(hintTimers.current.grace)
    clearTimeout(hintTimers.current.exit)
    hintTimers.current = {}
  }, [])

  const dismiss = useCallback((allowGap = false) => {
    const timers = hintTimers.current
    if (allowGap && (timers.grace || timers.exit)) return
    clearTimeout(timers.grace)
    timers.grace = undefined
    if (timers.exit) return
    const reduceMotion = isMotionReduced()
    const beginExit = () => {
      timers.grace = undefined
      setHintVisible(false)
      if (reduceMotion) {
        setHint(null)
        return
      }
      timers.exit = setTimeout(() => {
        timers.exit = undefined
        setHint(null)
      }, 180)
    }
    if (allowGap && !reduceMotion) timers.grace = setTimeout(beginExit, 100)
    else beginExit()
  }, [])

  useEffect(() => cancelHintTimers, [cancelHintTimers])

  useEffect(() => {
    const dismissImmediately = () => dismiss()
    const onScroll = () => {
      const point = document.activeElement?.closest<HTMLElement>(
        '[data-action="lab-point"]'
      )
      if (hintSource.current === "focus" && point) {
        const rect = point.getBoundingClientRect()
        setHint((current) =>
          current && rect.bottom > 0 && rect.top < window.innerHeight
            ? { ...current, x: rect.left + rect.width / 2, y: rect.bottom }
            : null
        )
      } else dismiss()
    }
    window.addEventListener("scroll", onScroll, true)
    window.addEventListener("resize", dismissImmediately)
    return () => {
      window.removeEventListener("scroll", onScroll, true)
      window.removeEventListener("resize", dismissImmediately)
    }
  }, [dismiss])

  useLayoutEffect(() => {
    const element = tooltip.current
    if (!element || !hint) return
    const rect = element.getBoundingClientRect()
    const x = Math.max(
      12,
      Math.min(hint.x + 16, window.innerWidth - rect.width - 12)
    )
    const y = Math.max(
      12,
      hint.y + 18 + rect.height < window.innerHeight - 12
        ? hint.y + 18
        : hint.y - rect.height - 18
    )
    positionFloatingHint(element, x, y)
  }, [hint, text, mode])

  function reveal(
    target: EventTarget | null,
    position?: { x: number; y: number }
  ) {
    const point =
      target instanceof Element
        ? target.closest<HTMLElement>('[data-action="lab-point"]')
        : null
    if (!point) {
      dismiss(!!position)
      return
    }
    cancelHintTimers()
    setHintVisible(true)
    const rect = point.getBoundingClientRect()
    hintSource.current = position ? "pointer" : "focus"
    setHint({
      id: point.dataset.pointDetector as DetectorId,
      key: point.dataset.detail as Detail,
      x: position?.x ?? rect.left + rect.width / 2,
      y: position?.y ?? rect.bottom,
    })
  }

  return (
    <div className="lab-chart-hints" data-hint-mode={mode}>
      <div className="lab-display-settings">
        <span id="lab-hint-label">Подсказки</span>
        <ToggleGroup
          className="moving-segments"
          aria-labelledby="lab-hint-label"
          value={[mode]}
          onValueChange={(values) => {
            if (values[0]) {
              hintModeSnapshot = values[0] as HintMode
              setMode(hintModeSnapshot)
            }
            dismiss()
          }}
        >
          <ToggleGroupItem value="cursor">У курсора</ToggleGroupItem>
          <ToggleGroupItem value="bottom">Снизу</ToggleGroupItem>
          <ToggleGroupItem value="both">Оба</ToggleGroupItem>
        </ToggleGroup>
      </div>
      <div
        onPointerMove={(event) =>
          reveal(event.target, { x: event.clientX, y: event.clientY })
        }
        onPointerLeave={() => dismiss(true)}
        onFocus={(event) => reveal(event.target)}
        onClick={(event) => reveal(event.target)}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) dismiss()
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") dismiss()
        }}
      >
        {children}
      </div>
      {hint &&
        text &&
        mode !== "bottom" &&
        createPortal(
          <div
            ref={tooltip}
            role={hintVisible ? "tooltip" : undefined}
            aria-hidden={!hintVisible}
            data-state={hintVisible ? "open" : "closed"}
            className="lab-floating-hint"
          >
            <span key={text} className="lab-hint-content">
              {text}
            </span>
          </div>,
          document.body
        )}
    </div>
  )
}

function MetricsView({ results }: { results: DetectorResult[] }) {
  const [detail, setDetail] = useState<{ id: DetectorId; key: Detail } | null>(
    null
  )
  const focusedResult = results.find((result) => result.id === detail?.id)
  const mostFound = [...results].sort((a, b) => b.tp - a.tp)[0]
  const leastFalse = [...results].sort((a, b) => a.fp - b.fp)[0]
  const groups = [
    ["precision", "Precision", "Доля верных срабатываний"],
    ["recall", "Recall", "Доля найденных fraud"],
    ["ap", "Average precision", "Ранжирование по всем порогам"],
  ] as const
  return (
    <div className="lab-analysis-grid">
      <div className="lab-main-chart">
        <h3>Метрики на единой шкале</h3>
        <ul className="lab-column-legend" aria-label="Легенда подходов">
          {results.map((result) => (
            <li key={result.id} style={detectorStyle(result.id)}>
              <i aria-hidden="true" />
              {meta(result.id).name}
            </li>
          ))}
        </ul>
        <div className="lab-column-chart">
          <div className="lab-column-axis" aria-hidden="true">
            <span>1</span>
            <span>0,75</span>
            <span>0,50</span>
            <span>0,25</span>
            <span>0</span>
          </div>
          <div className="lab-column-groups">
            {groups.map(([key, title, description]) => (
              <section key={key} className="lab-column-group">
                <div className="lab-metric-group-title">
                  <h4>{title}</h4>
                  <p>{description}</p>
                </div>
                <div className="lab-columns">
                  {results.map((result) => (
                    <Button
                      key={result.id}
                      variant="ghost"
                      className="lab-column"
                      data-action="lab-point"
                      data-detail={key}
                      data-point-detector={result.id}
                      style={detectorStyle(result.id)}
                      aria-label={`${meta(result.id).name}, ${title}: ${metricValue(key, result[key])}`}
                      aria-describedby="lab-metric-readout"
                      onClick={() => setDetail({ id: result.id, key })}
                      onFocus={() => setDetail({ id: result.id, key })}
                      onPointerEnter={() => setDetail({ id: result.id, key })}
                    >
                      <span
                        className="lab-column-track"
                        aria-hidden="true"
                        style={
                          {
                            "--column-value": `${result[key] * 100}%`,
                          } as CSSProperties
                        }
                      >
                        <i />
                        <strong>{metricValue(key, result[key])}</strong>
                      </span>
                      <span className="sr-only">{meta(result.id).name}</span>
                    </Button>
                  ))}
                </div>
              </section>
            ))}
          </div>
        </div>
        <MetricReadout
          id="lab-metric-readout"
          text={
            detail && focusedResult
              ? pointDetail(focusedResult, detail.key)
              : ""
          }
        />
      </div>
      <aside className="lab-chart-context">
        <section>
          <h3>Состав выборки</h3>
          <p className="lab-muted">Известная учебная разметка</p>
          <div
            className="lab-donut"
            role="img"
            aria-label="100 fraud и 900 допустимых операций из 1000"
          >
            <div>
              <strong>1 000</strong>
              <span>операций</span>
            </div>
          </div>
          <dl className="lab-distribution-legend">
            <div>
              <dt>
                <i data-kind="fraud" />
                Fraud
              </dt>
              <dd>100 · 10%</dd>
            </div>
            <div>
              <dt>
                <i data-kind="legit" />
                Допустимые
              </dt>
              <dd>900 · 90%</dd>
            </div>
          </dl>
        </section>
        <Alert role="note">
          <InfoIcon />
          <AlertTitle>Что видно сейчас</AlertTitle>
          <AlertDescription>
            <p>
              <strong>{meta(mostFound.id).name}</strong> находит {mostFound.tp}{" "}
              из 100 fraud. У <strong>{meta(leastFalse.id).name}</strong>{" "}
              {leastFalse.fp} ложных срабатываний при текущем пороге.
            </p>
            <p>
              Выбор зависит от цены пропусков и лишних проверок. Это заданные
              учебные scores.
            </p>
          </AlertDescription>
        </Alert>
      </aside>
    </div>
  )
}

function ErrorsView({ results }: { results: DetectorResult[] }) {
  const [detail, setDetail] = useState<{ id: DetectorId; key: Detail } | null>(
    null
  )
  const focusedResult = results.find((result) => result.id === detail?.id)
  const cell = (
    result: DetectorResult,
    key: "tp" | "fp" | "fn" | "tn",
    label: string
  ) => (
    <TableCell data-kind={key}>
      <Button
        variant="ghost"
        className="lab-matrix-value"
        aria-label={`${meta(result.id).name}: ${label}, ${result[key]}`}
        aria-describedby="lab-error-readout"
        data-action="lab-point"
        data-detail={key}
        data-point-detector={result.id}
        onClick={() => setDetail({ id: result.id, key })}
        onFocus={() => setDetail({ id: result.id, key })}
        onPointerEnter={() => setDetail({ id: result.id, key })}
      >
        <strong>{result[key]}</strong>
        <span>{key.toUpperCase()}</span>
      </Button>
    </TableCell>
  )
  return (
    <div className="lab-view-padding">
      <h3>Где возникают ошибки</h3>
      <p className="lab-muted">
        Строки - исходная метка, столбцы - результат при выбранном пороге. Для
        каждой матрицы N = 1 000.
      </p>
      <div className="lab-matrix-grid">
        {results.map((result) => (
          <section
            key={result.id}
            className="lab-matrix-card"
            style={detectorStyle(result.id)}
          >
            <div className="lab-matrix-head">
              <h4>
                <i />
                {meta(result.id).name}
              </h4>
              <span>Порог {decimal(result.threshold)}</span>
            </div>
            <Table className="lab-matrix">
              <TableCaption className="sr-only">
                Матрица ошибок {meta(result.id).name}
              </TableCaption>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Метка ↓</TableHead>
                  <TableHead scope="col">Флаг</TableHead>
                  <TableHead scope="col">Без флага</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                <TableRow>
                  <TableHead scope="row">Fraud</TableHead>
                  {cell(result, "tp", "Найдено fraud")}
                  {cell(result, "fn", "Пропущено fraud")}
                </TableRow>
                <TableRow>
                  <TableHead scope="row">Допустимо</TableHead>
                  {cell(result, "fp", "Ложные срабатывания")}
                  {cell(result, "tn", "Верно без флага")}
                </TableRow>
              </TableBody>
            </Table>
            <div className="lab-error-totals">
              <span>
                Лишние проверки<strong>{result.fp}</strong>
              </span>
              <span>
                Пропуски fraud<strong>{result.fn}</strong>
              </span>
            </div>
          </section>
        ))}
      </div>
      <ul className="lab-error-legend">
        <li>TP · найдено fraud</li>
        <li>FP · ложный флаг</li>
        <li>FN · пропуск fraud</li>
        <li>TN · верно без флага</li>
      </ul>
      <MetricReadout
        id="lab-error-readout"
        text={
          detail && focusedResult ? pointDetail(focusedResult, detail.key) : ""
        }
      />
    </div>
  )
}

function ThresholdView({
  results,
  active,
  onActive,
  onThreshold,
}: {
  results: DetectorResult[]
  active: DetectorId
  onActive: (id: DetectorId) => void
  onThreshold: (value: number) => void
}) {
  const result = results.find((item) => item.id === active) || results[0]
  const scores = EVALUATION.scores[result.id]
  const positions = [
    ...new Set([
      0,
      ...scores.flatMap((score) => [score, Math.min(1, score + 0.000001)]),
      1,
    ]),
  ].sort((a, b) => a - b)
  const points = positions.map((threshold) => ({
    threshold,
    ...summarizeAtThreshold(EVALUATION.labels, scores, threshold),
  }))
  const path = (key: "precision" | "recall") =>
    points
      .map(
        (point, index) =>
          `${index ? "L" : "M"} ${point.threshold * 1000} ${(1 - point[key]) * 240}`
      )
      .join(" ")
  const baseline = summarizeAtThreshold(EVALUATION.labels, scores, 0.5)
  const delta = (key: "precision" | "recall" | "fp" | "fn") => {
    const value = result[key] - baseline[key]
    return `${value > 0 ? "+" : ""}${key === "precision" || key === "recall" ? `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 }).format(value * 100)} п.п.` : value} к порогу 0,50`
  }
  return (
    <div className="lab-view-padding">
      <FieldGroup className="lab-threshold-controls">
        <Field>
          <FieldLabel htmlFor="lab-threshold-detector">Подход</FieldLabel>
          <NativeSelect
            id="lab-threshold-detector"
            value={result.id}
            onChange={(event) => onActive(event.target.value as DetectorId)}
          >
            {results.map((item) => (
              <NativeSelectOption value={item.id} key={item.id}>
                {meta(item.id).name}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Field>
        <Field>
          <FieldLabel htmlFor="lab-threshold" className="lab-range-label">
            Порог срабатывания{" "}
            <output htmlFor="lab-threshold" id="lab-threshold-value">
              {decimal(result.threshold)}
            </output>
          </FieldLabel>
          <input
            className="lab-slider"
            id="lab-threshold"
            type="range"
            min="0"
            max="1"
            step="0.01"
            value={result.threshold}
            onChange={(event) => onThreshold(Number(event.target.value))}
            aria-valuetext={`${decimal(result.threshold)}; precision ${percent(result.precision)}, recall ${percent(result.recall)}`}
          />
          <div className="lab-range-ends">
            <span>0 · больше флагов</span>
            <span>1 · меньше флагов</span>
          </div>
        </Field>
        <Button
          variant="outline"
          data-action="lab-reset-threshold"
          onClick={() => onThreshold(0.5)}
        >
          <RotateCcwIcon data-icon="inline-start" />
          Вернуть 0,50
        </Button>
      </FieldGroup>
      <div className="lab-chart-heading">
        <div>
          <h3>Как порог меняет результат</h3>
          <p className="lab-muted">
            {meta(result.id).name} · score ≥ {decimal(result.threshold)} даёт
            флаг
          </p>
        </div>
        <div className="lab-line-legend">
          <span>
            <i data-kind="precision" />
            Precision
          </span>
          <span>
            <i data-kind="recall" />
            Recall
          </span>
        </div>
      </div>
      <div className="lab-threshold-graph">
        <div className="lab-y-axis" aria-hidden="true">
          <span>100%</span>
          <span>75%</span>
          <span>50%</span>
          <span>25%</span>
          <span>0</span>
        </div>
        <div className="lab-threshold-plot">
          <svg
            viewBox="0 0 1000 240"
            preserveAspectRatio="none"
            role="img"
            aria-label={`Зависимость precision и recall от порога для ${meta(result.id).name}; точные значения доступны ниже и через ползунок`}
          >
            <path className="lab-line-precision" d={path("precision")} />
            <path className="lab-line-recall" d={path("recall")} />
          </svg>
          <div
            className="lab-threshold-marker"
            data-edge={
              result.threshold > 0.92
                ? "right"
                : result.threshold < 0.08
                  ? "left"
                  : "middle"
            }
            style={{ left: `${result.threshold * 100}%` }}
          >
            <span>{decimal(result.threshold)}</span>
          </div>
        </div>
        <div className="lab-x-axis" aria-hidden="true">
          <span>0</span>
          <span>0,25</span>
          <span>0,50</span>
          <span>0,75</span>
          <span>1</span>
        </div>
      </div>
      <div className="lab-threshold-presets">
        <span id="lab-threshold-presets-label">Посмотреть порог:</span>
        <ToggleGroup
          aria-labelledby="lab-threshold-presets-label"
          value={[String(result.threshold)]}
          onValueChange={(values) => {
            if (values.length) onThreshold(Number(values[0]))
          }}
          variant="outline"
        >
          {[0.3, 0.5, 0.7].map((value) => (
            <ToggleGroupItem
              key={value}
              value={String(value)}
              data-action="lab-threshold-preset"
              data-threshold={value}
            >
              {decimal(value)}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>
      <div className="lab-threshold-results" aria-live="polite">
        {(
          [
            ["precision", "Точность · precision"],
            ["recall", "Полнота · recall"],
            ["fp", "Ложные срабатывания"],
            ["fn", "Пропуски fraud"],
          ] as const
        ).map(([key, title]) => (
          <div key={key}>
            <span>{title}</span>
            <strong data-threshold-result={key}>
              {key === "precision" || key === "recall"
                ? percent(result[key])
                : result[key]}
            </strong>
            <small>{delta(key)}</small>
          </div>
        ))}
      </div>
      <p className="lab-caption">
        Ступени рассчитаны по заданным scores. Порог меняет флаги и матрицу
        ошибок; AP этого подхода остаётся {metricValue("ap", result.ap)}. Score
        не трактуется как вероятность.
      </p>
    </div>
  )
}

function ComparisonReport({ results }: { results: DetectorResult[] }) {
  return (
    <div className="lab-report">
      <Alert role="note">
        <InfoIcon />
        <AlertDescription>
          LAB-DEMO-001 · 1 000 операций · 100 fraud. Расчёт по заданным scores,
          не оценка обученных моделей.
        </AlertDescription>
      </Alert>
      <div className="lab-report-cards">
        {results.map((result) => (
          <Card key={result.id}>
            <CardHeader>
              <CardTitle>{meta(result.id).name}</CardTitle>
              <CardDescription>
                Порог {decimal(result.threshold)}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <dl className="lab-report-metrics">
                {(
                  [
                    ["precision", "Precision"],
                    ["recall", "Recall"],
                    ["ap", "AP"],
                    ["tp", "TP"],
                    ["fp", "FP"],
                    ["fn", "FN"],
                    ["tn", "TN"],
                  ] as const
                ).map(([key, title]) => (
                  <div key={key}>
                    <dt>{title}</dt>
                    <dd>
                      {key === "precision" || key === "recall" || key === "ap"
                        ? metricValue(key, result[key])
                        : result[key]}
                    </dd>
                  </div>
                ))}
              </dl>
            </CardContent>
          </Card>
        ))}
      </div>
      <p>
        Сравнение показывает разные компромиссы между лишними проверками и
        пропусками. AP рассчитывается по всем scores; условие активации реальной
        модели здесь не проверяется.
      </p>
    </div>
  )
}

export default function Lab() {
  const { draft, outcome, runs } = useSyncExternalStore(subscribe, getSnapshot)
  const [comparison, setComparison] = useState(comparisonSnapshot)
  const [formOpen, setFormOpen] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState("")
  const [dialog, setDialog] = useState<{
    title: string
    body: ReactNode
  } | null>(null)
  const dialogTrigger = useRef<HTMLElement | null>(null)
  const newButton = useRef<HTMLButtonElement>(null)
  const formElement = useRef<HTMLFormElement>(null)
  const activeTitle = useRef<HTMLHeadingElement>(null)
  const activeReport = useRef<HTMLButtonElement>(null)
  const pendingFocus = useRef<"form" | "active" | "new" | null>(null)
  const activeRun = runs[0]
  const allResults = useMemo(
    () => compareDetectors(EVALUATION, { thresholds: comparison.thresholds }),
    [comparison.thresholds]
  )
  const results = allResults.filter((result) =>
    comparison.selected.includes(result.id)
  )

  useLayoutEffect(() => {
    if (pendingFocus.current === "form")
      (
        formElement.current?.elements.namedItem("events") as HTMLElement | null
      )?.focus()
    if (pendingFocus.current === "active") activeTitle.current?.focus()
    if (pendingFocus.current === "new") newButton.current?.focus()
    pendingFocus.current = null
  })

  function updateComparison(next: Partial<Comparison>) {
    comparisonSnapshot = { ...comparison, ...next }
    setComparison(comparisonSnapshot)
  }
  function chooseDetectors(values: string[]) {
    const selected = DEMO_DETECTORS.map((item) => item.id).filter((id) =>
      values.includes(id)
    )
    if (!selected.length) {
      setMessage("Оставьте хотя бы один подход для просмотра.")
      return
    }
    updateComparison({
      selected,
      active: selected.includes(comparison.active)
        ? comparison.active
        : selected[0],
    })
    setMessage(`Выбрано ${selected.length} из 3 подходов.`)
  }
  function openDialog(title: string, body: ReactNode, trigger: HTMLElement) {
    dialogTrigger.current = trigger
    setDialog({ title, body })
  }
  function openComposer(config?: LabConfig) {
    if (isActive(activeRun)) {
      activeTitle.current?.focus()
      setMessage(
        "Сначала завершите или отмените текущий демонстрационный запуск."
      )
      return
    }
    if (config)
      SESSION.updateDraft(
        {
          events: config.events,
          fraudPercent: config.fraudPercent,
          seed: config.seed,
          calibration: config.calibration,
        },
        outcome
      )
    setErrors({})
    pendingFocus.current = "form"
    setFormOpen(true)
  }
  function updateDraft(next: Partial<LabConfig>, nextOutcome = outcome) {
    SESSION.updateDraft({ ...draft, ...next }, nextOutcome)
    setErrors({})
  }
  function startRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const invalid: Record<string, string> = {}
    for (const [name, description] of [
      ["fraudPercent", "Введите целую долю fraud от 1 до 20."],
      ["seed", "Введите целый seed от 0 до 2147483647."],
    ]) {
      const input = form.elements.namedItem(name) as HTMLInputElement
      if (!input.validity.valid) invalid[name] = description
    }
    if (Object.keys(invalid).length) {
      setErrors(invalid)
      ;(
        form.elements.namedItem(Object.keys(invalid)[0]) as HTMLInputElement
      ).focus()
      return
    }
    try {
      SESSION.start(draft, outcome)
      pendingFocus.current = "active"
      setFormOpen(false)
      setMessage("")
    } catch (error) {
      setErrors({
        form:
          error instanceof Error
            ? error.message
            : "Не удалось создать демонстрационный запуск.",
      })
    }
  }
  const runStage =
    activeRun && STAGES.find(([id]) => id === activeRun.stage)?.[1]

  return (
    <div className="lab-workspace">
      <header className="lab-page-heading">
        <div>
          <h1>Сравнение детекторов</h1>
          <p className="lab-muted">
            Исследуйте качество, ошибки и влияние порога на одних данных.
          </p>
        </div>
        <div className="lab-heading-actions">
          <Button
            variant="outline"
            disabled={results.length < 2}
            data-action="lab-compare"
            onClick={(event) =>
              openDialog(
                "Сводка сравнения · LAB-DEMO-001",
                <ComparisonReport results={results} />,
                event.currentTarget
              )
            }
          >
            <FileTextIcon data-icon="inline-start" />
            Сводка сравнения
          </Button>
          <Button
            ref={newButton}
            data-action="lab-open"
            aria-controls="lab-compose"
            aria-expanded={formOpen}
            onClick={() => openComposer()}
          >
            <PlusIcon data-icon="inline-start" />
            Новый эксперимент
          </Button>
        </div>
      </header>
      <div className="sr-only" role="status">
        {message}
      </div>
      <div className="sr-only" role="status">
        {activeRun
          ? `${activeRun.id}: ${STATUS[activeRun.status]}${runStage ? ` · ${runStage}` : ""}`
          : ""}
      </div>

      {formOpen && (
        <Card id="lab-compose">
          <CardHeader>
            <CardTitle>
              <h2>Настройте эксперимент</h2>
            </CardTitle>
            <CardDescription>
              Показываем состояния интерфейса. Обучение не запускается; EXP-024
              остаётся прежним.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              id="lab-config-form"
              ref={formElement}
              onSubmit={startRun}
              noValidate
            >
              <FieldGroup>
                <FieldGroup className="lab-form-grid">
                  <Field>
                    <FieldLabel htmlFor="lab-events">
                      Количество событий
                    </FieldLabel>
                    <NativeSelect
                      id="lab-events"
                      name="events"
                      value={draft.events}
                      onChange={(event) =>
                        updateDraft({ events: Number(event.target.value) })
                      }
                    >
                      <NativeSelectOption value="3000">
                        3 000 · быстрый контроль
                      </NativeSelectOption>
                      <NativeSelectOption value="30000">
                        30 000 · проверка масштаба
                      </NativeSelectOption>
                    </NativeSelect>
                  </Field>
                  <Field data-invalid={!!errors.fraudPercent}>
                    <FieldLabel htmlFor="lab-fraud">Доля fraud, %</FieldLabel>
                    <Input
                      id="lab-fraud"
                      name="fraudPercent"
                      type="number"
                      inputMode="numeric"
                      min="1"
                      max="20"
                      step="1"
                      required
                      value={
                        Number.isNaN(draft.fraudPercent)
                          ? ""
                          : draft.fraudPercent
                      }
                      aria-invalid={!!errors.fraudPercent}
                      aria-describedby={
                        errors.fraudPercent
                          ? "lab-fraud-error"
                          : "lab-fraud-help"
                      }
                      onChange={(event) =>
                        updateDraft({
                          fraudPercent:
                            event.target.value === ""
                              ? NaN
                              : Number(event.target.value),
                        })
                      }
                    />
                    <FieldDescription id="lab-fraud-help">
                      Целое значение от 1 до 20.
                    </FieldDescription>
                    {errors.fraudPercent && (
                      <FieldError id="lab-fraud-error">
                        {errors.fraudPercent}
                      </FieldError>
                    )}
                  </Field>
                  <Field data-invalid={!!errors.seed}>
                    <FieldLabel htmlFor="lab-seed">Seed</FieldLabel>
                    <Input
                      id="lab-seed"
                      name="seed"
                      type="number"
                      inputMode="numeric"
                      min="0"
                      max="2147483647"
                      step="1"
                      required
                      value={Number.isNaN(draft.seed) ? "" : draft.seed}
                      aria-invalid={!!errors.seed}
                      aria-describedby={
                        errors.seed ? "lab-seed-error" : "lab-seed-help"
                      }
                      onChange={(event) =>
                        updateDraft({
                          seed:
                            event.target.value === ""
                              ? NaN
                              : Number(event.target.value),
                        })
                      }
                    />
                    <FieldDescription id="lab-seed-help">
                      Фиксируется вместе с конфигурацией.
                    </FieldDescription>
                    {errors.seed && (
                      <FieldError id="lab-seed-error">{errors.seed}</FieldError>
                    )}
                  </Field>
                </FieldGroup>
                <FieldSet>
                  <FieldLegend id="lab-calibration-label">
                    Калибровка
                  </FieldLegend>
                  <ToggleGroup
                    id="lab-calibration"
                    aria-labelledby="lab-calibration-label"
                    variant="outline"
                    value={[draft.calibration ? "calibration" : "base"]}
                    onValueChange={(values) => {
                      if (values.length)
                        updateDraft({
                          calibration: values[0] === "calibration",
                        })
                    }}
                  >
                    <ToggleGroupItem value="base">
                      Без отдельной калибровки
                    </ToggleGroupItem>
                    <ToggleGroupItem value="calibration">
                      Выделить 10% для калибровки
                    </ToggleGroupItem>
                  </ToggleGroup>
                  <FieldDescription>
                    Калибровочная часть выделяется до test для проверки
                    вероятностной интерпретации.
                  </FieldDescription>
                </FieldSet>
                <div className="lab-form-split">
                  <h3>Временное разбиение</h3>
                  <Split
                    calibration={draft.calibration}
                    label="нового запуска"
                  />
                </div>
                <FieldGroup className="lab-form-outcome">
                  <Field>
                    <FieldLabel htmlFor="lab-outcome">
                      Исход демонстрации
                    </FieldLabel>
                    <NativeSelect
                      id="lab-outcome"
                      name="outcome"
                      value={outcome}
                      onChange={(event) =>
                        updateDraft({}, event.target.value as LabOutcome)
                      }
                    >
                      <NativeSelectOption value="completed">
                        Завершение
                      </NativeSelectOption>
                      <NativeSelectOption value="failed">
                        Ошибка подготовки данных
                      </NativeSelectOption>
                      <NativeSelectOption value="interrupted">
                        Прерывание процесса
                      </NativeSelectOption>
                    </NativeSelect>
                  </Field>
                  <div className="lab-form-actions">
                    <Button
                      type="button"
                      variant="outline"
                      data-action="lab-close"
                      onClick={() => {
                        pendingFocus.current = "new"
                        setFormOpen(false)
                      }}
                    >
                      Закрыть
                    </Button>
                    <Button
                      type="submit"
                      data-action="lab-start"
                      disabled={isActive(activeRun)}
                    >
                      <PlayIcon data-icon="inline-start" />
                      Запустить демо
                    </Button>
                  </div>
                </FieldGroup>
                {errors.form && <FieldError>{errors.form}</FieldError>}
              </FieldGroup>
            </form>
          </CardContent>
        </Card>
      )}

      {activeRun && (
        <Card
          id="lab-active"
          aria-label="Текущий демонстрационный запуск"
          data-status={activeRun.status}
          data-stage={activeRun.stage}
        >
          <CardHeader>
            <div className="lab-run-heading">
              <div>
                <CardDescription>Текущий запуск · демо</CardDescription>
                <CardTitle>
                  <h2 ref={activeTitle} tabIndex={-1}>
                    {activeRun.id}
                  </h2>
                </CardTitle>
              </div>
              <StatusBadge status={activeRun.status} />
            </div>
            <CardDescription>{configSummary(activeRun.config)}</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="lab-stages">
              {STAGES.map(([id, title], index) => {
                const current = id === activeRun.stage && isActive(activeRun)
                const done =
                  index <
                    STAGES.findIndex(([stage]) => stage === activeRun.stage) ||
                  activeRun.status === "completed"
                return (
                  <li
                    key={id}
                    data-current={current}
                    data-done={done}
                    aria-current={current ? "step" : undefined}
                  >
                    <span>
                      {done ? <CheckIcon aria-hidden="true" /> : index + 1}
                    </span>
                    <span>{title}</span>
                  </li>
                )
              })}
            </ol>
            <Alert
              role="note"
              variant={
                activeRun.status === "failed" ? "destructive" : "default"
              }
            >
              <InfoIcon />
              <AlertDescription>
                {DESCRIPTIONS[activeRun.status]}
              </AlertDescription>
            </Alert>
          </CardContent>
          <CardFooter className="lab-active-actions">
            <Button
              key="run-action"
              variant="outline"
              data-action={isActive(activeRun) ? "lab-cancel" : "lab-repeat"}
              disabled={activeRun.status === "cancel_requested"}
              onClick={() => {
                if (isActive(activeRun)) {
                  SESSION.requestCancellation()
                  activeReport.current?.focus()
                } else openComposer(activeRun.config)
              }}
            >
              {isActive(activeRun) ? (
                <XIcon data-icon="inline-start" />
              ) : (
                <PlayIcon data-icon="inline-start" />
              )}
              {activeRun.status === "cancel_requested"
                ? "Ожидаем остановку"
                : isActive(activeRun)
                  ? "Отменить запуск"
                  : "Повторить с этими параметрами"}
            </Button>
            <Button
              ref={activeReport}
              variant="ghost"
              data-action="lab-active-report"
              onClick={(event) =>
                openDialog(
                  `${activeRun.id} · конфигурация`,
                  <RunReport run={activeRun} />,
                  event.currentTarget
                )
              }
            >
              <FileTextIcon data-icon="inline-start" />
              Конфигурация запуска
            </Button>
          </CardFooter>
        </Card>
      )}

      <section className="lab-scope" aria-label="Данные и условия сравнения">
        <div className="lab-scope-title">
          <LayersIcon aria-hidden="true" />
          <div>
            <strong>Учебный пример</strong>
            <span>LAB-DEMO-001 · заданные scores</span>
          </div>
        </div>
        <div>
          <strong>1 000</strong>
          <span>операций</span>
        </div>
        <div>
          <strong>
            100 <small>/ 10%</small>
          </strong>
          <span>с меткой fraud</span>
        </div>
        <div>
          <strong>
            {results.length} {results.length === 1 ? "подход" : "подхода"}
          </strong>
          <span>единая выборка</span>
        </div>
        <Button
          variant="ghost"
          data-action="lab-demo-info"
          onClick={(event) =>
            openDialog(
              "Как устроен учебный пример",
              <DataReport />,
              event.currentTarget
            )
          }
        >
          <InfoIcon data-icon="inline-start" />О данных
        </Button>
      </section>

      <ToggleGroup
        multiple
        value={comparison.selected}
        onValueChange={chooseDetectors}
        className="lab-detector-cards"
        aria-label="Подходы для сравнения"
      >
        {allResults.map((result) => (
          <Card
            key={result.id}
            className="lab-detector-card"
            style={detectorStyle(result.id)}
            data-selected={comparison.selected.includes(result.id)}
            data-detector-card={result.id}
          >
            <CardHeader>
              <div className="lab-detector-card-head">
                <CardTitle>{meta(result.id).name}</CardTitle>
                <ToggleGroupItem
                  value={result.id}
                  variant="outline"
                  aria-label={`Выбрать ${meta(result.id).name} для сравнения`}
                  data-detector={result.id}
                >
                  {comparison.selected.includes(result.id) && (
                    <CheckIcon data-icon="inline-start" />
                  )}
                  {comparison.selected.includes(result.id)
                    ? "Выбран"
                    : "Выбрать"}
                </ToggleGroupItem>
              </div>
              <CardDescription>{meta(result.id).description}</CardDescription>
            </CardHeader>
            <CardContent>
              <p className="lab-card-metric-label">
                Точность срабатываний · Precision
              </p>
              <p className="lab-kpi-value">{percent(result.precision)}</p>
              <dl className="lab-card-bottom">
                <div>
                  <dt>Найдено fraud</dt>
                  <dd>
                    {result.tp}
                    <small> / 100</small>
                  </dd>
                </div>
                <div>
                  <dt>Ложных срабатываний</dt>
                  <dd>{result.fp}</dd>
                </div>
                <div>
                  <dt>Порог</dt>
                  <dd>{decimal(result.threshold)}</dd>
                </div>
              </dl>
            </CardContent>
          </Card>
        ))}
      </ToggleGroup>

      <Card className="lab-comparison">
        <CardHeader>
          <CardTitle>
            <h2>Качество и ошибки</h2>
          </CardTitle>
          <CardDescription>
            Выбрано {results.length} из 3 · одни и те же 1 000 операций
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ChartHints results={results}>
            <Tabs
              value={comparison.view}
              onValueChange={(value) =>
                updateComparison({ view: value as View })
              }
            >
              <TabsList className="moving-segments" aria-label="Представление сравнения">
                <TabsTrigger
                  value="metrics"
                  data-action="lab-view"
                  data-view="metrics"
                >
                  Метрики
                </TabsTrigger>
                <TabsTrigger
                  value="errors"
                  data-action="lab-view"
                  data-view="errors"
                >
                  Ошибки
                </TabsTrigger>
                <TabsTrigger
                  value="threshold"
                  data-action="lab-view"
                  data-view="threshold"
                >
                  Порог
                </TabsTrigger>
              </TabsList>
              <TabsContent value="metrics">
                <MetricsView results={results} />
              </TabsContent>
              <TabsContent value="errors">
                <ErrorsView results={results} />
              </TabsContent>
              <TabsContent value="threshold">
                <ThresholdView
                  results={results}
                  active={comparison.active}
                  onActive={(active) => updateComparison({ active })}
                  onThreshold={(value) =>
                    updateComparison({
                      thresholds: {
                        ...comparison.thresholds,
                        [comparison.active]: value,
                      },
                    })
                  }
                />
              </TabsContent>
            </Tabs>
          </ChartHints>
          <section className="lab-table-section">
            <div className="lab-table-heading">
              <div>
                <h3>Все значения рядом</h3>
                <p className="lab-muted">Текущие пороги выбранных подходов.</p>
              </div>
              <Button
                variant="ghost"
                data-action="lab-select-all"
                onClick={() =>
                  chooseDetectors(DEMO_DETECTORS.map((item) => item.id))
                }
              >
                <LayersIcon data-icon="inline-start" />
                Выбрать все
              </Button>
            </div>
            <p className="lab-scroll-hint">
              Таблица прокручивается по горизонтали.
            </p>
            <div
              className="lab-table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Сводная таблица выбранных детекторов"
            >
              <Table className="lab-metrics">
                <TableCaption className="sr-only">
                  Расчёт по учебному примеру LAB-DEMO-001, не оценка обученных
                  моделей SafeFlow.
                </TableCaption>
                <TableHeader>
                  <TableRow>
                    {[
                      "Подход",
                      "Precision",
                      "Recall",
                      "AP",
                      "Порог",
                      "TP",
                      "FP",
                      "FN",
                      "TN",
                    ].map((label) => (
                      <TableHead scope="col" key={label}>
                        {label}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {results.map((result) => (
                    <TableRow key={result.id} data-result-row={result.id}>
                      <TableHead scope="row">
                        <span
                          className="lab-table-detector"
                          style={detectorStyle(result.id)}
                        >
                          <i />
                          {meta(result.id).name}
                        </span>
                      </TableHead>
                      <TableCell>{percent(result.precision)}</TableCell>
                      <TableCell>{percent(result.recall)}</TableCell>
                      <TableCell>{metricValue("ap", result.ap)}</TableCell>
                      <TableCell>{decimal(result.threshold)}</TableCell>
                      {(["tp", "fp", "fn", "tn"] as const).map((key) => (
                        <TableCell key={key}>{result[key]}</TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <p className="lab-caption">
              Precision и recall рассчитаны при выбранном пороге. AP объединяет
              точки по всем scores и от текущего порога не зависит. При нулевой
              выдаче precision показан как 0.
            </p>
          </section>
        </CardContent>
      </Card>

      <section aria-labelledby="lab-history-title">
        <div className="lab-section-heading">
          <h2 id="lab-history-title">Запуски экспериментов</h2>
          <p className="lab-muted">
            Отдельная демонстрация настройки и фоновых состояний. Эти запуски не
            меняют учебный пример выше.
          </p>
        </div>
        <div className="lab-bottom-grid">
          <Card>
            <CardHeader>
              <CardTitle>История запусков</CardTitle>
              <CardDescription>Все записи - демонстрационные.</CardDescription>
            </CardHeader>
            <CardContent>
              <ul className="lab-history">
                {[...runs, ...HISTORY].slice(0, 4).map((run) => (
                  <li key={run.id}>
                    <Button
                      variant="ghost"
                      className="lab-history-row"
                      data-action="lab-history"
                      data-run={run.id}
                      aria-label={`Открыть ${run.id}, ${STATUS[run.status]}`}
                      onClick={(event) =>
                        openDialog(
                          `${run.id} · ${STATUS[run.status]}`,
                          <RunReport run={run} />,
                          event.currentTarget
                        )
                      }
                    >
                      <span>
                        <strong>{run.id}</strong>
                        <small>
                          {HISTORY.some((item) => item.id === run.id)
                            ? "Учебная запись"
                            : "В этой вкладке"}{" "}
                          · seed {run.config.seed}
                        </small>
                      </span>
                      <StatusBadge status={run.status} />
                      <ArrowRightIcon data-icon="inline-end" />
                    </Button>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>
                <h3>Конфигурация EXP-024</h3>
              </CardTitle>
              <CardDescription>
                30 000 событий · fraud 5% · seed 42 · демо завершения
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Split calibration={SAVED.config.calibration} label={SAVED.id} />
            </CardContent>
            <CardFooter className="lab-saved-actions">
              <Button
                variant="ghost"
                data-action="lab-report"
                onClick={(event) =>
                  openDialog(
                    "EXP-024 · отчёт и конфигурация",
                    <RunReport run={SAVED} />,
                    event.currentTarget
                  )
                }
              >
                <FileTextIcon data-icon="inline-start" />
                Отчёт и конфигурация
              </Button>
              <Button
                variant="ghost"
                data-action="lab-model-checks"
                onClick={(event) =>
                  openDialog(
                    "Перед активацией модели",
                    <ActivationReport />,
                    event.currentTarget
                  )
                }
              >
                <ShieldCheckIcon data-icon="inline-start" />
                Перед активацией
              </Button>
            </CardFooter>
          </Card>
        </div>
      </section>
      <p className="lab-caption">
        Учебные scores заданы вручную для разбора интерфейса, обучение не
        выполняется. Параметры, выбор сравнения и запуски сохраняются до
        перезагрузки вкладки; демо продолжает этапы при смене раздела.
      </p>

      <Dialog
        open={!!dialog}
        onOpenChange={(open) => {
          if (!open) setDialog(null)
        }}
      >
        <DialogContent
          className="lab-workspace lab-dialog"
          finalFocus={() =>
            dialogTrigger.current?.isConnected
              ? dialogTrigger.current
              : newButton.current
          }
        >
          <DialogHeader>
            <DialogTitle>{dialog?.title}</DialogTitle>
            <DialogDescription>
              Демонстрационная лаборатория SafeFlow
            </DialogDescription>
          </DialogHeader>
          {dialog?.body}
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialog(null)}>
              Закрыть
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
