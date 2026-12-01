export type CreditConclusion =
  "unreviewed" | "legitimate" | "fraud" | "inconclusive"
export type CreditCase = {
  operation_id: string
  facility_id: string
  refundable_minor: string
  owner_name: string
  kind: string
  amount_minor: string
  state: string
  assessment: Record<string, unknown>
  event: Record<string, unknown>
  history: Record<string, unknown>[]
  case_history: Record<string, unknown>[]
  case: { conclusion: CreditConclusion; note: string; revision: number }
}
export type CreditCaseInput = {
  operation_id: string
  conclusion: CreditConclusion
  note: string
  expected_revision: number
}
export type CreditCasePending = CreditCaseInput & { idempotency_key: string }
export type CreditCaseStorage = {
  get(): CreditCasePending | null
  set(value: CreditCasePending | null): void
}
export function createCreditCaseCommand(
  send: (body: CreditCasePending) => Promise<CreditCase>,
  storage: CreditCaseStorage,
  key: () => string = () => crypto.randomUUID()
) {
  let pending = storage.get()
  let uncertain = !!pending
  let active: Promise<CreditCase> | null = null
  return {
    get pending() {
      return pending
    },
    submit(input: CreditCaseInput): Promise<CreditCase> {
      if (active) return active
      if (
        pending &&
        (Object.keys(input) as (keyof CreditCaseInput)[]).some(
          (field) => input[field] !== pending![field]
        )
      )
        return Promise.reject(
          new Error("Сначала уточните результат сохранения.")
        )
      const body = pending ?? { ...input, idempotency_key: key() }
      try {
        storage.set(body)
      } catch {
        return Promise.reject(
          new Error("Не удалось сохранить ключ повтора в хранилище вкладки.")
        )
      }
      pending = body
      active = Promise.resolve()
        .then(() => send({ ...body }))
        .then((result) => {
          pending = null
          uncertain = false
          storage.set(null)
          return result
        })
        .catch((error) => {
          const status = (error as { status?: number })?.status
          if (
            status === 409 ||
            (!uncertain && status && status >= 400 && status < 500)
          ) {
            pending = null
            storage.set(null)
          } else {
            uncertain = true
            pending = body
          }
          throw error
        })
        .finally(() => {
          active = null
        })
      return active
    },
  }
}
