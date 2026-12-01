import { useCallback, useEffect, useRef, useState } from "react"
import { api, ApiError, errorMessage } from "./http"
import type { Account, Payment, Recipient, User } from "./contracts"
import {
  createTransferCommand,
  parseAmount,
  amountError,
  operationTime,
} from "./client-model"
import type { TransferBody } from "./client-model"
import type { Operation } from "../workspace/client-session.mjs"
import { loadPaymentHistory } from "./payment-history"
import { applyWarningAction } from "./transfer-warning"

export function dateTime(value: string) {
  const pieces = new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(value))
  const part = (type: string) =>
    pieces.find((item) => item.type === type)?.value
  return `${part("day")}-${part("month")}-${part("year")} · ${part("hour")}:${part("minute")}`
}
export function safeMinor(value: string) {
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)))
    throw new Error("Сумма вне поддерживаемого диапазона отображения.")
  return Number(value)
}
const stageFor = (payment: Payment): Operation["stage"] =>
  ({
    awaiting_confirmation: "confirmation",
    cooling_off: "cooling",
    settled: "settled",
    declined: "declined",
    cancelled: "cancelled",
    expired: "cancelled",
    failed: "error",
    screening: "processing",
    processing: "processing",
    ready: "processing",
  })[payment.state] as Operation["stage"]
export type LiveOperation = Operation & {
  statusLabel?: string
  requestDate?: string
}
function operation(payment: Payment, source: string): LiveOperation {
  const incoming = payment.target === source
  return {
    id: payment.id,
    receiptId: payment.id,
    recipient: incoming ? payment.source_name : payment.target_name,
    recipientAccount: incoming ? payment.source : payment.target,
    direction: incoming ? "incoming" : "outgoing",
    amountMinor: safeMinor(payment.amount_minor),
    stage: stageFor(payment),
    statusLabel:
      payment.state === "expired"
        ? "Истёк срок подтверждения"
        : payment.state === "failed"
          ? "Обработка завершилась ошибкой"
          : undefined,
    date: dateTime(operationTime(payment)),
    requestDate: payment.login_context?.decision_at
      ? dateTime(payment.login_context.decision_at)
      : undefined,
    note: payment.note ?? "",
  }
}
export function useClientWorkspace(user: User, paymentId?: string) {
  const storageKey = `safeflow.pending-transfer.${user.id}`
  const accountPreferenceKey = `safeflow.client.account:${user.id}`
  const [command] = useState(() => {
    let restored: TransferBody | null = null
    try {
      restored = JSON.parse(sessionStorage.getItem(storageKey) ?? "null")
    } catch {
      /* unavailable storage leaves this tab's in-memory key intact */
    }
    return createTransferCommand<Payment>(
      (body) => api("/api/transfers/", body),
      undefined,
      restored,
      (body) => {
        try {
          if (body) sessionStorage.setItem(storageKey, JSON.stringify(body))
          else sessionStorage.removeItem(storageKey)
        } catch {
          /* browser storage may be disabled */
        }
      }
    )
  })
  const [accounts, setAccounts] = useState<Account[]>([])
  const [source, setSource] = useState(() => {
    if (command.pending?.source) return command.pending.source
    try {
      return localStorage.getItem(accountPreferenceKey) ?? ""
    } catch {
      return ""
    }
  })
  const [targets, setTargets] = useState<Recipient[]>([])
  const [payments, setPayments] = useState<Payment[]>([])
  const [current, setCurrent] = useState<Payment | null>(null)
  const [draft, setDraft] = useState(() => ({
    recipientId: command.pending?.target ?? "",
    amount: command.pending
      ? `${BigInt(command.pending.amount_minor) / 100n}.${String(BigInt(command.pending.amount_minor) % 100n).padStart(2, "0")}`
      : "",
    note: command.pending?.note ?? "",
  }))
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [uncertain, setUncertain] = useState(!!command.pending)
  const [formError, setFormError] = useState("")
  const [accountNotice, setAccountNotice] = useState("")
  const inCommand = useRef(false)
  const generation = useRef(0)
  const pendingReads = useRef(0)
  const refresh = useCallback(
    async (selected: string, signal?: AbortSignal, observed?: Payment) => {
      const request = ++generation.current
      pendingReads.current++
      try {
        const owned = await api<Account[]>("/api/accounts/", undefined, signal)
        let preferred = ""
        if (!selected) {
          try {
            preferred = localStorage.getItem(accountPreferenceKey) ?? ""
          } catch {
            /* Selection still works when browser storage is unavailable. */
          }
        }
        const requested = selected || preferred
        const ownedSelection = owned.find((item) => item.id === requested)
        const id =
          ownedSelection?.id ??
          (requested === command.pending?.source
            ? requested
            : (owned[0]?.id ?? ""))
        const [recipients, history] = id
          ? await Promise.all([
              api<Recipient[]>(
                `/api/recipients/?source=${encodeURIComponent(id)}`,
                undefined,
                signal
              ),
              loadPaymentHistory(id, signal),
            ])
          : [[], []]
        if (request !== generation.current) return
        if (
          requested &&
          !ownedSelection &&
          requested !== command.pending?.source
        )
          setAccountNotice(
            "Ранее выбранный счёт больше недоступен. Показан первый доступный счёт."
          )
        setAccounts(owned)
        setSource(id)
        setTargets(recipients)
        setPayments(history)
        setDraft((previous) => ({
          ...previous,
          recipientId: recipients.some(
            (item) => item.id === previous.recipientId
          )
            ? previous.recipientId
            : (recipients[0]?.id ?? ""),
        }))
        setCurrent((previous) => {
          const payment = observed ?? previous
          return payment ? (history.find((item) => item.id === payment.id) ?? payment) : null
        })
        return id
      } finally {
        pendingReads.current--
      }
    },
    [accountPreferenceKey, command]
  )
  useEffect(() => {
    const abort = new AbortController()
    const pending = command.pending
    async function initialize() {
      if (!paymentId) {
        await refresh(pending?.source ?? "", abort.signal)
        return
      }
      if (pending) throw new Error("Сначала уточните статус предыдущего запроса перевода.")
      const payment = await api<Payment>(`/api/transfers/${paymentId}/`, undefined, abort.signal)
      const selected = await refresh(payment.source, abort.signal)
      if (abort.signal.aborted) return
      if (selected !== payment.source) throw new Error("Счёт отправителя недоступен.")
      setCurrent(payment)
      setDraft({
        recipientId: payment.target,
        amount: String(safeMinor(payment.amount_minor) / 100),
        note: payment.note ?? "",
      })
    }
    initialize()
      .catch((cause) => {
        if (!abort.signal.aborted) setError(errorMessage(cause))
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false)
      })
    return () => abort.abort()
  }, [refresh, command, paymentId])
  useEffect(() => {
    if (!source) return
    const interval = window.setInterval(() => {
      if (
        !inCommand.current &&
        pendingReads.current === 0 &&
        document.visibilityState === "visible"
      )
        void refresh(source).catch((cause) => setError(errorMessage(cause)))
    }, 5000)
    return () => window.clearInterval(interval)
  }, [source, refresh])
  const availableForValidation =
    accounts.find((item) => item.id === source)?.available_minor ?? "0"
  useEffect(() => {
    if (current || uncertain) return
    const timer = window.setTimeout(() => {
      setFormError(amountError(draft.amount, availableForValidation))
    }, 350)
    return () => window.clearTimeout(timer)
  }, [draft.amount, availableForValidation, current, uncertain])
  async function run(action: () => Promise<void>) {
    if (inCommand.current) return
    inCommand.current = true
    setBusy(true)
    setError("")
    try {
      await action()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      inCommand.current = false
      setBusy(false)
    }
  }
  async function submit() {
    if (inCommand.current) return
    let body: Omit<TransferBody, "idempotency_key">
    try {
      if (!source || !draft.recipientId)
        throw new Error("Выберите счёт и получателя.")
      if (!command.pending) {
        const problem = amountError(draft.amount, availableForValidation)
        if (problem) throw new Error(problem)
      }
      body = command.pending ?? {
        source,
        target: draft.recipientId,
        amount_minor: parseAmount(draft.amount),
        note: draft.note,
      }
      setFormError("")
    } catch (cause) {
      setFormError(errorMessage(cause))
      return
    }
    await run(async () => {
      let payment: Payment
      try {
        payment = await command.submit(body)
      } catch (cause) {
        const rejected =
          cause instanceof ApiError && cause.status >= 400 && cause.status < 500
        if (rejected) {
          command.clear()
          setUncertain(false)
          setFormError(errorMessage(cause))
        } else setUncertain(true)
        throw cause
      }
      setCurrent(payment)
      setUncertain(false)
      command.clear()
      await refresh(source)
    })
  }
  async function transition(action: "confirm" | "cancel") {
    if (!current || !current.allowed_actions.includes(action)) return
    await run(async () => {
      try {
        generation.current++
        const payment = await applyWarningAction(current.id, action, api)
        await refresh(source, undefined, payment)
        setUncertain(false)
      } catch (cause) {
        setUncertain(true)
        throw cause
      }
    })
  }
  const selectedAccount = accounts.find((item) => item.id === source)
  const recipients = targets.map((item) => ({
    id: item.id,
    name: item.owner_name || item.name,
    initials: (item.owner_name || item.name)
      .split(/\s+/)
      .map((word) => word[0])
      .slice(0, 2)
      .join(""),
    account: item.name,
    avatar: item.owner_username,
  }))
  const operations = payments.map((item) => operation(item, source))
  const activeOperation = current ? operation(current, source) : null
  const snapshot = {
    draft,
    operations: activeOperation
      ? [
          activeOperation,
          ...operations.filter((item) => item.id !== activeOperation.id),
        ]
      : operations,
    transfer: {
      stage: uncertain ? "error" : current ? stageFor(current) : "details",
      total: selectedAccount ? safeMinor(selectedAccount.balance_minor) : 0,
      reserved: selectedAccount ? safeMinor(selectedAccount.reserved_minor) : 0,
      available: selectedAccount
        ? safeMinor(selectedAccount.available_minor)
        : 0,
      minor: current
        ? safeMinor(current.amount_minor)
        : command.pending
          ? safeMinor(command.pending.amount_minor)
          : 0,
      confirmed: !!current?.confirmed_at,
      error: formError,
    },
  }
  return {
    snapshot,
    accounts,
    source,
    selectedAccount,
    recipients,
    payments,
    current,
    loading,
    busy,
    uncertain,
    error,
    accountNotice,
    refresh: () =>
      run(async () => {
        await refresh(source)
      }),
    selectAccount: (id: string) =>
      run(async () => {
        if (uncertain)
          throw new Error("Сначала уточните статус текущего перевода.")
        if (!accounts.some((item) => item.id === id))
          throw new Error("Выбранный счёт недоступен.")
        try {
          localStorage.setItem(accountPreferenceKey, id)
        } catch {
          /* Selection still works when browser storage is unavailable. */
        }
        setAccountNotice("")
        setCurrent(null)
        setDraft({ recipientId: "", amount: "", note: "" })
        await refresh(id)
      }),
    updateDraft: (changes: Partial<typeof draft>) => {
      if (!current && !uncertain && !inCommand.current)
        setDraft((previous) => ({ ...previous, ...changes }))
    },
    validateAmount: () =>
      setFormError(amountError(draft.amount, availableForValidation)),
    submit,
    confirm: () => transition("confirm"),
    cancel: () => transition("cancel"),
    recover: () =>
      current
        ? run(async () => {
            const payment = await api<Payment>(`/api/transfers/${current.id}/`)
            await refresh(source, undefined, payment)
            setUncertain(false)
          })
        : submit(),
    startNew: (recipientId?: string) => {
      if (uncertain || inCommand.current) return false
      if (
        current &&
        !["settled", "cancelled", "declined", "expired", "failed"].includes(
          current.state
        )
      )
        return false
      setCurrent(null)
      setFormError("")
      setDraft({
        recipientId: recipientId ?? recipients[0]?.id ?? "",
        amount: "",
        note: "",
      })
      return true
    },
  }
}
