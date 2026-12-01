import type { Operation } from "./client-session.mjs"
import { contactName, operationAmount } from "./client-presentation.mjs"

export function receiptData(operation: Operation, live = false) {
  if (operation.stage !== "settled")
    throw new Error("Квитанция доступна только для исполненной операции")
  if (
    !Number.isSafeInteger(operation.amountMinor) ||
    operation.amountMinor <= 0
  )
    throw new Error("Некорректная сумма операции")
  return {
    number: `${live ? "SF" : "SF-DEMO"}-${operation.receiptId ?? operation.id}`,
    amount: operationAmount(operation.amountMinor, operation.direction),
    contact: live ? operation.recipient : contactName(operation.recipient),
    account: operation.recipientAccount ?? "Не указан",
    date: operation.date,
    note: operation.note,
    direction: operation.direction,
    fee: "0,00 ₽",
  }
}
