import { useCallback, useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { FlaskConical, Play, RefreshCw } from "lucide-react"
import { api, apiResponse, errorMessage } from "../api/http"
import {
  mergeSavedRuns,
  measuredRates,
  normalizeSavedMetrics,
} from "../api/lab-history"
import { createLabRunCommand, labCommandStorage } from "../api/lab-command"
import LabAnalysis from "./LabAnalysis"
import GenerationControls from "./GenerationControls"
import FinancialSandbox from "./FinancialSandbox"
import LabSectionNavigation from "./LabSectionNavigation"
import { focusLabSection } from "./lab-section-focus"
import type { Session } from "../api/contracts"
import {
  releaseActions,
  savedModelDescription,
} from "../api/release-capabilities"
import type { ReleaseCapabilities } from "../api/release-capabilities"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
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
import "./lab.css"
import "./live-lab.css"

type Model = {
  artifact_id: string
  model_status: string
  activation_allowed: boolean
  feasible: boolean | null
  threshold: number | null
  features_version: string | null
  reload_verified: boolean
}
type World = {
  id: string
  name: string
  clock: string
  artifact_id: string | null
  detector_mode: string
}
type Overview = {
  execution_mode: string
  capabilities: ReleaseCapabilities
  models: Model[]
  worlds: World[]
  research_reports: { name: string; result: string; path: string }[]
}
type Run = {
  id: string
  state: string
  position: number
  total: number
  world: string | null
  config: { mode: string; seed: number }
  metrics: Record<string, unknown>
  error: string
  created_at: string | null
  started_at: string | null
  finished_at: string | null
  updated_at: string
  manifest: Record<string, unknown>
  errors?: {
    event_id: string
    scenario: string
    actual: boolean
    flagged: boolean
  }[]
}
const labels: Record<string, string> = {
  queued: "В очереди",
  running: "Выполняется",
  paused: "Пауза",
  cancelled: "Отменён",
  failed: "Ошибка",
  interrupted: "Прерван",
  succeeded: "Завершён",
}
const percent = (value: number | null) =>
  value === null ? "Нет данных" : `${(value * 100).toFixed(2)}%`
const worldTime = (value: string | undefined) =>
  value
    ? `${new Intl.DateTimeFormat("ru-RU", {
        timeZone: "Europe/Moscow",
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
        .format(new Date(value))
        .replaceAll(".", "-")
        .replace(",", "")} МСК`
    : "Нет данных"
const names: Record<string, string> = {
  rules: "Правила",
  ml: "Модель",
  hybrid: "Гибрид",
  saved: "Сохранённая матрица",
}

type RunCommand = ReturnType<typeof createLabRunCommand<Run>>
const runHints: Record<string, string> = {
  queued:
    "Задание в очереди. Worker ещё не начал эту подачу; ожидание не означает обработку попыток.",
  running:
    "Worker обрабатывает поток. Прогресс меняется только после сохранения результата попытки.",
  paused:
    "Подача приостановлена. Уже созданные банковские платежи продолжают свой жизненный цикл.",
  interrupted:
    "Связь с выполнявшим задание worker потеряна. Это не обычное ожидание в очереди. Продолжение восстановит подачу с сохранённой позиции.",
  failed:
    "Обработка завершилась ошибкой. После устранения причины можно продолжить с сохранённой позиции.",
  cancelled:
    "Подача остановлена. Результаты и уже созданные платежи сохранены.",
  succeeded:
    "Все попытки обработаны. Завершение потока не означает, что каждый банковский платёж исполнен: часть может ожидать решения.",
}
function RunTiming({ run }: { run: Run }) {
  const [now, setNow] = useState(() => Date.now())
  const ticking =
    !!run.started_at &&
    !run.finished_at &&
    ["running", "queued"].includes(run.state)
  useEffect(() => {
    if (!ticking) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [ticking])
  const end = run.finished_at ?? (!ticking ? run.updated_at : null)
  const elapsed = run.started_at
    ? Math.max(
        0,
        ((end ? Date.parse(end) : now) - Date.parse(run.started_at)) / 1000
      )
    : null
  return (
    <div className="live-lab-run-timing">
      <dl>
        <div>
          <dt>Создан</dt>
          <dd>{worldTime(run.created_at ?? undefined)}</dd>
        </div>
        <div>
          <dt>Первый старт</dt>
          <dd>{worldTime(run.started_at ?? undefined)}</dd>
        </div>
        <div>
          <dt>Завершён / остановлен</dt>
          <dd>{worldTime(run.finished_at ?? undefined)}</dd>
        </div>
        <div>
          <dt>Последняя запись сервера</dt>
          <dd>{worldTime(run.updated_at)}</dd>
        </div>
        <div>
          <dt>
            От первого старта
            {!ticking && !run.finished_at ? " до последней записи" : ""}
          </dt>
          <dd>
            {elapsed === null
              ? "Нет данных"
              : `${elapsed.toLocaleString("ru-RU", { maximumFractionDigits: 3 })} с`}
          </dd>
        </div>
      </dl>
      <p className="lab-caption">
        Реальное время, МСК. Длительность включает паузы и повторные попытки;
        это не время CPU. Таймер не подтверждает активность worker. Для старых
        запусков неизвестные отметки не восстанавливаются.
      </p>
    </div>
  )
}
export default function LiveLab() {
  const [context, setContext] = useState<{
    userId: string
    command: RunCommand
  } | null>(null)
  const [error, setError] = useState("")
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const abort = new AbortController()
    api<Session>("/api/session/", undefined, abort.signal)
      .then((session) => {
        if (!session.authenticated || !session.user)
          throw new Error("Войдите заново, чтобы открыть лабораторию.")
        const userId = String(session.user.id)
        const command = createLabRunCommand<Run>(
          (body) => api("/api/lab/runs/", body),
          labCommandStorage(sessionStorage, userId)
        )
        if (!abort.signal.aborted) {
          setContext({ userId, command })
          setError("")
        }
      })
      .catch((cause) => {
        if (!abort.signal.aborted) setError(errorMessage(cause))
      })
    return () => abort.abort()
  }, [retry])
  if (context)
    return (
      <LiveLabWorkspace
        key={context.userId}
        command={context.command}
        userId={context.userId}
      />
    )
  return (
    <div className="lab-workspace">
      {error ? (
        <Alert role="alert">
          <AlertTitle>Лаборатория недоступна</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
          <Button
            variant="outline"
            onClick={() => setRetry((value) => value + 1)}
          >
            Повторить
          </Button>
        </Alert>
      ) : (
        <p role="status">Проверяем сессию лаборатории…</p>
      )}
    </div>
  )
}
export function BankDetectorCard({
  overview,
  world,
  model,
  mode,
  busy,
  onWorldChange,
  onModelChange,
  onModeChange,
  onActivate,
  onAdvance,
}: {
  overview: Overview | null
  world: string
  model: string
  mode: string
  busy: boolean
  onWorldChange: (value: string) => void
  onModelChange: (value: string) => void
  onModeChange: (value: string) => void
  onActivate: () => void
  onAdvance: () => void
}) {
  const actions = releaseActions(overview?.capabilities, world, "")
  const metadataOnly =
    overview?.execution_mode === "saved_read" ||
    overview?.execution_mode === "rules_engineering"
  const selectedWorld = overview?.worlds.find((w) => w.id === world)
  const frozen =
    metadataOnly && overview?.capabilities.frozen_world_ids?.includes(world)
  const engineeringRules =
    overview?.execution_mode === "rules_engineering" &&
    !frozen &&
    actions.worldWrite &&
    overview.capabilities.engineering_world_ids?.includes(world)
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          {metadataOnly ? "Сохранённый каталог моделей" : "Детектор банка"}
        </CardTitle>
        <CardDescription>
          {metadataOnly
            ? "Сведения о сохранённых моделях без их загрузки. Каталог не показывает, какой детектор оценил архивную операцию."
            : "Выбор действует только для следующих операций. Прежние оценки сохраняются."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <FieldGroup>
          <Field>
            <FieldLabel htmlFor="bank-world">Синтетический мир</FieldLabel>
            <NativeSelect
              id="bank-world"
              value={world}
              onChange={(e) => onWorldChange(e.target.value)}
            >
              {overview?.worlds.map((w) => (
                <NativeSelectOption key={w.id} value={w.id}>
                  {w.name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          {frozen && (
            <Alert>
              <AlertTitle>Архивный мир</AlertTitle>
              <AlertDescription>
                Режим, источник и решение смотрите в сохранённой карточке
                операции. Каталог моделей ниже не определяет детектор архивных
                операций.
              </AlertDescription>
            </Alert>
          )}
          {engineeringRules && (
            <Alert>
              <AlertTitle>Учебный мир: только правила</AlertTitle>
              <AlertDescription>
                Новые операции в этом мире проверяются правилами. Сохранённые
                модели из каталога не используются.
              </AlertDescription>
            </Alert>
          )}
          {!metadataOnly && (
            <>
              <Field>
                <FieldLabel htmlFor="bank-model">Артефакт</FieldLabel>
                <NativeSelect
                  id="bank-model"
                  disabled={!actions.privateCompute || !actions.worldWrite}
                  value={model}
                  onChange={(e) => onModelChange(e.target.value)}
                >
                  {overview?.models.map((m) => (
                    <NativeSelectOption
                      key={m.artifact_id}
                      value={m.artifact_id}
                    >
                      {m.artifact_id.slice(0, 24)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="bank-mode">Режим детектора</FieldLabel>
                <NativeSelect
                  id="bank-mode"
                  disabled={!actions.privateCompute || !actions.worldWrite}
                  value={mode}
                  onChange={(e) => onModeChange(e.target.value)}
                >
                  <NativeSelectOption value="rules">Правила</NativeSelectOption>
                  <NativeSelectOption value="ml">Модель</NativeSelectOption>
                  <NativeSelectOption value="hybrid">Гибрид</NativeSelectOption>
                </NativeSelect>
              </Field>
            </>
          )}
          {overview?.models.map((m) => (
            <Alert key={m.artifact_id}>
              <AlertTitle>
                {metadataOnly
                  ? "Сохранённые метаданные"
                  : m.activation_allowed
                    ? "Pipeline проверен"
                    : "Артефакт недоступен"}
              </AlertTitle>
              <AlertDescription>
                {metadataOnly && <p>ID модели: {m.artifact_id}</p>}
                {savedModelDescription(m, metadataOnly)}
              </AlertDescription>
            </Alert>
          ))}
          {!metadataOnly && (
            <>
              <Button
                disabled={
                  busy || !actions.privateCompute || !actions.worldWrite
                }
                onClick={onActivate}
              >
                Применить детектор
              </Button>
              <p>Сейчас: {selectedWorld?.detector_mode ?? "Нет данных"}</p>
            </>
          )}
          {metadataOnly && <p>ID мира: {selectedWorld?.id ?? "Нет данных"}</p>}
          <p>Время мира: {worldTime(selectedWorld?.clock)}</p>
          <Button
            variant="outline"
            disabled={busy || !world || !actions.worldWrite}
            onClick={onAdvance}
          >
            Продвинуть время на 24 часа
          </Button>
          <p className="lab-caption">
            {actions.worldWrite
              ? "Часы учебного мира влияют на сроки подтверждения и кредита. Сохранённые миры B179 не меняются."
              : "Этот мир доступен для чтения. Для новых операций выберите учебный банк в «Моём банке»."}
          </p>
        </FieldGroup>
      </CardContent>
    </Card>
  )
}
function LiveLabWorkspace({
  command,
  userId,
}: {
  command: RunCommand
  userId: string
}) {
  const [overview, setOverview] = useState<Overview | null>(null)
  const [runs, setRuns] = useState<Run[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [totalRuns, setTotalRuns] = useState(0)
  const [historyBusy, setHistoryBusy] = useState(false)
  const expandedHistory = useRef(false)
  const refreshSequence = useRef(0)
  const [selected, setSelected] = useState<Run | null>(null)
  const requestedResultFocus = useRef<string | null>(null)
  const [comparisonRequest, setComparisonRequest] = useState<{
    id: string
    sequence: number
  } | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [world, setWorld] = useState("")
  const [model, setModel] = useState("")
  const [mode, setMode] = useState("rules")
  const [pending, setPending] = useState(() => command.pending)
  const [initialConfig] = useState(() => command.pending?.body)
  const working = useRef(false)
  const refresh = useCallback(async () => {
    const sequence = ++refreshSequence.current
    const [data, list] = await Promise.all([
      api<Overview>("/api/lab/"),
      apiResponse<Run[]>("/api/lab/runs/"),
    ])
    if (sequence !== refreshSequence.current) return
    setOverview(data)
    setRuns((current) => mergeSavedRuns(current, list.data))
    setTotalRuns(Number(list.headers.get("X-Lab-Total") ?? list.data.length))
    if (!expandedHistory.current)
      setNextCursor(list.headers.get("X-Lab-Next-Cursor"))
    setWorld((current) => current || data.worlds[0]?.id || "")
    setModel((current) => current || data.models[0]?.artifact_id || "")
  }, [])
  async function loadOlderRuns() {
    if (!nextCursor || historyBusy) return
    expandedHistory.current = true
    setHistoryBusy(true)
    try {
      const page = await apiResponse<Run[]>(
        `/api/lab/runs/?cursor=${encodeURIComponent(nextCursor)}&limit=100`
      )
      setRuns((current) => mergeSavedRuns(current, page.data))
      setNextCursor(page.headers.get("X-Lab-Next-Cursor"))
      setTotalRuns(Number(page.headers.get("X-Lab-Total") ?? 0))
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setHistoryBusy(false)
    }
  }
  useEffect(() => {
    let alive = true
    const load = () => {
      void refresh().catch((e) => {
        if (alive) setError(errorMessage(e))
      })
    }
    load()
    const timer = setInterval(load, 3000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [refresh])
  const selectedId = selected?.id
  useEffect(() => {
    if (
      selectedId &&
      requestedResultFocus.current === selectedId &&
      focusLabSection("lab-selected-run")
    )
      requestedResultFocus.current = null
  }, [selected, selectedId])
  useEffect(() => {
    if (!selectedId) return
    const abort = new AbortController()
    const timer = setInterval(() => {
      void api<Run>(`/api/lab/runs/${selectedId}/`, undefined, abort.signal)
        .then(setSelected)
        .catch((cause) => {
          if (!abort.signal.aborted) setError(errorMessage(cause))
        })
    }, 3000)
    return () => {
      abort.abort()
      clearInterval(timer)
    }
  }, [selectedId])
  async function act(work: () => Promise<unknown>) {
    if (working.current) return
    working.current = true
    setBusy(true)
    setError("")
    try {
      await work()
      await refresh()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      working.current = false
      setBusy(false)
    }
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const body = pending?.body ?? {
      n: Number(form.get("n")),
      seed: Number(form.get("seed")),
      fraud_ratio: String(form.get("fraud_ratio")),
      duration_days: Number(form.get("duration_days")),
      clients: Number(form.get("clients")),
      pace_per_second: Number(form.get("pace")),
      mode: String(form.get("mode")),
      artifact_id: String(form.get("artifact") || "") || null,
    }
    await act(async () => {
      const request = command.submit(body)
      setPending(command.pending)
      try {
        setSelected(await request)
      } finally {
        setPending(command.pending)
      }
    })
  }
  const actions = releaseActions(
    overview?.capabilities,
    world,
    selected?.id ?? "",
    selected?.world
  )
  const selectedMetrics = normalizeSavedMetrics(selected?.metrics)
  return (
    <div className="lab-workspace">
      <div className="lab-page-heading">
        <div>
          <h1>Лаборатория</h1>
          <p className="lab-muted">
            Сохранённые результаты, входы детектора и проверка правил.
          </p>
        </div>
        <Button
          variant="outline"
          disabled={busy}
          onClick={() => void act(refresh)}
        >
          <RefreshCw data-icon="inline-start" />
          Обновить
        </Button>
      </div>
      <LabSectionNavigation privateCompute={actions.privateCompute} />
      <section
        className="live-lab-context"
        aria-label="Ограничения и справка лаборатории"
      >
        <div className="live-lab-quality">
          <FlaskConical aria-hidden="true" />
          <p>
            <strong>Качество детектора не принято.</strong> Результаты
            синтетические; банковская эффективность не подтверждена.
          </p>
        </div>
        <details className="live-lab-guide">
          <summary>Миры, данные и порядок разбора</summary>
          <div className="live-lab-guide-body">
            <p>
              {actions.privateCompute
                ? "Лаборатория подаёт синтетические попытки и сохраняет оценки детектора. Выберите сценарий по нужному результату."
                : "Выберите сохранённый запуск в сравнении: паспорт объясняет происхождение данных, карточка попытки - входы и решение, матрица ошибок - расхождение с разметкой. В отдельном учебном запуске можно проверить правила на четырёх заданных вручную строках."}
            </p>
            {actions.privateCompute && (
              <div>
                <ol>
                  <li>
                    <strong>Ручной перевод.</strong> Откройте{" "}
                    <a href="#client">Мой банк</a> и выберите счёт
                    демонстрационного банка. Этот мир сохраняет переводы между
                    посещениями; генератор для него не нужен.
                  </li>
                  <li>
                    <strong>Только оценки и метрики.</strong> Выберите
                    «Аналитический, без денег». Поток проверяет правила и
                    выбранную модель, не создаёт счетов и платежей. Результат
                    появится здесь после завершения.
                  </li>
                  <li>
                    <strong>Вся банковская цепочка.</strong> Выберите
                    «Банковский, отдельный мир» и запустите поток. После первого
                    обработанного события появится мир «Поток …». В{" "}
                    <a href="#analyst">Аналитике</a> выберите этот же мир для
                    проверки платежей; в <a href="#client">Моём банке</a> - свой
                    счёт этого мира. Доступ зависит от роли пользователя.
                  </li>
                </ol>
                <p className="lab-caption">
                  Для первого знакомства оставьте 30 попыток, 3 участников и
                  темп 5. Во время банковской подачи ручные операции и перевод
                  времени этого мира заблокированы. После завершения или
                  остановки подачи мир и его платежи сохраняются.
                </p>
              </div>
            )}
            <p className="lab-caption">
              Ошибка детектора и состояние платежа имеют разный смысл.
              Заключение аналитика не меняет эталон генератора или сохранённый
              score.
            </p>
          </div>
        </details>
      </section>
      {error && (
        <Alert variant="destructive" role="alert">
          <AlertTitle>Действие не завершено</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {pending && (
        <Alert role="status">
          <AlertTitle>Уточняем результат запуска</AlertTitle>
          <AlertDescription>
            Конфигурация сохранена. Повторный запрос продолжит то же
            распоряжение, в том числе после обновления страницы.
          </AlertDescription>
        </Alert>
      )}
      {!overview && !error && <p role="status">Загрузка лаборатории…</p>}
      <LabAnalysis
        runs={runs}
        userId={userId}
        capabilities={overview?.capabilities}
        selectionRequest={comparisonRequest}
      />
      {actions.privateCompute && (
        <GenerationControls actor={userId} runs={runs} onCreated={refresh} />
      )}
      {actions.privateCompute && <FinancialSandbox actor={userId} />}
      <div className="lab-bottom-grid">
        {actions.privateCompute && (
          <Card>
            <CardHeader>
              <CardTitle>Новый поток</CardTitle>
              <CardDescription>
                Существующий generator.v2. Результаты служат проверке работы
                стенда; это не новые приёмочные испытания модели.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={(e) => void submit(e)}>
                <FieldGroup>
                  <Field>
                    <FieldLabel htmlFor="lab-n">Попытки</FieldLabel>
                    <Input
                      id="lab-n"
                      name="n"
                      type="number"
                      min="1"
                      max="30000"
                      defaultValue={initialConfig?.n ?? 30}
                      required
                      disabled={!!pending}
                    />
                    <FieldDescription>
                      Сколько синтетических попыток обработать: от 1 до 30 000.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-seed">Seed</FieldLabel>
                    <Input
                      id="lab-seed"
                      name="seed"
                      type="number"
                      min="0"
                      max="2147483647"
                      defaultValue={initialConfig?.seed ?? 42}
                      required
                      disabled={!!pending}
                    />
                    <FieldDescription>
                      Seed задаёт воспроизводимый исходный поток при тех же
                      параметрах.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-days">
                      Длительность, дней
                    </FieldLabel>
                    <Input
                      id="lab-days"
                      name="duration_days"
                      type="number"
                      min="1"
                      max="365"
                      defaultValue={initialConfig?.duration_days ?? 30}
                      required
                      disabled={!!pending}
                    />
                    <FieldDescription>
                      Период внутри синтетического мира, а не время ожидания
                      перед экраном.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-clients">Участники</FieldLabel>
                    <Input
                      id="lab-clients"
                      name="clients"
                      type="number"
                      min="2"
                      max="300"
                      defaultValue={initialConfig?.clients ?? 3}
                      required
                      disabled={!!pending}
                    />
                    <FieldDescription>
                      Число синтетических участников. В банковском режиме первый
                      участник связан с вашим пользователем.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-ratio">Доля fraud</FieldLabel>
                    <NativeSelect
                      id="lab-ratio"
                      name="fraud_ratio"
                      defaultValue={initialConfig?.fraud_ratio ?? "0.05"}
                      disabled={!!pending}
                    >
                      <NativeSelectOption value="0.01">1%</NativeSelectOption>
                      <NativeSelectOption value="0.05">5%</NativeSelectOption>
                      <NativeSelectOption value="0.1">10%</NativeSelectOption>
                    </NativeSelect>
                    <FieldDescription>
                      Доля скрытой fraud-разметки генератора для расчёта метрик.
                      Детектор её не получает; на малом потоке доля округляется.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-pace">
                      Максимальный темп, попыток/с
                    </FieldLabel>
                    <Input
                      id="lab-pace"
                      name="pace"
                      type="number"
                      min="1"
                      max="100"
                      defaultValue={initialConfig?.pace_per_second ?? 5}
                      required
                      disabled={!!pending}
                    />
                    <FieldDescription>
                      Верхняя граница подачи. Генерация, очередь и расчёт могут
                      занимать больше времени.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-mode">Режим</FieldLabel>
                    <NativeSelect
                      id="lab-mode"
                      name="mode"
                      defaultValue={initialConfig?.mode ?? "analytical"}
                      disabled={!!pending}
                    >
                      <NativeSelectOption value="analytical">
                        Аналитический, без денег
                      </NativeSelectOption>
                      <NativeSelectOption value="banking">
                        Банковский, отдельный мир
                      </NativeSelectOption>
                    </NativeSelect>
                    <FieldDescription>
                      Аналитический режим сохраняет оценки; банковский
                      дополнительно создаёт платежи и движение учебных денег в
                      новом мире.
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="lab-artifact">
                      Оценка моделью
                    </FieldLabel>
                    <NativeSelect
                      id="lab-artifact"
                      name="artifact"
                      defaultValue={initialConfig?.artifact_id ?? ""}
                      disabled={!!pending}
                    >
                      <NativeSelectOption value="">
                        Только правила
                      </NativeSelectOption>
                      {overview?.models.map((m) => (
                        <NativeSelectOption
                          key={m.artifact_id}
                          value={m.artifact_id}
                          disabled={!m.activation_allowed}
                        >
                          Logistic · {m.artifact_id.slice(0, 12)}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                    <FieldDescription>
                      Выберите сохранённую модель или оставьте правила. Этот
                      запуск не обучает модель и не подбирает порог.
                    </FieldDescription>
                  </Field>
                  <Button type="submit" disabled={busy || !overview}>
                    <Play data-icon="inline-start" />
                    {pending ? "Уточнить результат запуска" : "Запустить поток"}
                  </Button>
                </FieldGroup>
              </form>
            </CardContent>
          </Card>
        )}
        <BankDetectorCard
          overview={overview}
          world={world}
          model={model}
          mode={mode}
          busy={busy}
          onWorldChange={setWorld}
          onModelChange={setModel}
          onModeChange={setMode}
          onActivate={() =>
            void act(() =>
              api(`/api/lab/worlds/${world}/activate/`, {
                artifact_id: model,
                mode,
              })
            )
          }
          onAdvance={() =>
            void act(() =>
              api(`/api/worlds/${world}/advance/`, { seconds: 86400 })
            )
          }
        />
      </div>
      <Card id="lab-runs">
        <CardHeader>
          <CardTitle>Запуски</CardTitle>
          <CardDescription>
            Прогресс и результаты хранятся на сервере.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <p className="lab-caption">
            Загружено {runs.length} из {totalRuns} сохранённых запусков. Они
            доступны в сравнении и копировании настроек.
          </p>
          {nextCursor && (
            <Button
              variant="outline"
              disabled={historyBusy}
              onClick={() => void loadOlderRuns()}
            >
              {historyBusy
                ? "Загружаем историю…"
                : "Загрузить более ранние запуски"}
            </Button>
          )}
          {runs.length === 0 ? (
            <p>Запусков пока нет.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Запуск</TableHead>
                  <TableHead>Режим</TableHead>
                  <TableHead>Состояние</TableHead>
                  <TableHead>Прогресс</TableHead>
                  <TableHead>Разбор</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {runs.map((run) => (
                  <TableRow key={run.id}>
                    <TableCell>
                      <Button
                        variant="link"
                        className="whitespace-nowrap"
                        onClick={() =>
                          void act(async () => {
                            const result = await api<Run>(
                              `/api/lab/runs/${run.id}/`
                            )
                            requestedResultFocus.current = result.id
                            setSelected(result)
                          })
                        }
                      >
                        {run.id.slice(0, 8)}
                      </Button>
                    </TableCell>
                    <TableCell>
                      {run.config.mode === "banking" ? "Банк" : "Аналитика"}
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline">
                        {labels[run.state] ?? run.state}
                      </Badge>
                      <p className="lab-caption">
                        Обновлён: {worldTime(run.updated_at)}
                      </p>
                    </TableCell>
                    <TableCell>
                      {run.position} / {run.total}
                    </TableCell>
                    <TableCell>
                      {run.state === "succeeded" && (
                        <Button
                          variant="outline"
                          disabled={busy}
                          onClick={() =>
                            setComparisonRequest((previous) => ({
                              id: run.id,
                              sequence: (previous?.sequence ?? 0) + 1,
                            }))
                          }
                        >
                          Взять как А
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
      {selected && (
        <Card id="lab-selected-run" tabIndex={-1}>
          <CardHeader>
            <CardTitle>Результат {selected.id.slice(0, 8)}</CardTitle>
            <CardDescription>
              <Badge variant="outline">
                {labels[selected.state] ?? selected.state}
              </Badge>{" "}
              {selected.position} / {selected.total}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <p role="status">{runHints[selected.state] ?? selected.state}</p>
            <progress
              className="live-lab-progress"
              aria-label="Сохранённые результаты попыток"
              value={selected.position}
              max={Math.max(1, selected.total)}
            />
            <p>
              {selected.position} из {selected.total} попыток сохранено (
              {selected.total
                ? Math.floor((100 * selected.position) / selected.total)
                : 0}
              %). Обновление данных - каждые 3 секунды.
            </p>
            <RunTiming key={selected.id} run={selected} />
            {selected.world && (
              <p className="lab-caption">
                Мир запуска: «Поток {selected.world.slice(0, 8)}». Откройте{" "}
                <a href="#analyst">Аналитика</a> или{" "}
                <a href="#client">Мой банк</a> и выберите этот мир / свой счёт в
                нём.
              </p>
            )}
            {actions.privateCompute && actions.runWrite && (
              <div className="lab-form-actions">
                {["queued", "running"].includes(selected.state) && (
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() =>
                      void act(async () =>
                        setSelected(
                          await api<Run>(
                            `/api/lab/runs/${selected.id}/pause/`,
                            {}
                          )
                        )
                      )
                    }
                  >
                    Пауза
                  </Button>
                )}
                {["paused", "failed", "interrupted"].includes(
                  selected.state
                ) && (
                  <Button
                    disabled={busy}
                    onClick={() =>
                      void act(async () =>
                        setSelected(
                          await api<Run>(
                            `/api/lab/runs/${selected.id}/resume/`,
                            {}
                          )
                        )
                      )
                    }
                  >
                    Продолжить
                  </Button>
                )}
                {!["succeeded", "cancelled"].includes(selected.state) && (
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() =>
                      void act(async () =>
                        setSelected(
                          await api<Run>(
                            `/api/lab/runs/${selected.id}/cancel/`,
                            {}
                          )
                        )
                      )
                    }
                  >
                    Остановить поток
                  </Button>
                )}
              </div>
            )}
            {selected.error && (
              <p role="alert">Ошибка обработки: {selected.error}</p>
            )}
            {selectedMetrics.quality_status && (
              <p className="lab-caption">
                Сохранённый статус качества:{" "}
                <code>{selectedMetrics.quality_status}</code>. Наличие матрицы
                не подтверждает банковскую эффективность.
              </p>
            )}
            {!selectedMetrics.detectors.length &&
              !selectedMetrics.unreadable.length && (
                <p>
                  {selectedMetrics.format === "empty"
                    ? "В сохранённом результате нет матрицы ошибок."
                    : "Формат сохранённых метрик не удалось прочитать."}{" "}
                  Доли недоступны; отсутствие метрик не подтверждает качество.
                </p>
              )}
            {selectedMetrics.detectors.length > 0 && (
              <div className="lab-detector-cards">
                {selectedMetrics.detectors.map((m) => {
                  const rates = measuredRates(m.confusion_matrix)
                  return (
                    <Card key={m.id} className="lab-detector-card">
                      <CardHeader>
                        <CardTitle>{names[m.id] ?? m.id}</CardTitle>
                        <CardDescription>
                          {m.rows} попыток по матрице, {m.fraud_rows}{" "}
                          мошеннических по эталону
                        </CardDescription>
                      </CardHeader>
                      <CardContent>
                        {m.counts_source === "matrix" && (
                          <p className="lab-caption">
                            Счётчики и знаменатели рассчитаны по сохранённой
                            матрице; другие строки запуска сюда не включены.
                          </p>
                        )}
                        {m.counts_mismatch && (
                          <p role="status">
                            Сохранённые счётчики не согласуются с матрицей.
                            Показаны количества строк самой матрицы.
                          </p>
                        )}
                        <dl className="lab-details">
                          <div>
                            <dt>Верные среди тревог (precision)</dt>
                            <dd>
                              {percent(rates.precision)} · {m.flagged_rows}{" "}
                              тревог
                            </dd>
                          </div>
                          <div>
                            <dt>Обнаружено fraud (recall)</dt>
                            <dd>
                              {percent(rates.recall)} · {m.fraud_rows}{" "}
                              мошеннических попыток
                            </dd>
                          </div>
                          <div>
                            <dt>Ложные тревоги среди обычных (FPR)</dt>
                            <dd>
                              {percent(rates.fpr)} · {m.rows - m.fraud_rows}{" "}
                              обычных попыток
                            </dd>
                          </div>
                          <div>
                            <dt>AP</dt>
                            <dd>{percent(m.average_precision)}</dd>
                          </div>
                          <div>
                            <dt>TN / FP / FN / TP</dt>
                            <dd>{m.confusion_matrix.flat().join(" / ")}</dd>
                          </div>
                        </dl>
                        {m.flagged_rows === 0 && (
                          <p>Тревог нет. Это не подтверждение качества.</p>
                        )}
                      </CardContent>
                    </Card>
                  )
                })}
              </div>
            )}
            {selectedMetrics.unreadable.length > 0 && (
              <Alert>
                <AlertTitle>Матрица ошибок недоступна</AlertTitle>
                <AlertDescription>
                  {selectedMetrics.unreadable
                    .map((id) => names[id] ?? id)
                    .join(", ")}
                  : матрица не сохранена или повреждена. Доли не рассчитаны; это
                  не нулевые ошибки и не подтверждение качества.
                </AlertDescription>
              </Alert>
            )}
            <details>
              <summary>Исходные сохранённые метрики</summary>
              <pre className="overflow-auto text-sm">
                {JSON.stringify(selected.metrics, null, 2)}
              </pre>
            </details>
            <details>
              <summary>Ошибки правил на этом потоке</summary>
              {selected.errors?.length ? (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Событие</TableHead>
                      <TableHead>Механизм</TableHead>
                      <TableHead>Ошибка</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {selected.errors.map((row) => (
                      <TableRow key={row.event_id}>
                        <TableCell>{row.event_id.slice(0, 8)}</TableCell>
                        <TableCell>{row.scenario}</TableCell>
                        <TableCell>
                          {row.actual ? "Пропуск" : "Ложная тревога"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              ) : (
                <p>
                  Нет загруженных ошибок. Таблица доступна после завершения;
                  максимум 500 строк.
                </p>
              )}
            </details>
            <details>
              <summary>Конфигурация и происхождение</summary>
              <pre className="overflow-auto text-sm">
                {JSON.stringify(selected.manifest, null, 2)}
              </pre>
            </details>
          </CardContent>
        </Card>
      )}
      {!!overview?.research_reports.length && (
        <details className="live-lab-research">
          <summary>
            Завершённое исследование · исходные отрицательные результаты
          </summary>
          <div className="live-lab-research-body">
            {overview.research_reports.map((report) => (
              <div key={report.name}>
                <h3>{report.name}</h3>
                <p>{report.result}</p>
                <a
                  className="lab-caption"
                  href={report.path}
                  target="_blank"
                  rel="noreferrer"
                >
                  Открыть полный отчёт
                </a>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  )
}
