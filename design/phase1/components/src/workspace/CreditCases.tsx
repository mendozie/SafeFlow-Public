import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import { api, apiResponse, errorMessage } from "../api/http"
import type { Session } from "../api/contracts"
import { createCreditCaseCommand } from "../api/credit-cases"
import type {
  CreditCase,
  CreditCasePending,
  CreditConclusion,
} from "../api/credit-cases"
import type { CreditPending } from "../api/credit-contracts"
import { createCreditController } from "../api/credit-controller"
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
import { Textarea } from "@/components/ui/textarea"
import { Input } from "@/components/ui/input"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import { assessmentPresentation } from "../api/assessment-presentation"

const conclusions: Record<CreditConclusion, string> = {
  unreviewed: "Без заключения",
  legitimate: "Обычная операция",
  fraud: "Признаки мошенничества",
  inconclusive: "Недостаточно данных",
}
function read<T>(key: string): T | null {
  try {
    return JSON.parse(sessionStorage.getItem(key) ?? "null") as T | null
  } catch {
    return null
  }
}
function write(key: string, value: unknown) {
  if (value) sessionStorage.setItem(key, JSON.stringify(value))
  else sessionStorage.removeItem(key)
}
const money = (value: string) =>
  new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" }).format(
    Number(value) / 100
  )
function minor(value: string) {
  const normalized = value.trim().replace(",", ".")
  if (!/^\d{1,9}(\.\d{1,2})?$/.test(normalized)) return null
  const [rub, kop = ""] = normalized.split(".")
  const result = BigInt(rub) * 100n + BigInt(kop.padEnd(2, "0"))
  return result > 0n ? result.toString() : null
}

export default function CreditCases() {
  const [actor, setActor] = useState<string | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    const abort = new AbortController()
    void api<Session>("/api/session/", undefined, abort.signal)
      .then((session) => {
        if (session.user?.roles.includes("analyst"))
          setActor(String(session.user.id))
        else setError("Работа с заключениями доступна аналитику.")
      })
      .catch((reason) => {
        if (!abort.signal.aborted) setError(errorMessage(reason))
      })
    return () => abort.abort()
  }, [])
  if (error)
    return (
      <Alert variant="destructive">
        <AlertTitle>Кредитные операции недоступны</AlertTitle>
        <AlertDescription>{error}</AlertDescription>
      </Alert>
    )
  return actor ? (
    <CasePanel key={actor} actor={actor} />
  ) : (
    <p role="status">Загружаем кредитные операции…</p>
  )
}

function CasePanel({ actor }: { actor: string }) {
  const caseKey = `safeflow.credit-case:${actor}`
  const refundKey = `safeflow.credit-case-refund:${actor}`
  const [command] = useState(() =>
    createCreditCaseCommand(
      async (input) => {
        const { operation_id, ...body } = input
        return (
          await apiResponse<CreditCase>(
            `/api/credit/cases/${operation_id}/`,
            body,
            undefined,
            "PUT"
          )
        ).data
      },
      {
        get: () => read<CreditCasePending>(caseKey),
        set: (value) => write(caseKey, value),
      }
    )
  )
  const [refund] = useState(() =>
    createCreditController(
      api,
      "",
      () => crypto.randomUUID(),
      read<CreditPending>(refundKey),
      (value) => write(refundKey, value)
    )
  )
  const refundState = useSyncExternalStore(refund.subscribe, refund.getSnapshot)
  const [rows, setRows] = useState<CreditCase[]>([])
  const [selected, setSelected] = useState(
    command.pending?.operation_id ??
      refundState.pending?.body.operation_id ??
      ""
  )
  const [conclusion, setConclusion] = useState<CreditConclusion>(
    command.pending?.conclusion ?? "unreviewed"
  )
  const [note, setNote] = useState(command.pending?.note ?? "")
  const [revision, setRevision] = useState(
    command.pending?.expected_revision ?? 0
  )
  const [amount, setAmount] = useState("")
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const sequence = useRef(0)
  const row = rows.find((item) => item.operation_id === selected)
  const locked =
    busy || refundState.busy || !!refundState.pending || !!command.pending
  function select(item: CreditCase) {
    setSelected(item.operation_id)
    setConclusion(item.case.conclusion)
    setNote(item.case.note)
    setRevision(item.case.revision)
    setConflict(false)
    setNotice("")
    setAmount("")
  }
  useEffect(() => {
    const abort = new AbortController()
    const request = ++sequence.current
    void api<CreditCase[]>("/api/credit/cases/", undefined, abort.signal)
      .then((incoming) => {
        if (abort.signal.aborted || request !== sequence.current) return
        setRows(incoming)
        setLoading(false)
        const first =
          incoming.find((item) => item.operation_id === selected) ?? incoming[0]
        if (first && !command.pending) select(first)
      })
      .catch((reason) => {
        if (!abort.signal.aborted) {
          setLoading(false)
          setError(errorMessage(reason))
        }
      })
    return () => {
      abort.abort()
    }
    // The panel is keyed by actor; selection is initialized only after its first read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [command])
  async function reload(preserve: boolean) {
    setLoading(true)
    setError("")
    const request = ++sequence.current
    try {
      const incoming = await api<CreditCase[]>("/api/credit/cases/")
      if (request !== sequence.current) return
      setRows(incoming)
      const current = incoming.find((item) => item.operation_id === selected)
      if (current) {
        if (preserve) {
          setRevision(current.case.revision)
          setConflict(false)
          setNotice(
            "Актуальная версия загружена. Ваш текст сохранён в форме; сравните его с заключением на сервере перед повторным сохранением."
          )
        } else select(current)
      }
    } catch (reason) {
      setError(errorMessage(reason))
    } finally {
      if (request === sequence.current) setLoading(false)
    }
  }
  async function save() {
    if (!row || busy) return
    setBusy(true)
    setError("")
    setNotice("")
    try {
      const updated = await command.submit({
        operation_id: selected,
        conclusion,
        note,
        expected_revision: revision,
      })
      setRows((previous) =>
        previous.map((item) =>
          item.operation_id === updated.operation_id ? updated : item
        )
      )
      setRevision(updated.case.revision)
      setConclusion(updated.case.conclusion)
      setNote(updated.case.note)
      setNotice("Заключение сохранено. Исполнение операции и долг не изменены.")
    } catch (reason) {
      if ((reason as { status?: number })?.status === 409) setConflict(true)
      setError(errorMessage(reason))
    } finally {
      setBusy(false)
    }
  }
  async function returnMoney() {
    if (!row || !minor(amount) || locked) return
    await refund.command(row.facility_id, {
      command: "refund",
      operation_id: row.operation_id,
      amount_minor: minor(amount)!,
    })
    if (!refund.getSnapshot().pending && !refund.getSnapshot().error)
      await reload(false)
  }
  return (
    <Card aria-label="Разбор кредитных операций">
      <CardHeader>
        <CardTitle>Кредитные операции</CardTitle>
        <CardDescription>
          Заключение аналитика хранится отдельно от оценки риска, состояния
          операции и скрытой разметки сценария.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {(error || refundState.error) && (
          <Alert variant="destructive">
            <AlertTitle>Действие не завершено</AlertTitle>
            <AlertDescription>{error || refundState.error}</AlertDescription>
          </Alert>
        )}
        {notice && (
          <p role="status" className="text-sm">
            {notice}
          </p>
        )}
        {command.pending && !busy && (
          <Alert>
            <AlertTitle>Результат сохранения неизвестен</AlertTitle>
            <AlertDescription>
              Повтор отправит исходное заключение с тем же ключом.
              <Button variant="outline" onClick={() => void save()}>
                Уточнить сохранение
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {refundState.pending && (
          <Alert>
            <AlertTitle>Результат возврата неизвестен</AlertTitle>
            <AlertDescription>
              Не создавайте новый возврат, пока результат не уточнён.
              <Button
                variant="outline"
                disabled={refundState.busy}
                onClick={() => void refund.retry().then(() => reload(false))}
              >
                Уточнить возврат
              </Button>
            </AlertDescription>
          </Alert>
        )}
        <Button
          variant="outline"
          disabled={locked || loading}
          onClick={() => void reload(true)}
        >
          Обновить заключения
        </Button>
        {loading && <p role="status">Загружаем операции…</p>}
        {!loading && !rows.length && (
          <p className="text-sm text-muted-foreground">
            Кредитных операций пока нет.
          </p>
        )}
        {!!rows.length && (
          <Field>
            <FieldLabel htmlFor="credit-case-operation">Операция</FieldLabel>
            <NativeSelect
              id="credit-case-operation"
              disabled={locked || loading}
              value={selected}
              onChange={(event) => {
                const item = rows.find(
                  (candidate) => candidate.operation_id === event.target.value
                )
                if (item) select(item)
              }}
            >
              {rows.map((item) => (
                <NativeSelectOption
                  key={item.operation_id}
                  value={item.operation_id}
                >
                  {item.owner_name} · {money(item.amount_minor)} · {item.state}{" "}
                  · {item.operation_id.slice(0, 8)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        )}
        {row && (
          <>
            <p className="text-sm">
              Состояние: {row.state}. Заключение на сервере:{" "}
              {conclusions[row.case.conclusion]} (версия {row.case.revision}).
            </p>
            {row.case.note && (
              <p className="text-sm whitespace-pre-wrap text-muted-foreground">
                {row.case.note}
              </p>
            )}
            <p className="text-sm break-words text-muted-foreground">
              {assessmentPresentation(row.assessment).detector} · оценка{" "}
              {assessmentPresentation(row.assessment).score}.{" "}
              {assessmentPresentation(row.assessment).quality}. Оценка не
              означает вероятность.
            </p>
            <details>
              <summary className="cursor-pointer text-sm font-medium">
                Наблюдение, оценка и история
              </summary>
              <pre className="mt-2 max-h-80 overflow-auto text-xs break-all whitespace-pre-wrap">
                {JSON.stringify(
                  {
                    event: row.event,
                    assessment: row.assessment,
                    history: row.history,
                    case_history: row.case_history,
                  },
                  null,
                  2
                )}
              </pre>
            </details>
            <Field>
              <FieldLabel htmlFor="credit-case-conclusion">
                Ваше заключение
              </FieldLabel>
              <NativeSelect
                id="credit-case-conclusion"
                value={conclusion}
                disabled={locked}
                onChange={(event) =>
                  setConclusion(event.target.value as CreditConclusion)
                }
              >
                {Object.entries(conclusions).map(([value, label]) => (
                  <NativeSelectOption key={value} value={value}>
                    {label}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <Field>
              <FieldLabel htmlFor="credit-case-note">Обоснование</FieldLabel>
              <Textarea
                id="credit-case-note"
                value={note}
                disabled={locked}
                maxLength={2000}
                onChange={(event) => setNote(event.target.value)}
              />
            </Field>
            {conflict && (
              <Alert>
                <AlertTitle>Заключение изменил другой аналитик</AlertTitle>
                <AlertDescription>
                  Ваш текст остаётся в форме. Загрузите актуальную версию,
                  сравните заключения и сохраните своё решение явно.
                  <Button
                    variant="outline"
                    disabled={loading}
                    onClick={() => void reload(true)}
                  >
                    Загрузить актуальную версию
                  </Button>
                </AlertDescription>
              </Alert>
            )}
            <Button
              disabled={locked || loading || conflict}
              onClick={() => void save()}
            >
              Сохранить заключение
            </Button>
            {row.state === "settled" && BigInt(row.refundable_minor) > 0n && (
              <details>
                <summary className="cursor-pointer text-sm font-medium">
                  Учебный возврат
                </summary>
                <div className="mt-3 space-y-3">
                  <p className="text-sm text-muted-foreground">
                    Доступно к возврату {money(row.refundable_minor)}. Возврат
                    изменяет долг и деньги; заключение само по себе этого не
                    делает.
                  </p>
                  <Field>
                    <FieldLabel htmlFor="credit-case-refund">
                      Сумма возврата, ₽
                    </FieldLabel>
                    <Input
                      id="credit-case-refund"
                      inputMode="decimal"
                      value={amount}
                      disabled={locked}
                      onChange={(event) => setAmount(event.target.value)}
                    />
                  </Field>
                  <Button
                    variant="outline"
                    disabled={
                      locked ||
                      !minor(amount) ||
                      BigInt(minor(amount) ?? "0") >
                        BigInt(row.refundable_minor)
                    }
                    onClick={() => void returnMoney()}
                  >
                    Выполнить возврат
                  </Button>
                </div>
              </details>
            )}
          </>
        )}
      </CardContent>
    </Card>
  )
}
