export function parseAmount(value: string): string {
  const clean = value.replace(/\s/g, "")
  if (!/^\d+(?:[.,]\d{1,2})?$/.test(clean))
    throw new Error("Введите сумму с точностью до копейки.")
  const [whole, fraction = ""] = clean.split(/[.,]/)
  const minor = BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0"))
  if (minor <= 0n || minor > 9999999999999n)
    throw new Error(
      "Сумма должна быть больше нуля и не превышать лимит перевода."
    )
  return String(minor)
}
export function operationTime(payment: {
  state: string
  created_at: string
  journal: { kind: string; at: string }[]
}): string {
  if (payment.state === "settled") {
    const settled = payment.journal.find((entry) => entry.kind === "settled")
    if (!settled) throw new Error("В журнале нет времени исполнения операции.")
    return settled.at
  }
  return payment.created_at
}

export type TransferBody = {
  source: string
  target: string
  amount_minor: string
  note: string
  idempotency_key: string
}
export function createTransferCommand<T>(
  send: (body: TransferBody) => Promise<T>,
  key: () => string = () => crypto.randomUUID(),
  restored: TransferBody | null = null,
  persist: (body: TransferBody | null) => void = () => {}
) {
  let pending = restored
  let inFlight: Promise<T> | null = null
  return {
    get pending() {
      return pending
    },
    clear() {
      pending = null
      persist(null)
    },
    submit(body: Omit<TransferBody, "idempotency_key">): Promise<T> {
      if (inFlight) return inFlight
      if (
        pending &&
        ["source", "target", "amount_minor", "note"].some(
          (field) =>
            pending![field as keyof TransferBody] !==
            body[field as keyof typeof body]
        )
      ) {
        return Promise.reject(
          new Error("Сначала уточните результат предыдущего распоряжения.")
        )
      }
      pending ??= { ...body, idempotency_key: key() }
      persist(pending)
      inFlight = send({ ...pending }).finally(() => {
        inFlight = null
      })
      return inFlight
    },
  }
}

export function amountError(value: string, available: string): string {
  if (!value.trim()) return ""
  try {
    return BigInt(parseAmount(value)) > BigInt(available)
      ? "Недостаточно доступных средств. Уменьшите сумму или выберите другой счёт."
      : ""
  } catch (cause) {
    return cause instanceof Error ? cause.message : "Проверьте сумму."
  }
}
