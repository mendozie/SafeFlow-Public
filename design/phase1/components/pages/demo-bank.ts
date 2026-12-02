import {
  createClientSession,
  recipients,
  type Operation,
} from "../src/workspace/client-session.mjs"

// new_recipient_amount.v1 from safeflow/rules.py, evaluated on settled outflows.
export const thresholdMinor = 500_000
export const contacts = recipients.filter(({ id }) =>
  ["anna", "ivan", "elena"].includes(id)
)

type Assessment = { priorTransfers: number; needsConfirmation: boolean }
export type BankRecord = {
  key: string
  operation: Operation
  assessment: Assessment | null
}
export type Bank = ReturnType<typeof createDemoBank>
export type BankState = ReturnType<Bank["snapshot"]>

const openingHistory: readonly [number, string, number, string][] = [
  [24, "anna", 145000, "Билеты"],
  [20, "elena", 320000, "Обед"],
  [16, "anna", 240000, "За покупки"],
  [12, "elena", 85000, "Кофе"],
  [7, "anna", 610000, "Бронирование"],
  [3, "income", 4500000, "Пополнение счёта"],
  [1, "anna", 180000, "Совместная поездка"],
]

function assess(
  records: BankRecord[],
  recipient: string,
  amountMinor: number
): Assessment {
  const priorTransfers = records.filter(
    ({ operation }) =>
      operation.stage === "settled" &&
      operation.direction !== "incoming" &&
      operation.recipient === recipient
  ).length
  return {
    priorTransfers,
    needsConfirmation: priorTransfers === 0 && amountMinor >= thresholdMinor,
  }
}

function sampleRecords(now: number) {
  const date = new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    timeZone: "Europe/Moscow",
  })
  const records: BankRecord[] = []
  for (const [daysAgo, recipientId, amountMinor, note] of openingHistory) {
    const contact = contacts.find(({ id }) => id === recipientId)
    const key = String(1094 + records.length)
    const operation: Operation = {
      id: "SF-" + key,
      receiptId: key,
      recipient: contact?.name ?? "Учебная бухгалтерия",
      recipientAccount: contact?.account ?? "•• 4082",
      amountMinor,
      note,
      direction: contact ? "outgoing" : "incoming",
      stage: "settled",
      date:
        date.format(now - daysAgo * 86_400_000).replaceAll(".", "-") +
        " · 12:00",
    }
    const assessment = contact
      ? assess(records, contact.name, amountMinor)
      : null
    records.unshift({ key, operation, assessment })
  }
  return records
}

export function createDemoBank() {
  const session = createClientSession()
  session.updateDraft({ amount: "2 500" })
  const samples = sampleRecords(Date.now())
  const assessments = new Map<string, Assessment>()
  const snapshot = () => {
    const state = session.getSnapshot()
    const records = state.operations
      .map((operation) => {
        const key = operation.receiptId!
        return { key, operation, assessment: assessments.get(key) ?? null }
      })
      .concat(samples)
    const active = ["details", "review"].includes(state.transfer.stage)
      ? null
      : records[0]
    return { ...state, records, active, assessment: active?.assessment ?? null }
  }
  return {
    snapshot,
    begin(recipientId?: string) {
      if (session.startNew(recipientId) && !session.getSnapshot().draft.amount)
        session.updateDraft({ amount: "2 500" })
      return snapshot()
    },
    updateDraft(changes: { recipientId?: string; amount?: string }) {
      session.updateDraft(changes)
      return snapshot()
    },
    send(recipientId: string, amount: string) {
      if (session.getSnapshot().transfer.stage !== "details") return snapshot()
      const contact = contacts.find(({ id }) => id === recipientId)
      if (!contact) throw new RangeError("Unknown demo contact")
      session.updateDraft({ recipientId, amount })
      session.review()
      const { transfer } = session.getSnapshot()
      if (transfer.stage === "review") {
        const assessment = assess(
          snapshot().records,
          contact.name,
          transfer.minor
        )
        session.check(assessment.needsConfirmation ? "confirmation" : "allow")
        assessments.set(
          session.getSnapshot().operations[0].receiptId!,
          assessment
        )
      }
      return snapshot()
    },
    confirm() {
      session.confirm()
      return snapshot()
    },
    cancel() {
      session.cancel()
      return snapshot()
    },
  }
}
