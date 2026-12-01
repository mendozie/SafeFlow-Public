export type SandboxInput = { scenario: string; response_profile: string }
export type SandboxBody = SandboxInput & { idempotency_key: string }
export type SandboxRun = {
  id: string
  world: string
  account: string
  account_name?: string
  scenario: string
  response_profile: string
  quality_status: string
  policy_version: string
  projector_version: string
  created_at: string
  steps: {
    id: string
    kind: string
    amount_minor: string
    state: string
    reason_codes: string[]
    assessment?: Record<string, unknown>
  }[]
  metrics: {
    attempts: number
    interventions: number
    expired: number
    settled: number
    delay_seconds: number
  }
  cash_balance_minor: string
  credit_principal_minor: string
}
export type SandboxStorage = {
  get(): SandboxBody | null
  set(value: SandboxBody | null): void
}
export function createFinancialSandboxController(
  send: (body: SandboxBody) => Promise<SandboxRun>,
  storage: SandboxStorage,
  key: () => string = () => crypto.randomUUID()
) {
  let pending = storage.get()
  let uncertain = !!pending
  let inFlight: Promise<SandboxRun> | null = null
  return {
    get pending() {
      return pending
    },
    submit(input: SandboxInput): Promise<SandboxRun> {
      if (inFlight) return inFlight
      if (
        pending &&
        (pending.scenario !== input.scenario ||
          pending.response_profile !== input.response_profile)
      )
        return Promise.reject(
          new Error("Сначала уточните результат предыдущего запуска.")
        )
      const body = pending ?? { ...input, idempotency_key: key() }
      try {
        storage.set(body)
      } catch {
        return Promise.reject(
          new Error(
            "Не удалось сохранить ключ повтора. Разрешите хранилище вкладки перед запуском."
          )
        )
      }
      pending = body
      inFlight = Promise.resolve()
        .then(() => send({ ...body }))
        .then((run) => {
          pending = null
          uncertain = false
          storage.set(null)
          return run
        })
        .catch((error) => {
          const status = (error as { status?: number })?.status
          if (!uncertain && status && status >= 400 && status < 500) {
            pending = null
            storage.set(null)
          } else {
            uncertain = true
            pending = body
          }
          throw error
        })
        .finally(() => {
          inFlight = null
        })
      return inFlight
    },
  }
}
