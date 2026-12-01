import { createTransfer } from "../../../refined/transfer-state.mjs"

export const recipients = Object.freeze(
  [
    { id: "anna", name: "Анна Морозова", initials: "АМ", account: "•• 9012" },
    { id: "ivan", name: "Иван Кузнецов", initials: "ИК", account: "•• 3471" },
    { id: "elena", name: "Елена Соколова", initials: "ЕС", account: "•• 6820" },
    { id: "maria", name: "Мария Светлова", initials: "МС", account: "•• 1094" },
  ].map(Object.freeze)
)

// UI session only. Monetary transitions stay in the shared transfer model.
export function createClientSession() {
  const validateRecipient = (id) => {
    if (!recipients.some((r) => r.id === id))
      throw new RangeError("Unknown demo recipient")
  }
  let transfer = createTransfer()
  let draft = { recipientId: "anna", amount: "12500", note: "" }
  let id = 1101
  let receiptId = crypto.randomUUID()
  let submittedAt = ""
  const markSubmitted = () => {
    if (submittedAt || ["details", "review"].includes(transfer.snapshot.stage))
      return
    const parts = new Intl.DateTimeFormat("ru-RU", {
      timeZone: "Europe/Moscow",
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date())
    const value = (type) => parts.find((part) => part.type === type).value
    submittedAt = `${value("day")}-${value("month")}-${value("year")} · ${value("hour")}:${value("minute")}`
  }
  const archived = []
  const operation = () => ({
    id: `SF-${id}`,
    recipient: recipients.find((r) => r.id === draft.recipientId).name,
    recipientAccount: recipients.find((r) => r.id === draft.recipientId)
      .account,
    receiptId,
    amountMinor: transfer.snapshot.minor,
    stage: transfer.snapshot.stage,
    date: submittedAt,
    note: draft.note,
  })
  return {
    getSnapshot() {
      return {
        transfer: transfer.snapshot,
        draft: { ...draft },
        operations: [
          ...(!["details", "review"].includes(transfer.snapshot.stage)
            ? [operation()]
            : []),
          ...archived,
        ].map((o) => ({ ...o })),
      }
    },
    updateDraft(changes) {
      if (transfer.snapshot.stage !== "details") return
      if (changes.recipientId !== undefined)
        validateRecipient(changes.recipientId)
      draft = { ...draft, ...changes }
    },
    review() {
      transfer.next(draft.amount, draft.note)
    },
    submit(outcome = "allow") {
      if (transfer.snapshot.stage !== "details") return
      transfer.next(draft.amount, draft.note)
      if (transfer.snapshot.stage === "review") transfer.check(outcome)
      markSubmitted()
    },
    check(outcome) {
      transfer.check(outcome)
      markSubmitted()
    },
    confirm() {
      transfer.confirm()
    },
    cancel() {
      transfer.cancel()
    },
    recover() {
      transfer.recover()
    },
    edit() {
      transfer.edit()
    },
    advanceTime() {
      transfer.advanceTime()
    },
    startNew(recipientId) {
      recipientId ??= ["settled", "cancelled", "declined"].includes(
        transfer.snapshot.stage
      )
        ? "anna"
        : draft.recipientId
      validateRecipient(recipientId)
      if (
        ["settled", "cancelled", "declined"].includes(transfer.snapshot.stage)
      ) {
        archived.unshift(operation())
        transfer = createTransfer(transfer.snapshot)
        draft = { recipientId, amount: "", note: "" }
        id++
        receiptId = crypto.randomUUID()
        submittedAt = ""
      }
      if (transfer.snapshot.stage !== "details") return false
      draft = { ...draft, recipientId }
      return true
    },
  }
}
