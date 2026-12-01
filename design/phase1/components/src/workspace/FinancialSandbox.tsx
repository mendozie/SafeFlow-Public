import { useEffect, useState } from "react"
import { api, errorMessage } from "../api/http"
import { createFinancialSandboxController } from "../api/financial-sandbox"
import type { SandboxBody, SandboxRun } from "../api/financial-sandbox"
import { dateTime } from "../api/use-client-workspace"
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Field, FieldLabel } from "@/components/ui/field"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import {
  assessmentPresentation,
  qualityLabel,
} from "../api/assessment-presentation"

const scenarios: Record<string, string> = {
  familiar_transfer: "Обычная сумма новому получателю",
  lawful_credit_purchase: "Обычная покупка по кредитной карте",
  credit_pressure: "Кредит и перевод под давлением",
  lawful_series: "Обычная серия операций",
  ato: "Захват доступа к счёту",
  quiet_app: "Тихий перевод под влиянием обмана",
}
const profiles: Record<string, string> = {
  normal: "Обычный ответ клиента",
  all_confirm: "Клиент подтверждает всё",
  no_response: "Клиент не отвечает",
}
const states: Record<string, string> = {
  settled: "Исполнено",
  expired: "Срок истёк",
  cancelled: "Отменено",
  declined: "Отклонено",
  failed: "Не исполнено",
  awaiting_confirmation: "Нужно подтверждение",
  cooling_off: "Пауза",
  confirmed: "Подтверждено",
  reserved: "В резерве",
}
const kinds: Record<string, string> = {
  purchase: "Покупка",
  transfer: "Перевод",
  cash: "Наличные",
  repay: "Погашение",
  refund: "Возврат",
}
const money = (value: string) =>
  new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" }).format(
    Number(value) / 100
  )
function mergeRuns(previous: SandboxRun[], incoming: SandboxRun[]) {
  return [
    ...new Map([...incoming, ...previous].map((run) => [run.id, run])).values(),
  ].sort((a, b) => b.created_at.localeCompare(a.created_at))
}

export default function FinancialSandbox({ actor }: { actor: string }) {
  const storageKey = `safeflow.financial-sandbox:${actor}`
  const [command] = useState(() =>
    createFinancialSandboxController(
      (body) => api<SandboxRun>("/api/financial-sandboxes/", body),
      {
        get() {
          try {
            const body = JSON.parse(
              sessionStorage.getItem(storageKey) ?? "null"
            ) as SandboxBody | null
            return body &&
              typeof body.idempotency_key === "string" &&
              body.scenario in scenarios &&
              body.response_profile in profiles
              ? body
              : null
          } catch {
            return null
          }
        },
        set(value) {
          if (value) sessionStorage.setItem(storageKey, JSON.stringify(value))
          else sessionStorage.removeItem(storageKey)
        },
      }
    )
  )
  const [scenario, setScenario] = useState(
    command.pending?.scenario ?? "familiar_transfer"
  )
  const [profile, setProfile] = useState(
    command.pending?.response_profile ?? "normal"
  )
  const [runs, setRuns] = useState<SandboxRun[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [reload, setReload] = useState(0)
  useEffect(() => {
    const abort = new AbortController()
    void api<SandboxRun[]>("/api/financial-sandboxes/", undefined, abort.signal)
      .then((incoming) => {
        setRuns((previous) => mergeRuns(previous, incoming))
        setLoading(false)
      })
      .catch((reason) => {
        if (!abort.signal.aborted) {
          setError(errorMessage(reason))
          setLoading(false)
        }
      })
    return () => abort.abort()
  }, [reload])
  async function submit() {
    if (busy) return
    setBusy(true)
    setError("")
    try {
      const run = await command.submit({ scenario, response_profile: profile })
      setRuns((previous) => mergeRuns(previous, [run]))
    } catch (reason) {
      setError(errorMessage(reason))
    } finally {
      setBusy(false)
    }
  }
  const locked = busy || !!command.pending
  return (
    <Card aria-label="Финансовая песочница">
      <CardHeader>
        <CardTitle>Финансовая песочница</CardTitle>
        <CardDescription>
          Отдельный банковский мир для каждого запуска: наблюдение, решение,
          реакция клиента и денежный результат.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <p className="text-sm text-muted-foreground">
          Названия описывают учебные сценарии. Скрытая разметка не передаётся
          онлайн-детектору. Эти прогоны не измеряют качество защиты реального
          банка.
        </p>
        {error && (
          <Alert variant="destructive">
            <AlertTitle>Запрос не завершён</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {command.pending && !busy && (
          <Alert>
            <AlertTitle>Уточните результат предыдущего запуска</AlertTitle>
            <AlertDescription>
              Повтор использует сохранённый сценарий и ключ. Новый мир не
              создаётся повторно.
              <Button variant="outline" onClick={() => void submit()}>
                Уточнить результат
              </Button>
            </AlertDescription>
          </Alert>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field>
            <FieldLabel htmlFor="financial-scenario">
              Учебный сценарий
            </FieldLabel>
            <NativeSelect
              id="financial-scenario"
              value={scenario}
              disabled={locked}
              onChange={(event) => setScenario(event.target.value)}
            >
              {Object.entries(scenarios).map(([value, label]) => (
                <NativeSelectOption key={value} value={value}>
                  {label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field>
            <FieldLabel htmlFor="financial-response">
              Реакция клиента
            </FieldLabel>
            <NativeSelect
              id="financial-response"
              value={profile}
              disabled={locked}
              onChange={(event) => setProfile(event.target.value)}
            >
              {Object.entries(profiles).map(([value, label]) => (
                <NativeSelectOption key={value} value={value}>
                  {label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button disabled={locked} onClick={() => void submit()}>
            {busy ? "Выполняем сценарий…" : "Запустить в новом мире"}
          </Button>
          <Button
            variant="outline"
            disabled={busy || loading}
            onClick={() => {
              setLoading(true)
              setError("")
              setReload((value) => value + 1)
            }}
          >
            Обновить историю
          </Button>
        </div>
        {loading && <p role="status">Загружаем историю…</p>}
        {!loading && !runs.length && (
          <p className="text-sm text-muted-foreground">
            Запусков пока нет. Выберите сценарий и реакцию клиента.
          </p>
        )}
        <div className="space-y-3">
          {runs.map((run) => (
            <details key={run.id} className="rounded-lg border p-3">
              <summary className="cursor-pointer font-medium">
                {scenarios[run.scenario] ?? run.scenario} ·{" "}
                {dateTime(run.created_at)}
              </summary>
              <div className="mt-4 space-y-3">
                <div className="flex flex-wrap gap-2">
                  <Badge variant="secondary">
                    {profiles[run.response_profile] ?? run.response_profile}
                  </Badge>
                  <Badge variant="outline">
                    {qualityLabel(run.quality_status)}
                  </Badge>
                </div>
                <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
                  {[
                    ["Попыток", run.metrics.attempts],
                    ["Вмешательств", run.metrics.interventions],
                    ["Исполнено", run.metrics.settled],
                    ["Срок истёк", run.metrics.expired],
                    ["Задержка, с", run.metrics.delay_seconds],
                    ["Долг по кредиту", money(run.credit_principal_minor)],
                    ["Деньги на счёте", money(run.cash_balance_minor)],
                  ].map(([label, value]) => (
                    <div key={label}>
                      <dt className="text-muted-foreground">{label}</dt>
                      <dd className="font-medium">{value}</dd>
                    </div>
                  ))}
                </dl>
                <p className="text-sm break-all">
                  Связанный счёт: {run.account_name ?? run.account}. Выберите
                  его в клиентском разделе для продолжения.
                </p>
                <div className="space-y-2">
                  {run.steps.map((step) => (
                    <div key={step.id} className="border-t pt-2 text-sm">
                      <p>
                        {kinds[step.kind] ?? step.kind} ·{" "}
                        {money(step.amount_minor)} ·{" "}
                        {states[step.state] ?? step.state}
                      </p>
                      {step.reason_codes.length > 0 && (
                        <p className="break-words text-muted-foreground">
                          Причины проверки: {step.reason_codes.join(", ")}
                        </p>
                      )}
                      {step.assessment && (
                        <p className="break-words text-muted-foreground">
                          {assessmentPresentation(step.assessment).detector} ·
                          оценка {assessmentPresentation(step.assessment).score}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
                <p className="text-xs break-all text-muted-foreground">
                  Политика {run.policy_version} · признаки{" "}
                  {run.projector_version} · мир {run.world} · запуск {run.id}
                </p>
              </div>
            </details>
          ))}
        </div>
      </CardContent>
    </Card>
  )
}
