import { useEffect, useRef, useState, type FormEvent } from "react"
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  CheckCircle2Icon,
  CheckIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  FileJsonIcon,
  HistoryIcon,
  InfoIcon,
  RefreshCwIcon,
  SearchIcon,
  XCircleIcon,
} from "lucide-react"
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
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import {
  useAnalyst,
  type AnalystPayment,
  type Rules,
  type Policy,
} from "../api/use-analyst"
import { parseAmount } from "../api/client-model"
import type { CaseSnapshot } from "../api/case-revision"
import { mayLeaveWorkspace, setDraftGuard } from "./draft-guard"
import "./analyst.css"
import "./analyst-ux.css"
import CreditCases from "./CreditCases"
import { assessmentPresentation, modelComparison } from "../api/assessment-presentation"
import { conclusions, policyLabels, money } from "../api/payment-route"
import AssessmentReasons from "./AssessmentReasons"
import { ASSESSMENT_HELP } from "../api/b179-feature-help"
import {
  AssessmentFieldHelp,
  AssessmentReviewGuide,
  B179AssessmentDetails,
} from "./AssessmentHelp"

const stateLabels: Record<string, string> = {
  screening: "Проверка",
  awaiting_confirmation: "Ожидает подтверждения",
  cooling_off: "Охлаждение",
  ready: "Готов к исполнению",
  processing: "Исполнение",
  settled: "Исполнен",
  declined: "Отказ",
  cancelled: "Отменён",
  expired: "Срок истёк",
  failed: "Техническая ошибка",
}
const date = (value: string) => {
  const d = new Date(value)
  return `${String(d.getDate()).padStart(2, "0")}-${String(d.getMonth() + 1).padStart(2, "0")}-${d.getFullYear()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`
}
const json = (value: unknown) => JSON.stringify(value, null, 2)
const record = (value: unknown): Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
const rulesFor = (item: AnalystPayment) => record(item.assessment?.rules)
const flagged = (item: AnalystPayment) => rulesFor(item).flagged === true

function RuleSettings({
  settings,
  busy,
  save,
}: {
  settings: Rules
  busy: boolean
  save: (config: Rules["config"]) => Promise<boolean>
}) {
  const [config, setConfig] = useState(settings.config)
  const [saved, setSaved] = useState(false)
  return (
    <form
      onSubmit={async (event) => {
        event.preventDefault()
        setSaved(await save(config))
      }}
    >
      <FieldGroup>
        <Field>
          <FieldLabel htmlFor="rule-amount">Порог суммы, ₽</FieldLabel>
          <Input
            id="rule-amount"
            type="number"
            min="0.01"
            step="0.01"
            required
            value={config.amount_threshold_rub}
            onChange={(e) => {
              setSaved(false)
              setConfig({
                ...config,
                amount_threshold_rub: Number(e.target.value),
              })
            }}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor="rule-count">
            Предыдущих попыток за час
          </FieldLabel>
          <Input
            id="rule-count"
            type="number"
            min="1"
            step="1"
            required
            value={config.velocity_count_1h}
            onChange={(e) => {
              setSaved(false)
              setConfig({
                ...config,
                velocity_count_1h: Number(e.target.value),
              })
            }}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor="rule-threshold">Порог суммы весов</FieldLabel>
          <Input
            id="rule-threshold"
            type="number"
            min="0.1"
            step="0.1"
            required
            value={config.flag_threshold}
            onChange={(e) => {
              setSaved(false)
              setConfig({ ...config, flag_threshold: Number(e.target.value) })
            }}
          />
        </Field>
        {settings.rule_ids.map((id) => (
          <Field key={id}>
            <FieldLabel htmlFor={`enabled-${id}`}>{id}</FieldLabel>
            <NativeSelect
              id={`enabled-${id}`}
              value={config.enabled.includes(id) ? "on" : "off"}
              onChange={(e) => {
                setSaved(false)
                setConfig({
                  ...config,
                  enabled:
                    e.target.value === "on"
                      ? [...config.enabled.filter((x) => x !== id), id]
                      : config.enabled.filter((x) => x !== id),
                })
              }}
            >
              <NativeSelectOption value="on">Включено</NativeSelectOption>
              <NativeSelectOption value="off">Выключено</NativeSelectOption>
            </NativeSelect>
            <FieldLabel htmlFor={`weight-${id}`}>Вес правила {id}</FieldLabel>
            <Input
              id={`weight-${id}`}
              type="number"
              min="0"
              step="0.1"
              required
              value={config.weights[id] ?? 1}
              onChange={(e) => {
                setSaved(false)
                setConfig({
                  ...config,
                  weights: { ...config.weights, [id]: Number(e.target.value) },
                })
              }}
            />
          </Field>
        ))}
      </FieldGroup>
      <div className="analyst-form-footer">
        <span>
          {saved
            ? "Сохранено на сервере"
            : "Изменения относятся к следующим оценкам"}
        </span>
        <Button type="submit" disabled={busy}>
          Сохранить правила
        </Button>
      </div>
    </form>
  )
}

function PolicySettings({
  settings,
  busy,
  save,
}: {
  settings: Policy
  busy: boolean
  save: (config: Policy["config"]) => Promise<boolean>
}) {
  const [config, setConfig] = useState(settings.config)
  const [saved, setSaved] = useState(false)
  return (
    <form
      onSubmit={async (event) => {
        event.preventDefault()
        setSaved(await save(config))
      }}
    >
      <FieldGroup>
        <Field>
          <FieldLabel htmlFor="policy-action">
            Действие при сигнале детектора
          </FieldLabel>
          <NativeSelect
            id="policy-action"
            value={config.flagged_action}
            disabled={busy}
            onChange={(event) => {
              setSaved(false)
              setConfig({
                ...config,
                flagged_action: event.target
                  .value as Policy["config"]["flagged_action"],
              })
            }}
          >
            <NativeSelectOption value="confirm">
              Подтверждение клиента
            </NativeSelectOption>
            <NativeSelectOption value="cool_off">
              Охлаждение на 48 часов
            </NativeSelectOption>
            <NativeSelectOption value="decline">
              Отказ в исполнении
            </NativeSelectOption>
          </NativeSelect>
          <FieldDescription>
            Подтверждение не сокращает обязательные 48 часов охлаждения. Срок
            обычного подтверждения - 24 часа.
          </FieldDescription>
        </Field>
        <Field
          orientation="horizontal"
          data-disabled={busy || config.flagged_action !== "cool_off"}
        >
          <input
            id="policy-cooling-confirmation"
            type="checkbox"
            checked={config.cooling_confirmation}
            disabled={busy || config.flagged_action !== "cool_off"}
            onChange={(event) => {
              setSaved(false)
              setConfig({
                ...config,
                cooling_confirmation: event.target.checked,
              })
            }}
          />
          <FieldLabel htmlFor="policy-cooling-confirmation">
            Требовать подтверждение при охлаждении
          </FieldLabel>
        </Field>
      </FieldGroup>
      <div className="analyst-form-footer">
        <span>
          {saved
            ? "Сохранено на сервере"
            : "Применяется к следующим распоряжениям"}
        </span>
        <Button type="submit" disabled={busy}>
          Сохранить политику
        </Button>
      </div>
    </form>
  )
}

function CaseForm({
  item,
  busy,
  save,
}: {
  item: AnalystPayment
  busy: boolean
  save: (
    id: string,
    conclusion: string,
    note: string,
    expectedRevision: number | null,
    changeId: string
  ) => Promise<{
    status: "saved" | "conflict" | "unknown"
    current: CaseSnapshot | null
  }>
}) {
  const [conclusion, setConclusion] = useState(
    item.case?.conclusion ?? "unreviewed"
  )
  const [note, setNote] = useState(item.case?.note ?? "")
  const [saving, setSaving] = useState(false)
  const [saveFailed, setSaveFailed] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [confirmedRevision, setConfirmedRevision] = useState<number | null>(
    null
  )
  const pending = useRef<{
    conclusion: string
    note: string
    revision: number | null
    changeId: string
  } | null>(null)
  const dirty =
    conclusion !== (item.case?.conclusion ?? "unreviewed") ||
    note !== (item.case?.note ?? "")
  useEffect(() => {
    if (!dirty && !saving && !conflict) return
    const leave = () =>
      window.confirm(
        "Есть несохранённое заключение. Покинуть его и потерять черновик?"
      )
    const beforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ""
    }
    setDraftGuard(leave)
    window.addEventListener("beforeunload", beforeUnload)
    return () => {
      setDraftGuard(null)
      window.removeEventListener("beforeunload", beforeUnload)
    }
  }, [dirty, saving, conflict])
  const saveStatus = saving
    ? "Сохранение…"
    : conflict
      ? "Конфликт редакций. Ваш черновик остался в форме."
      : saveFailed
        ? "Не удалось подтвердить сохранение. Изменения остались в форме."
        : dirty
          ? "Изменения не сохранены"
          : item.case
            ? "Сохранено на сервере"
            : "Заключение ещё не сохранено"
  return (
    <Card className="analyst-conclusion" id="analyst-conclusion" tabIndex={-1}>
      <CardHeader>
        <CardTitle>3. Заключение аналитика</CardTitle>
        <CardDescription>
          Отдельная запись дела. Исходные платёж и оценка сохраняются.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          onSubmit={async (event: FormEvent) => {
            event.preventDefault()
            if (conflict || saving || !dirty) return
            setSaving(true)
            setSaveFailed(false)
            setConfirmedRevision(null)
            const submitted = {
              conclusion,
              note,
              revision: item.case?.revision ?? null,
            }
            if (
              !pending.current ||
              pending.current.conclusion !== submitted.conclusion ||
              pending.current.note !== submitted.note ||
              pending.current.revision !== submitted.revision
            )
              pending.current = { ...submitted, changeId: crypto.randomUUID() }
            const result = await save(
              item.id,
              submitted.conclusion,
              submitted.note,
              submitted.revision,
              pending.current.changeId
            )
            setSaving(false)
            setConflict(result.status === "conflict")
            setSaveFailed(result.status === "unknown")
            if (result.status === "saved")
              setConfirmedRevision(result.current?.revision ?? null)
            if (result.status !== "unknown") pending.current = null
          }}
        >
          <FieldGroup>
            <Field>
              <FieldLabel id="analyst-verdict-label">
                Выберите заключение
              </FieldLabel>
              <ToggleGroup
                className="analyst-verdict"
                aria-labelledby="analyst-verdict-label"
                value={[conclusion]}
                onValueChange={(values) => {
                  if (values[0]) {
                    setConclusion(values[0])
                    setSaveFailed(false)
                    setConfirmedRevision(null)
                    pending.current = null
                  }
                }}
                variant="outline"
                spacing={2}
                orientation="vertical"
              >
                {Object.entries(conclusions).map(([value, label]) => (
                  <ToggleGroupItem
                    key={value}
                    value={value}
                    data-conclusion={value}
                  >
                    <span className="analyst-verdict-mark" aria-hidden="true">
                      {conclusion === value && <CheckIcon />}
                    </span>
                    <span>{label}</span>
                  </ToggleGroupItem>
                ))}
              </ToggleGroup>
            </Field>
            <Field>
              <FieldLabel htmlFor="analyst-note">
                Основание заключения
              </FieldLabel>
              <Textarea
                id="analyst-note"
                rows={4}
                maxLength={1500}
                required
                value={note}
                onChange={(e) => {
                  setNote(e.target.value)
                  setSaveFailed(false)
                  setConfirmedRevision(null)
                  pending.current = null
                }}
              />
              <FieldDescription>
                Сохраняется на сервере. Черновик этой формы не изменяет дело.
              </FieldDescription>
            </Field>
          </FieldGroup>
          {conflict && (
            <Alert role="alert">
              <AlertTitle>На сервере другая редакция</AlertTitle>
              <AlertDescription>
                {item.case
                  ? `Редакция ${item.case.revision}: ${conclusions[item.case.conclusion] ?? item.case.conclusion}. Основание: ${item.case.note}`
                  : "На сервере заключения нет."}
                <div className="analyst-form-footer">
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                      setConclusion(item.case?.conclusion ?? "unreviewed")
                      setNote(item.case?.note ?? "")
                      setConflict(false)
                      setSaveFailed(false)
                    }}
                  >
                    Загрузить серверную редакцию
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => setConflict(false)}
                  >
                    Подготовить мой черновик поверх текущей
                  </Button>
                </div>
              </AlertDescription>
            </Alert>
          )}
          <div className="analyst-form-footer">
            <Button
              type="submit"
              disabled={busy || saving || conflict || !dirty || !note.trim()}
            >
              {saving ? (
                "Сохраняем…"
              ) : confirmedRevision !== null && !dirty ? (
                <>
                  <CheckIcon data-icon="inline-start" /> Сохранено
                </>
              ) : (
                "Сохранить заключение"
              )}
            </Button>
          </div>
          {confirmedRevision !== null && !dirty ? (
            <div
              className="analyst-action-feedback analyst-action-feedback--success"
              role="status"
              aria-live="polite"
            >
              <CheckCircle2Icon aria-hidden="true" />
              <div>
                <strong>Заключение сохранено</strong>
                <span>Редакция {confirmedRevision} подтверждена сервером.</span>
              </div>
            </div>
          ) : (
            <p
              className="analyst-save-status"
              role={conflict || saveFailed ? "alert" : "status"}
              aria-live="polite"
            >
              {saveStatus}
            </p>
          )}
        </form>
      </CardContent>
    </Card>
  )
}

function RefundForm({
  item,
  busy,
  refund,
  refresh,
}: {
  item: AnalystPayment
  busy: boolean
  refund: (id: string, amount: string, reason: string) => Promise<boolean>
  refresh: (id: string) => Promise<boolean>
}) {
  const [amount, setAmount] = useState("")
  const [reason, setReason] = useState("")
  const [error, setError] = useState("")
  const [submittedFromCount, setSubmittedFromCount] = useState<number | null>(
    null
  )
  const hasNewRefund =
    submittedFromCount !== null &&
    (item.refunds?.length ?? 0) > submittedFromCount
  return (
    <Card className="analyst-refund-panel">
      <CardHeader>
        <CardTitle>Связанный возврат</CardTitle>
        <CardDescription>
          Отдельное распоряжение из средств получателя. Исходный перевод
          остаётся исполненным.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!!item.refunds?.length && (
          <div
            className="analyst-refund-list"
            aria-label="Оформленные возвраты"
          >
            {item.refunds.map((row) => (
              <div
                className="analyst-refund-result"
                data-state={row.state}
                key={row.id}
              >
                <span className="analyst-refund-icon" aria-hidden="true">
                  {row.state === "settled" ? (
                    <CheckIcon />
                  ) : row.state === "declined" || row.state === "failed" ? (
                    <XCircleIcon />
                  ) : (
                    <HistoryIcon />
                  )}
                </span>
                <div className="analyst-refund-copy">
                  <strong>
                    {row.state === "settled"
                      ? "Возврат исполнен"
                      : row.state === "declined"
                        ? "Возврат отклонён"
                        : row.state === "failed"
                          ? "Возврат не исполнен"
                          : `Возврат: ${stateLabels[row.state] ?? row.state}`}
                  </strong>
                  <span>
                    {money(row.amount_minor)} ·{" "}
                    <span title={row.id}>№ {row.id.slice(0, 8)}</span>
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
        {submittedFromCount !== null && (
          <div
            className={`analyst-action-feedback ${hasNewRefund ? "analyst-action-feedback--neutral" : "analyst-action-feedback--warning"}`}
            role="status"
            aria-live="polite"
          >
            {hasNewRefund ? (
              <CheckCircle2Icon aria-hidden="true" />
            ) : (
              <InfoIcon aria-hidden="true" />
            )}
            <div>
              <strong>
                {hasNewRefund
                  ? "Распоряжение принято"
                  : "Результат требует проверки"}
              </strong>
              <span>
                {hasNewRefund
                  ? "Фактический статус возврата показан выше."
                  : "Новый статус не удалось прочитать. Обновите карточку перед повтором."}
              </span>
              {!hasNewRefund && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => void refresh(item.id)}
                >
                  Проверить статус
                </Button>
              )}
            </div>
          </div>
        )}
        {item.refundable_minor !== undefined && (
          <p>Остаток возвратного лимита: {money(item.refundable_minor)}</p>
        )}
        {item.state === "settled" && !item.refund_of && (
          <form
            onSubmit={async (event) => {
              event.preventDefault()
              setError("")
              setSubmittedFromCount(null)
              try {
                const previousCount = item.refunds?.length ?? 0
                if (await refund(item.id, parseAmount(amount), reason.trim())) {
                  setAmount("")
                  setReason("")
                  setSubmittedFromCount(previousCount)
                }
              } catch (e) {
                setError(e instanceof Error ? e.message : "Проверьте сумму")
              }
            }}
          >
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="refund-amount">
                  Сумма возврата, ₽
                </FieldLabel>
                <Input
                  id="refund-amount"
                  inputMode="decimal"
                  required
                  value={amount}
                  onChange={(e) => {
                    setAmount(e.target.value)
                    if (hasNewRefund) setSubmittedFromCount(null)
                  }}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="refund-reason">
                  Основание возврата
                </FieldLabel>
                <Textarea
                  id="refund-reason"
                  required
                  maxLength={1000}
                  value={reason}
                  onChange={(e) => {
                    setReason(e.target.value)
                    if (hasNewRefund) setSubmittedFromCount(null)
                  }}
                />
              </Field>
            </FieldGroup>
            {error && <p role="alert">{error}</p>}
            <div className="analyst-form-footer">
              <Button
                type="submit"
                disabled={
                  busy ||
                  (submittedFromCount !== null && !hasNewRefund) ||
                  !reason.trim() ||
                  !amount
                }
              >
                Оформить возврат
              </Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  )
}

export default function Analyst() {
  const live = useAnalyst()
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState("all")
  const [risk, setRisk] = useState("all")
  const [view, setView] = useState("queue")
  const titleRef = useRef<HTMLHeadingElement>(null)
  const item = live.detail
  const selectedWorld = live.worlds.find((world) => world.id === live.worldId)
  const queue = live.payments.filter((p) => {
    const reviewed = p.case && p.case.conclusion !== "unreviewed"
    return (
      (filter === "all" || (filter === "reviewed" ? reviewed : !reviewed)) &&
      (risk === "all" || (risk === "flagged" ? flagged(p) : !flagged(p))) &&
      `${p.id} ${p.source_name} ${p.target_name}`
        .toLocaleLowerCase("ru")
        .includes(query.toLocaleLowerCase("ru"))
    )
  })
  async function open(id: string) {
    if (!mayLeaveWorkspace()) return
    setView("detail")
    await live.open(id)
    titleRef.current?.focus()
  }
  const assessment = record(item?.assessment)
  const shownAssessment = assessmentPresentation(assessment)
  const threshold = modelComparison(assessment).threshold
  return (
    <section
      className="analyst-workspace"
      data-view={view}
      aria-label="Рабочее место аналитика"
    >
      <header className="analyst-page-head">
        <h1>Проверка операций</h1>
        <div className="analyst-page-meta">
          <Badge variant="outline">Синтетический банк</Badge>
          <Button
            variant="outline"
            disabled={live.busy || live.loading}
            onClick={() => {
              void live.refresh()
              if (item) void live.open(item.id)
            }}
          >
            <RefreshCwIcon data-icon="inline-start" />
            Обновить
          </Button>
          {live.rules && (
            <Dialog>
              <DialogTrigger render={<Button variant="outline" />}>
                Правила и политика
              </DialogTrigger>
              <DialogContent className="analyst-workspace analyst-policy-dialog">
                <DialogHeader>
                  <DialogTitle>Правила и политика текущего мира</DialogTitle>
                  <DialogDescription>
                    Изменения не переписывают сохранённые оценки.
                  </DialogDescription>
                </DialogHeader>
                {live.policy && (
                  <>
                    <PolicySettings
                      key={json(live.policy.config)}
                      settings={live.policy}
                      busy={live.busy}
                      save={live.savePolicy}
                    />
                    <details>
                      <summary>
                        Журнал изменения политики ({live.policy.audit.length})
                      </summary>
                      <pre
                        style={{
                          whiteSpace: "pre-wrap",
                          overflowWrap: "anywhere",
                        }}
                      >
                        {json(live.policy.audit)}
                      </pre>
                    </details>
                  </>
                )}
                <RuleSettings
                  key={json(live.rules.config)}
                  settings={live.rules}
                  busy={live.busy}
                  save={live.saveRules}
                />
                <details>
                  <summary>
                    Журнал изменения правил ({live.rules.audit?.length ?? 0})
                  </summary>
                  <pre
                    style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
                  >
                    {json(live.rules.audit ?? [])}
                  </pre>
                </details>
              </DialogContent>
            </Dialog>
          )}
        </div>
      </header>
      {live.error && (
        <Alert variant="destructive" role="alert">
          <AlertTitle>Действие не выполнено</AlertTitle>
          <AlertDescription>{live.error}</AlertDescription>
        </Alert>
      )}
      {live.pendingRefund && (
        <Alert role="status">
          <AlertTitle>Возврат ожидает подтверждения результата</AlertTitle>
          <AlertDescription>
            <p>
              Операция {live.pendingRefund.id}:{" "}
              {money(live.pendingRefund.amount)}. Повтор использует прежний
              ключ, в том числе после перезагрузки.
            </p>
            <Button
              disabled={live.busy}
              onClick={() => void live.retryRefund()}
            >
              Уточнить результат возврата
            </Button>
          </AlertDescription>
        </Alert>
      )}
      {live.message && (
        <Alert role="status">
          <AlertDescription>{live.message}</AlertDescription>
        </Alert>
      )}
      <details className="analyst-quick-guide">
        <summary>Как работать с мирами и проверкой</summary>
        <p>
          Демонстрационный банк - ручные переводы учебных пользователей.
          Банковский запуск лаборатории создаёт отдельный мир со своими счетами
          и историей. Аналитический запуск не создаёт платежей и не появляется в
          этой очереди.
        </p>
        <p>
          Состояние платежа показывает движение денег. Сигнал правил -
          автоматическую проверку. Заключение аналитика сохраняется отдельно и
          не изменяет платёж или оценку детектора.
        </p>
      </details>
      <div className="analyst-layout">
        <Card
          className="analyst-queue"
          role="complementary"
          aria-label="Очередь операций"
        >
          <CardHeader className="analyst-queue-head">
            <CardTitle>Очередь операций</CardTitle>
            <FieldGroup className="analyst-queue-controls">
              <Field>
                <FieldLabel htmlFor="analyst-world">
                  Синтетический мир
                </FieldLabel>
                <NativeSelect
                  id="analyst-world"
                  value={live.worldId}
                  disabled={live.busy}
                  onChange={(e) => {
                    if (!mayLeaveWorkspace()) {
                      e.target.value = live.worldId
                      return
                    }
                    live.chooseWorld(e.target.value)
                    setView("queue")
                  }}
                >
                  {live.worlds.map((world) => (
                    <NativeSelectOption key={world.id} value={world.id}>
                      {world.name}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
                {live.worldNotice && <p role="status">{live.worldNotice}</p>}
                <FieldDescription className="analyst-world-description">
                  {selectedWorld?.name === "Демонстрационный банк"
                    ? "Учебные пользователи и ручные переводы. Потоки лаборатории находятся в отдельных мирах."
                    : "Отдельные счета и история выбранного мира. Для переводов учебных пользователей выберите демонстрационный банк."}
                </FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor="analyst-state">
                  Состояние платежа
                </FieldLabel>
                <NativeSelect
                  id="analyst-state"
                  value={live.stateFilter}
                  disabled={live.busy}
                  onChange={(e) => live.setStateFilter(e.target.value)}
                >
                  <NativeSelectOption value="">
                    Все состояния
                  </NativeSelectOption>
                  {Object.entries(stateLabels).map(([value, label]) => (
                    <NativeSelectOption key={value} value={value}>
                      {label}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="analyst-risk">
                  Срабатывание правил
                </FieldLabel>
                <NativeSelect
                  id="analyst-risk"
                  value={risk}
                  onChange={(e) => setRisk(e.target.value)}
                >
                  <NativeSelectOption value="all">
                    Все операции
                  </NativeSelectOption>
                  <NativeSelectOption value="flagged">
                    Есть срабатывание
                  </NativeSelectOption>
                  <NativeSelectOption value="none">
                    Без срабатывания
                  </NativeSelectOption>
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="analyst-search">
                  Найти имя или ID
                </FieldLabel>
                <Input
                  id="analyst-search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel id="analyst-filter-label">
                  Заключение аналитика
                </FieldLabel>
                <ToggleGroup
                  aria-labelledby="analyst-filter-label"
                  value={[filter]}
                  onValueChange={(values) => {
                    if (values[0]) setFilter(values[0])
                  }}
                  variant="outline"
                >
                  {[
                    ["all", "Все"],
                    ["new", "Без заключения"],
                    ["reviewed", "Есть заключение"],
                  ].map(([value, label]) => (
                    <ToggleGroupItem value={value} key={value}>
                      {label}
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>
              </Field>
            </FieldGroup>
          </CardHeader>
          <CardContent className="analyst-queue-results">
            {live.loading ? (
              <p role="status">Загрузка операций…</p>
            ) : queue.length ? (
              queue.map((p) => (
                <Button
                  key={p.id}
                  variant={item?.id === p.id ? "secondary" : "ghost"}
                  className="analyst-case"
                  data-case={p.id}
                  disabled={live.busy}
                  aria-pressed={item?.id === p.id}
                  onClick={() => void open(p.id)}
                >
                  <span className="analyst-avatar" aria-hidden="true">
                    {p.target_name.slice(0, 1)}
                  </span>
                  <span className="analyst-case-line">
                    <span className="analyst-case-person">
                      <strong>{p.target_name}</strong>
                      <small>{date(p.created_at)}</small>
                    </span>
                    <span className="analyst-case-money">
                      <strong>{money(p.amount_minor)}</strong>
                      <Badge variant={flagged(p) ? "destructive" : "outline"}>
                        {flagged(p)
                          ? "Есть сигнал правил"
                          : "Нет сигнала правил"}
                      </Badge>
                    </span>
                  </span>
                  <Badge
                    className="analyst-case-conclusion"
                    variant="outline"
                    data-conclusion={p.case?.conclusion ?? "unreviewed"}
                  >
                    Заключение:{" "}
                    {conclusions[p.case?.conclusion ?? "unreviewed"]}
                  </Badge>
                  <span className="analyst-case-status">
                    <span>Платёж: {stateLabels[p.state]}</span>
                    <ChevronRightIcon aria-hidden="true" />
                  </span>
                </Button>
              ))
            ) : (
              <Alert role="status">
                <SearchIcon />
                <AlertTitle>Операций нет</AlertTitle>
                <AlertDescription>
                  В выбранном мире и фильтре нет доступных операций.
                </AlertDescription>
              </Alert>
            )}
          </CardContent>
          <CardFooter className="analyst-queue-footer">
            Показано: {queue.length}. Очередь ограничена сервером.
          </CardFooter>
        </Card>
        <div className="analyst-detail">
          <div className="analyst-back">
            <Button
              variant="ghost"
              onClick={() => {
                if (mayLeaveWorkspace()) setView("queue")
              }}
            >
              <ArrowLeftIcon data-icon="inline-start" />К очереди
            </Button>
          </div>
          {live.detailLoading && !item ? (
            <p role="status">Загрузка операции…</p>
          ) : !item ? (
            <Alert>
              <InfoIcon />
              <AlertTitle>Выберите операцию</AlertTitle>
              <AlertDescription>
                Сохранённые причины и журнал появятся здесь.
              </AlertDescription>
            </Alert>
          ) : (
            <article
              className="analyst-detail-card"
              aria-labelledby="analyst-detail-title"
            >
              <header className="analyst-detail-head">
                <div>
                  <p className="analyst-eyebrow">{item.id}</p>
                  <h2 id="analyst-detail-title" tabIndex={-1} ref={titleRef}>
                    Внутренний перевод
                  </h2>
                </div>
                <div className="analyst-operation-meta">
                  <Badge variant="outline">
                    {conclusions[item.case?.conclusion ?? "unreviewed"]}
                  </Badge>
                  <time dateTime={item.created_at}>
                    {date(item.created_at)}
                  </time>
                </div>
              </header>
              <AssessmentReviewGuide />
              <div className="analyst-content-grid">
                <Card className="analyst-overview">
                  <div className="analyst-transfer-detail">
                    <CardHeader>
                      <CardDescription>Сумма перевода</CardDescription>
                      <CardTitle className="analyst-amount">
                        {money(item.amount_minor)}
                      </CardTitle>
                    </CardHeader>
                    <CardContent>
                      <div className="analyst-parties">
                        <div className="analyst-party">
                          <span className="analyst-mini-label">
                            Отправитель
                          </span>
                          <strong>{item.source_name}</strong>
                          <span>Счёт …{item.source.slice(-4)}</span>
                        </div>
                        <ArrowRightIcon className="analyst-party-arrow" />
                        <div className="analyst-party">
                          <span className="analyst-mini-label">Получатель</span>
                          <strong>{item.target_name}</strong>
                          <span>Счёт …{item.target.slice(-4)}</span>
                        </div>
                      </div>
                      <Alert
                        className="analyst-payment"
                        data-tone={
                          item.state === "settled"
                            ? "success"
                            : [
                                  "declined",
                                  "failed",
                                  "cancelled",
                                  "expired",
                                ].includes(item.state)
                              ? "danger"
                              : "warning"
                        }
                      >
                        <AlertTitle>{stateLabels[item.state]}</AlertTitle>
                        <AlertDescription>
                          {item.not_before && (
                            <p>Не ранее {date(item.not_before)}</p>
                          )}
                          {item.deadline && (
                            <p>
                              {[
                                "settled",
                                "declined",
                                "cancelled",
                                "expired",
                                "failed",
                              ].includes(item.state)
                                ? "Срок подтверждения был до"
                                : "Подтвердить до"}{" "}
                              {date(item.deadline)}
                            </p>
                          )}
                        </AlertDescription>
                      </Alert>
                    </CardContent>
                  </div>
                  <div className="analyst-assessment">
                    <section className="analyst-score">
                      <span className="analyst-mini-label">
                        <AssessmentFieldHelp
                          help={ASSESSMENT_HELP.score}
                          label={shownAssessment.evaluation}
                        />
                      </span>
                      <div className="analyst-score-value">
                        {shownAssessment.score}
                      </div>
                      {threshold !== null && (
                        <p>Порог (0–1): {threshold.toLocaleString("ru-RU", {maximumFractionDigits: 6})}</p>
                      )}
                      <p className="analyst-score-quality">
                        <AssessmentFieldHelp
                          help={ASSESSMENT_HELP.quality}
                          label={shownAssessment.quality}
                        />
                      </p>
                      <details className="analyst-score-details">
                        <summary>Версия и ограничения оценки</summary>
                        <p className="assessment-field-code">
                          {shownAssessment.detector}
                        </p>
                        <p>
                          <AssessmentFieldHelp
                            help={ASSESSMENT_HELP.version}
                            label={shownAssessment.version}
                          />
                        </p>
                        <span className="analyst-score-caption">
                          {shownAssessment.scoreCaption}.
                        </span>
                        {shownAssessment.nativeSupport && (
                          <p>
                            <AssessmentFieldHelp
                              help={ASSESSMENT_HELP.native}
                              label={shownAssessment.nativeSupport}
                            />
                          </p>
                        )}
                      </details>
                    </section>
                    <section className="analyst-policy">
                      <span className="analyst-mini-label">
                        <AssessmentFieldHelp help={ASSESSMENT_HELP.policy} />
                      </span>
                      <h3>
                        {policyLabels[String(item.policy?.action)] ??
                          "Нет данных"}
                      </h3>
                      <p>
                        Действие обработки не является заключением о
                        мошенничестве.
                      </p>
                    </section>
                  </div>
                </Card>
                <div className="analyst-evidence-column">
                  {assessment.projector_version === "financial-prefix179.v1" ? (
                    <B179AssessmentDetails paymentId={item.id} key={item.id} assessment={assessment}
                      action={policyLabels[String(item.policy?.action)] ?? "Нет данных"}
                      raw={{ event: item.event, assessment: item.assessment, policy: item.policy }} />
                  ) : (
                    <AssessmentReasons assessment={assessment}
                      action={policyLabels[String(item.policy?.action)] ?? "Нет данных"} />
                  )}
                  {assessment.projector_version !==
                    "financial-prefix179.v1" && (
                    <Card className="analyst-raw-panel">
                      <details className="analyst-disclosure analyst-disclosure--raw">
                        <summary>
                          <span>
                            <FileJsonIcon />
                            Исходные данные
                          </span>
                          <ChevronDownIcon />
                        </summary>
                        <CardContent className="analyst-raw">
                          <pre
                            tabIndex={0}
                            aria-label="Исходные данные операции"
                          >
                            {json({
                              event: item.event,
                              assessment: item.assessment,
                              policy: item.policy,
                            })}
                          </pre>
                        </CardContent>
                      </details>
                    </Card>
                  )}
                  <Card className="analyst-journal-panel">
                    <details className="analyst-disclosure" open>
                      <summary>
                        <span>
                          <HistoryIcon />
                          Журнал операции
                        </span>
                        <small>{item.journal.length} событий</small>
                        <ChevronDownIcon />
                      </summary>
                      <CardContent
                        className="analyst-journal-content"
                        tabIndex={0}
                        role="region"
                        aria-label="События и действия по операции"
                      >
                        <ol className="analyst-journal">
                          {item.journal.map((entry, index) => (
                            <li key={index}>
                              <span className="analyst-journal-dot" />
                              <div>
                                <strong>{entry.kind}</strong>
                                <pre
                                  style={{
                                    whiteSpace: "pre-wrap",
                                    overflowWrap: "anywhere",
                                  }}
                                >
                                  {json(entry.payload)}
                                </pre>
                              </div>
                              <time>{date(entry.at)}</time>
                            </li>
                          ))}
                        </ol>
                        <h3>Журнал действий аналитика</h3>
                        <ol className="analyst-journal">
                          {(item.audit ?? []).map((entry) => (
                            <li key={entry.id}>
                              <span className="analyst-journal-dot" />
                              <div>
                                <strong>{entry.kind}</strong>
                                <small>Пользователь {entry.actor_id}</small>
                                <pre
                                  style={{
                                    whiteSpace: "pre-wrap",
                                    overflowWrap: "anywhere",
                                  }}
                                >
                                  {json(entry.payload)}
                                </pre>
                              </div>
                              <time>{date(entry.at)}</time>
                            </li>
                          ))}
                        </ol>
                      </CardContent>
                    </details>
                  </Card>
                </div>
                <div className="analyst-review-column">
                  <CaseForm
                    key={`case-${item.id}`}
                    item={item}
                    busy={live.busy}
                    save={live.saveCase}
                  />
                  <RefundForm
                    key={`refund-${item.id}`}
                    item={item}
                    busy={live.busy}
                    refund={live.refund}
                    refresh={live.open}
                  />
                </div>
              </div>
            </article>
          )}
        </div>
      </div>
      <CreditCases />
    </section>
  )
}
