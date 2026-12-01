import test from "node:test"
import assert from "node:assert/strict"
import { receiptData } from "../../design/phase1/components/src/workspace/receipt-data.ts"

const operation = { id: "SF-1048", receiptId: "sample-1048", recipient: "Анна Морозова", recipientAccount: "•••• 9012", amountMinor: 348050, direction: "outgoing", stage: "settled", date: "12-09-2026 14:35 МСК", note: "Спасибо" }
test("receipt preserves executed operation identity, amount and masked recipient", () => {
  const receipt = receiptData(operation)
  assert.equal(receipt.number, "SF-DEMO-sample-1048")
  assert.equal(receipt.amount.replaceAll("\u00a0", " "), "−3 480,50 ₽")
  assert.equal(receipt.contact, "Анна М.")
  assert.equal(receipt.account, "•••• 9012")
  assert.equal(receipt.date, operation.date)
  assert.equal(receipt.fee, "0,00 ₽")
})
test("receipt cannot certify an operation that has not settled", () => {
  for (const stage of ["processing", "confirmation", "cooling", "declined", "error", "cancelled"]) {
    assert.throws(() => receiptData({ ...operation, stage }), /исполненной/)
  }
})
test("receipt rejects invalid minor-unit money instead of writing a false amount", () => {
  for (const amountMinor of [NaN, -1, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => receiptData({ ...operation, amountMinor }), /сумма/)
  }
})
