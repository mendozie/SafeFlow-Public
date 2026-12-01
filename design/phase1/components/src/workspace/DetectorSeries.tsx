import { useEffect, useRef, useState } from "react"
import { api, errorMessage } from "../api/http"
import { generationCommand } from "../api/generation-command"
import { labFailureMessage } from "../api/lab-messages"
import { releaseActions } from "../api/release-capabilities"
import type { ReleaseCapabilities } from "../api/release-capabilities"
import type { SandboxJob } from "../api/lab-analysis"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Field, FieldLabel } from "@/components/ui/field"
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

type Saved = {
  id: string
  state: string
  world: string | null
  total: number
  config: { seed: number }
}
type History = { records: SandboxJob[]; total: number; truncated: boolean }
const percent = (value: number | null | undefined) =>
  value == null ? "Нет знаменателя" : `${(value * 100).toFixed(2)}%`

export default function DetectorSeries({
  runs,
  sourceRunId,
  actor,
  capabilities,
}: {
  runs: Saved[]
  sourceRunId: string
  actor: string
  capabilities?: ReleaseCapabilities
}) {
  const [command] = useState(() =>
    generationCommand(
      sessionStorage,
      `${actor}:detector-series`,
      (path, body) => api(path, body)
    )
  )
  const [parameter, setParameter] = useState("amount_threshold_rub")
  const [values, setValues] = useState("10000, 50000, 100000")
  const [basis, setBasis] = useState("rules")
  const [threshold, setThreshold] = useState("0.5")
  const [extra, setExtra] = useState<string[]>([])
  const [history, setHistory] = useState<History>({
    records: [],
    total: 0,
    truncated: false,
  })
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState(Boolean(command.pending))
  const [error, setError] = useState("")
  const mounted = useRef(true)
  const flight = useRef(false)
  function runWritable(id: unknown) {
    const run = runs.find((row) => row.id === id)
    return (
      capabilities?.private_compute === true &&
      !!run &&
      releaseActions(capabilities, "", run.id, run.world).runWrite
    )
  }
  const selectedRunIds = [...new Set([sourceRunId, ...extra])].slice(0, 3)
  const canStart = selectedRunIds.every(runWritable)
  const pendingRequest = command.pending
  const pendingRow = history.records.find(
    (row) => pendingRequest?.path === `/api/lab/sandbox/${row.id}/retry/`
  )
  const canRetryPending =
    pendingRequest?.path === "/api/lab/detector-series/"
      ? Array.isArray(pendingRequest.input.run_ids) &&
        pendingRequest.input.run_ids.length > 0 &&
        pendingRequest.input.run_ids.every(runWritable)
      : !!pendingRow && runWritable(pendingRow.run_id)
  useEffect(() => {
    mounted.current = true
    const abort = new AbortController()
    api<History>("/api/lab/detector-series/", undefined, abort.signal)
      .then(setHistory)
      .catch((cause) => {
        if (!abort.signal.aborted) setError(errorMessage(cause))
      })
    return () => {
      mounted.current = false
      abort.abort()
    }
  }, [])
  const active = history.records.some(
    (row) => row.state === "queued" || row.state === "running"
  )
  useEffect(() => {
    if (!active) return
    const abort = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        const saved = await api<History>(
          "/api/lab/detector-series/",
          undefined,
          abort.signal
        )
        if (!abort.signal.aborted) setHistory(saved)
      } catch (cause) {
        if (!abort.signal.aborted) setError(errorMessage(cause))
      }
      if (!abort.signal.aborted) timer = setTimeout(() => void refresh(), 1500)
    }
    timer = setTimeout(() => void refresh(), 1000)
    return () => {
      abort.abort()
      clearTimeout(timer)
    }
  }, [active])
  async function operate(row: SandboxJob, action: "cancel" | "retry") {
    if (flight.current || !runWritable(row.run_id)) return
    flight.current = true
    setBusy(true)
    setError("")
    try {
      const path = `/api/lab/sandbox/${row.id}/${action}/`
      if (action === "retry") await command.submit(path, {})
      else await api(path, {})
      const saved = await api<History>("/api/lab/detector-series/")
      if (mounted.current) setHistory(saved)
    } catch (cause) {
      if (mounted.current) setError(errorMessage(cause))
    } finally {
      flight.current = false
      if (mounted.current) {
        setBusy(false)
        setPending(Boolean(command.pending))
      }
    }
  }
  async function start(retry = false) {
    if (flight.current || !(retry ? canRetryPending : canStart)) return
    flight.current = true
    setBusy(true)
    setError("")
    try {
      if (retry) await command.retry()
      else {
        if (
          basis === "hybrid" &&
          parameter !== "threshold" &&
          (!threshold.trim() ||
            !Number.isFinite(Number(threshold)) ||
            Number(threshold) < 0 ||
            Number(threshold) > 1)
        )
          throw new Error("Базовый порог ML должен быть числом от 0 до 1.")
        const raw = values.split(",").map((value) => value.trim())
        const numbers = raw.map(Number)
        if (
          raw.some((value) => !value) ||
          numbers.some((value) => !Number.isFinite(value)) ||
          numbers.length < 2 ||
          numbers.length > 4 ||
          new Set(numbers).size !== numbers.length
        )
          throw new Error(
            "Укажите от двух до четырёх разных чисел через запятую."
          )
        await command.submit("/api/lab/detector-series/", {
          run_ids: selectedRunIds,
          parameter,
          values: numbers,
          basis,
          ...(basis === "hybrid" && parameter !== "threshold"
            ? { threshold: Number(threshold) }
            : {}),
        })
      }
      const saved = await api<History>("/api/lab/detector-series/")
      if (mounted.current) setHistory(saved)
    } catch (cause) {
      if (mounted.current) setError(errorMessage(cause))
    } finally {
      flight.current = false
      if (mounted.current) {
        setBusy(false)
        setPending(Boolean(command.pending))
      }
    }
  }
  const groups = new Map<string, SandboxJob[]>()
  for (const row of history.records) {
    const id = String(row.config.series_id)
    groups.set(id, [...(groups.get(id) ?? []), row])
  }
  return (
    <Card id="detector-series">
      <CardHeader>
        <CardTitle>Серия настроек детектора</CardTitle>
        <CardDescription>
          Меняем один параметр на одних и тех же сохранённых событиях. Можно
          добавить ещё две генерации для проверки разброса. Обучение здесь не
          запускается; каждый результат сохраняется, включая ошибки.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <fieldset
          disabled={busy || pending}
          className="grid gap-4 md:grid-cols-3"
        >
          <Field>
            <FieldLabel htmlFor="detector-series-parameter">
              Параметр
            </FieldLabel>
            <NativeSelect
              id="detector-series-parameter"
              value={parameter}
              onChange={(event) => {
                const value = event.target.value
                setParameter(value)
                setValues(
                  value === "threshold"
                    ? "0.3, 0.5, 0.7"
                    : value === "velocity_count_1h"
                      ? "3, 5, 10"
                      : "10000, 50000, 100000"
                )
                if (value === "threshold") setBasis("ml")
                else setBasis("rules")
              }}
            >
              <NativeSelectOption value="amount_threshold_rub">
                Порог суммы, ₽
              </NativeSelectOption>
              <NativeSelectOption value="velocity_count_1h">
                Число платежей за час
              </NativeSelectOption>
              <NativeSelectOption value="threshold">
                Порог ML
              </NativeSelectOption>
            </NativeSelect>
          </Field>
          <Field>
            <FieldLabel htmlFor="detector-series-values">
              Значения через запятую
            </FieldLabel>
            <Input
              id="detector-series-values"
              value={values}
              onChange={(event) => setValues(event.target.value)}
            />
          </Field>
          <Field>
            <FieldLabel htmlFor="detector-series-basis">
              Основа решения
            </FieldLabel>
            <NativeSelect
              id="detector-series-basis"
              value={basis}
              onChange={(event) => setBasis(event.target.value)}
            >
              {parameter !== "threshold" && (
                <NativeSelectOption value="rules">Правила</NativeSelectOption>
              )}
              {parameter === "threshold" && (
                <NativeSelectOption value="ml">ML</NativeSelectOption>
              )}
              <NativeSelectOption value="hybrid">
                Правила или ML
              </NativeSelectOption>
            </NativeSelect>
          </Field>
          {basis === "hybrid" && parameter !== "threshold" && (
            <Field>
              <FieldLabel htmlFor="detector-series-threshold">
                Фиксированный порог ML
              </FieldLabel>
              <Input
                id="detector-series-threshold"
                type="number"
                min="0"
                max="1"
                step="0.01"
                value={threshold}
                onChange={(event) => setThreshold(event.target.value)}
              />
            </Field>
          )}
          <p className="text-sm md:col-span-3">
            Основная генерация:{" "}
            {sourceRunId
              ? `${sourceRunId.slice(0, 8)} · seed ${runs.find((row) => row.id === sourceRunId)?.config.seed ?? "?"}`
              : "выберите выше"}
            . ML и гибрид требуют совместимых сохранённых оценок модели.
          </p>
          {runs
            .filter(
              (row) => row.state === "succeeded" && row.id !== sourceRunId
            )
            .map((row) => (
              <label key={row.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={extra.includes(row.id)}
                  disabled={
                    !extra.includes(row.id) &&
                    (!runWritable(row.id) || extra.length >= 2)
                  }
                  onChange={(event) =>
                    setExtra((current) =>
                      event.target.checked
                        ? [...current, row.id]
                        : current.filter((id) => id !== row.id)
                    )
                  }
                />
                {row.id.slice(0, 8)} · seed {row.config.seed} · {row.total}{" "}
                событий
              </label>
            ))}
        </fieldset>
        <div className="flex flex-wrap gap-2">
          <Button
            disabled={busy || pending || !canStart}
            onClick={() => void start()}
          >
            Сохранить серию настроек
          </Button>
          {pending && (
            <Button
              variant="outline"
              disabled={busy || !canRetryPending}
              onClick={() => void start(true)}
            >
              Уточнить результат серии
            </Button>
          )}
        </div>
        {error && <p role="alert">{error}</p>}
        {history.truncated && (
          <p>
            Показаны последние {history.records.length} из {history.total}{" "}
            вариантов.
          </p>
        )}
        {[...groups].map(([id, records]) => (
          <details key={id} open={id === history.records[0]?.config.series_id}>
            <summary>
              Серия {id.slice(0, 8)} · {records.length} вариантов
            </summary>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Генерация</TableHead>
                  <TableHead>Значение</TableHead>
                  <TableHead>Обнаружено fraud</TableHead>
                  <TableHead>Ложные тревоги</TableHead>
                  <TableHead>Точность тревог</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {records.map((row) => {
                  const plan = row.config.series_plan as { parameter: string }
                  const rules = row.config.rules as Record<
                    string,
                    unknown
                  > | null
                  return (
                    <TableRow key={row.id}>
                      <TableCell>{row.run_id.slice(0, 8)}</TableCell>
                      <TableCell>
                        {String(
                          plan?.parameter === "threshold"
                            ? row.config.threshold
                            : rules?.[plan?.parameter]
                        )}
                      </TableCell>
                      {row.result ? (
                        <>
                          <TableCell>
                            {row.result.variant.counts.tp} /{" "}
                            {row.result.variant.denominators.recall} ·{" "}
                            {percent(row.result.variant.rates.recall)}
                          </TableCell>
                          <TableCell>
                            {row.result.variant.counts.fp} /{" "}
                            {
                              row.result.variant.denominators
                                .false_positive_rate
                            }{" "}
                            ·{" "}
                            {percent(
                              row.result.variant.rates.false_positive_rate
                            )}
                          </TableCell>
                          <TableCell>
                            {row.result.variant.counts.tp} /{" "}
                            {row.result.variant.denominators.precision} ·{" "}
                            {percent(row.result.variant.rates.precision)}
                          </TableCell>
                        </>
                      ) : (
                        <TableCell colSpan={3}>
                          {row.state === "failed"
                            ? labFailureMessage(row.error)
                            : row.state === "cancelled"
                              ? "Отменён"
                              : row.state === "queued"
                                ? "В очереди"
                                : "Выполняется"}{" "}
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={
                              busy || pending || !runWritable(row.run_id)
                            }
                            onClick={() =>
                              void operate(
                                row,
                                row.state === "failed" ||
                                  row.state === "cancelled"
                                  ? "retry"
                                  : "cancel"
                              )
                            }
                          >
                            {row.state === "failed" || row.state === "cancelled"
                              ? "Повторить"
                              : "Отменить"}
                          </Button>
                        </TableCell>
                      )}
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
            <p className="text-sm">
              Результаты на синтетике. Сравнивайте одинаковые значения между
              генерациями; финальные данные для подбора запрещены.
            </p>
          </details>
        ))}
      </CardContent>
    </Card>
  )
}
