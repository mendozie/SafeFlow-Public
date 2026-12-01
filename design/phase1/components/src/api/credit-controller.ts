import type {
  CreditCard,
  CreditCommand,
  CreditPending,
  CreditQuote,
  CreditQuoteInput,
} from "./credit-contracts.ts"
export type CreditTransport = <T>(path: string, body?: unknown) => Promise<T>
export type CreditSnapshot = {
  card: CreditCard | null
  loading: boolean
  busy: boolean
  error: string
  pending: CreditPending | null
  quote: CreditQuote | null
  quoting: boolean
}
export function createCreditController(
  transport: CreditTransport,
  account: string,
  key: () => string = () => crypto.randomUUID(),
  restored: CreditPending | null = null,
  persist: (value: CreditPending | null) => void = () => {}
) {
  let state: CreditSnapshot = {
    card: null,
    loading: false,
    busy: false,
    error: "",
    pending: restored,
    quote: null,
    quoting: false,
  }
  const listeners = new Set<() => void>()
  let disposed = false
  let quoteRevision = 0
  let loadRevision = 0
  function update(patch: Partial<CreditSnapshot>) {
    if (disposed) return
    state = { ...state, ...patch }
    listeners.forEach((listener) => listener())
  }
  function remember(value: CreditPending | null) {
    persist(value)
    update({ pending: value })
  }
  async function load(cardId?: string) {
    const revision = ++loadRevision
    update({ loading: true, error: "" })
    try {
      const card = cardId
        ? await transport<CreditCard>(`/api/credit/${cardId}/`)
        : ((await transport<CreditCard[]>("/api/credit/")).find(
            (item) => item.account === account
          ) ?? null)
      if (revision === loadRevision) update({ card, loading: false })
    } catch (error) {
      if (revision === loadRevision)
        update({
          loading: false,
          error:
            error instanceof Error
              ? error.message
              : "Не удалось загрузить карту.",
        })
      throw error
    }
  }
  async function dispatch(pending: CreditPending) {
    if (state.busy) return
    const recovery = !!state.pending
    try {
      remember(pending)
    } catch (error) {
      update({
        error:
          error instanceof Error
            ? error.message
            : "Не удалось сохранить ключ повтора.",
      })
      return
    }
    update({ busy: true, error: "", quote: null, quoting: false })
    try {
      ++loadRevision
      ++quoteRevision
      const card = await transport<CreditCard>(pending.path, pending.body)
      update({ card, loading: false })
      remember(null)
    } catch (error) {
      const status = (error as { status?: number })?.status
      if (!recovery && status && status >= 400 && status < 500) remember(null)
      update({
        error:
          error instanceof Error
            ? error.message
            : "Не удалось выполнить команду.",
      })
    } finally {
      update({ busy: false })
    }
  }
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    async refresh() {
      try {
        await load()
      } catch {
        /* error exposed in snapshot */
      }
    },
    command(cardId: string, body: CreditCommand) {
      if (state.pending || state.busy) return Promise.resolve()
      return dispatch({
        path: `/api/credit/${cardId}/commands/`,
        body: { ...body, idempotency_key: key() },
      })
    },
    open() {
      if (state.pending || state.busy) return Promise.resolve()
      return dispatch({
        path: "/api/credit/",
        body: { account, limit_minor: "10000000", idempotency_key: key() },
      })
    },
    async retry() {
      if (state.pending) await dispatch(state.pending)
    },
    async quote(cardId: string, body: CreditQuoteInput) {
      const revision = ++quoteRevision
      update({ quoting: true, error: "" })
      try {
        const quote = await transport<CreditQuote>(
          `/api/credit/${cardId}/quote/`,
          body
        )
        if (revision === quoteRevision) update({ quote })
      } catch (error) {
        if (revision === quoteRevision)
          update({
            error:
              error instanceof Error
                ? error.message
                : "Не удалось рассчитать комиссию.",
          })
      } finally {
        if (revision === quoteRevision) update({ quoting: false })
      }
    },
    clearQuote() {
      ++quoteRevision
      update({ quote: null, quoting: false })
    },
    dispose() {
      disposed = true
      listeners.clear()
    },
  }
}
