import { useCallback, useEffect, useRef, useState } from "react"
import { api, ApiError, errorMessage } from "./http.ts"
import { saveCaseRevision } from "./case-revision.ts"
import type { Payment, Session } from "./contracts.ts"

export type CaseRecord = {
  id: string
  conclusion: string
  note: string
  analyst_id: number
  revision: number
  last_change_id: string | null
  updated_at: string
}
export type AuditRecord = {
  id: number
  kind: string
  at: string
  actor_id: number
  payload: Record<string, unknown>
}
export type AnalystPayment = Payment & {
  audit?: AuditRecord[]
  refund_of?: string | null
  world: string
  event: Record<string, unknown>
  case: CaseRecord | null
  refunds?: { id: string; amount_minor: string; state: string }[]
  refundable_minor?: string
}
export type AnalystWorld = { id: string; name: string; clock: string }
export type Rules = {
  world: string
  config: {
    enabled: string[]
    amount_threshold_rub: number
    velocity_count_1h: number
    weights: Record<string, number>
    flag_threshold: number
  }
  rule_ids: string[]
  audit?: AuditRecord[]
}

export type Policy = {
  world: string
  config: {
    flagged_action: "confirm" | "cool_off" | "decline"
    cooling_confirmation: boolean
  }
  audit: AuditRecord[]
}

type RefundRequest = {
  id: string
  amount: string
  reason: string
  key: string
  uncertain?: boolean
}
export function createRefundCommand(
  send: (path: string, body: unknown) => Promise<unknown> = api,
  storage?: {
    get: () => RefundRequest | null
    set: (value: RefundRequest | null) => void
  }
) {
  let pending: RefundRequest | null = storage?.get() ?? null
  let running: Promise<unknown> | null = null
  return {
    get pending() {
      return pending
    },
    submit(id: string, amount: string, reason: string) {
      if (running) return running
      if (
        pending &&
        (pending.id !== id ||
          pending.amount !== amount ||
          pending.reason !== reason)
      )
        return Promise.reject(
          new Error(
            "Сначала повторите незавершённый запрос возврата с прежними реквизитами."
          )
        )
      pending ??= { id, amount, reason, key: crypto.randomUUID() }
      storage?.set(pending)
      const request = pending
      running = send(`/api/analyst/payments/${id}/refund/`, {
        amount_minor: amount,
        reason,
        idempotency_key: request.key,
      })
        .then((result) => {
          pending = null
          storage?.set(null)
          return result
        })
        .catch((error) => {
          if (
            error instanceof ApiError &&
            error.status < 500 &&
            !request.uncertain
          ) {
            pending = null
            storage?.set(null)
          } else {
            request.uncertain = true
            storage?.set(request)
          }
          throw error
        })
        .finally(() => {
          running = null
        })
      return running
    },
  }
}

export function useAnalyst() {
  const [worlds, setWorlds] = useState<AnalystWorld[]>([])
  const [worldId, setWorldId] = useState("")
  const [stateFilter, setStateFilter] = useState("")
  const [payments, setPayments] = useState<AnalystPayment[]>([])
  const [detail, setDetail] = useState<AnalystPayment | null>(null)
  const [rules, setRules] = useState<Rules | null>(null)
  const [policy, setPolicy] = useState<Policy | null>(null)
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")
  const [worldNotice, setWorldNotice] = useState("")
  const generation = useRef(0)
  const worldEpoch = useRef(0)
  const refreshRequest = useRef(0)
  const worldPreferenceKey = useRef("")
  const refund = useRef(createRefundCommand())
  const [pendingRefund, setPendingRefund] = useState<RefundRequest | null>(null)
  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      if (!worldId) return
      const epoch = worldEpoch.current
      const request = ++refreshRequest.current
      const isCurrent = () => !signal?.aborted && epoch === worldEpoch.current && request === refreshRequest.current
      try {
        const params = new URLSearchParams({
          world: worldId,
          ...(stateFilter ? { state: stateFilter } : {}),
        })
        const [list, settings, policySettings] = await Promise.all([
          api<AnalystPayment[]>(
            `/api/analyst/payments/?${params}`,
            undefined,
            signal
          ),
          api<Rules>(
            `/api/analyst/worlds/${worldId}/rules/`,
            undefined,
            signal
          ),
          api<Policy>(
            `/api/analyst/worlds/${worldId}/policy/`,
            undefined,
            signal
          ),
        ])
        if (isCurrent()) {
          setPayments(list)
          setRules(settings)
          setPolicy(policySettings)
          setError("")
        }
      } catch (e) {
        if (isCurrent()) setError(errorMessage(e))
      } finally {
        if (isCurrent()) setLoading(false)
      }
    },
    [worldId, stateFilter]
  )
  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      api<AnalystWorld[]>("/api/analyst/worlds/", undefined, controller.signal),
      api<Session>("/api/session/", undefined, controller.signal),
    ])
      .then(([list, session]) => {
        if (controller.signal.aborted) return
        if (!session.user) throw new Error("Войдите заново.")
        const key = `safeflow-refund-pending:${session.user.id}`
        refund.current = createRefundCommand(api, {
          get: () => {
            const value = sessionStorage.getItem(key)
            return value ? JSON.parse(value) : null
          },
          set: (value) => {
            if (value) sessionStorage.setItem(key, JSON.stringify(value))
            else sessionStorage.removeItem(key)
            setPendingRefund(value)
          },
        })
        setPendingRefund(refund.current.pending)
        setWorlds(list)
        worldPreferenceKey.current = `safeflow-analyst-world:${session.user.id}`
        let preferred: string | null = null
        try {
          preferred = localStorage.getItem(worldPreferenceKey.current)
        } catch {
          /* Browser storage may be disabled. */
        }
        const selected =
          list.find((world) => world.id === preferred)?.id ?? list[0]?.id ?? ""
        if (preferred && preferred !== selected)
          setWorldNotice("Ранее выбранный мир больше недоступен. Выбран первый доступный мир.")
        setWorldId(selected)
        try {
          localStorage.setItem(worldPreferenceKey.current, selected)
        } catch {
          /* Selection still works without persistence. */
        }
        if (!list.length) setLoading(false)
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(e))
          setLoading(false)
        }
      })
    return () => controller.abort()
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    // Network synchronization: all result state updates follow the awaited request.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh(controller.signal)
    return () => controller.abort()
  }, [refresh])
  async function open(id: string) {
    const current = ++generation.current
    setDetail((previous) => previous?.id === id ? previous : null)
    setDetailLoading(true)
    setError("")
    setMessage("")
    try {
      const value = await api<AnalystPayment>(`/api/analyst/payments/${id}/`)
      if (current === generation.current) setDetail(value)
      return current === generation.current
    } catch (e) {
      if (current === generation.current) setError(errorMessage(e))
      return false
    } finally {
      if (current === generation.current) setDetailLoading(false)
    }
  }
  async function mutate(
    action: () => Promise<unknown>,
    success: string,
    id?: string
  ) {
    setBusy(true)
    setError("")
    setMessage("")
    try {
      await action()
      await refresh()
      const readback = id ? await open(id) : true
      if (readback) setMessage(success)
      else {
        setError("")
        setMessage("Запрос возврата принят сервером, но карточку обновить не удалось.")
      }
      return true
    } catch (e) {
      setError(errorMessage(e))
      return false
    } finally {
      setBusy(false)
    }
  }
  return {
    pendingRefund,
    retryRefund() {
      const request = refund.current.pending
      if (!request) return Promise.resolve(false)
      return mutate(
        () => refund.current.submit(request.id, request.amount, request.reason),
        "Возврат сохранён на сервере.",
        request.id
      )
    },
    worlds,
    worldId,
    stateFilter,
    payments,
    detail,
    rules,
    policy,
    loading,
    detailLoading,
    busy,
    error,
    message,
    worldNotice,
    setStateFilter(value: string) {
      setLoading(true)
      setStateFilter(value)
    },
    refresh,
    open,
    chooseWorld(id: string) {
      if (!worlds.some((world) => world.id === id)) return
      ++worldEpoch.current
      ++refreshRequest.current
      setWorldNotice("")
      try {
        localStorage.setItem(worldPreferenceKey.current, id)
      } catch {
        /* Selection still works without persistence. */
      }
      setLoading(true)
      ++generation.current
      setDetail(null)
      setDetailLoading(false)
      setRules(null)
      setPolicy(null)
      setPayments([])
      setWorldId(id)
    },
    async saveCase(id: string, conclusion: string, note: string, expectedRevision: number | null, changeId: string) {
      const currentGeneration = generation.current
      setBusy(true)
      setError("")
      setMessage("")
      try {
        const result = await saveCaseRevision(
          (body) => api(`/api/analyst/payments/${id}/case/`, body),
          async () => {
            const saved = await api<AnalystPayment>(`/api/analyst/payments/${id}/`)
            if (generation.current === currentGeneration)
              setDetail((current) => current?.id === id ? saved : current)
            return saved.case
          },
          { conclusion, note }, expectedRevision, changeId
        )
        if (generation.current === currentGeneration) {
          if (result.status === "saved") {
            await refresh()
            setMessage("Заключение сохранено на сервере.")
          } else if (result.status === "conflict") {
            setError("Заключение изменилось на сервере. Ваш текст сохранён в форме.")
          } else {
            setError("Результат сохранения не подтверждён. Проверьте связь перед повтором.")
          }
        }
        return result
      } catch (e) {
        setError(errorMessage(e))
        return { status: "unknown" as const, current: null }
      } finally {
        setBusy(false)
      }
    },
    refund(id: string, amount: string, reason: string) {
      return mutate(
        () => refund.current.submit(id, amount, reason),
        "Возврат сохранён на сервере.",
        id
      )
    },
    savePolicy(config: Policy["config"]) {
      return mutate(
        () => api(`/api/analyst/worlds/${worldId}/policy/`, config),
        "Политика сохранена. Она действует для следующих распоряжений."
      )
    },
    saveRules(config: Rules["config"]) {
      return mutate(
        () => api(`/api/analyst/worlds/${worldId}/rules/`, config),
        "Правила сохранены. Они действуют для следующих оценок."
      )
    },
  }
}
