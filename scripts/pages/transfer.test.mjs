import assert from "node:assert/strict"
import test from "node:test"
import { createDemoBank } from "../../design/phase1/components/pages/demo-bank.ts"

test("a first transfer of exactly 5,000 rubles reserves funds until the client confirms", () => {
  const bank = createDemoBank()
  const held = bank.send("ivan", "5000")
  assert.equal(held.transfer.stage, "confirmation")
  assert.equal(held.transfer.available, 16730000)
  assert.equal(held.transfer.total, 18450000)
  const receipt = bank.confirm()
  assert.equal(receipt.transfer.stage, "settled")
  assert.equal(receipt.transfer.total, 17950000)
  assert.equal(receipt.operations[0].receiptId, held.operations[0].receiptId)
  assert.deepEqual(receipt.assessment, { priorTransfers: 0, needsConfirmation: true })
})

test("a known recipient or an amount one kopeck below the threshold clears on first submit", () => {
  for (const [recipient, amount, minor, count] of [
    ["anna", "12500", 1250000, 4],
    ["elena", "125,25", 12525, 2],
    ["ivan", "4 999,99", 499999, 0],
  ]) {
    const bank = createDemoBank()
    const payment = bank.send(recipient, amount)
    assert.equal(payment.transfer.stage, "settled")
    assert.deepEqual(payment.assessment, { priorTransfers: count, needsConfirmation: false })
    assert.equal(payment.operations[0].amountMinor, minor)
    assert.equal(payment.transfer.available, 17230000 - minor)
    assert.deepEqual(bank.send("ivan", "5000"), payment)
  }
})

test("invalid amounts create no operation or assessment, and the draft can be corrected", () => {
  const bank = createDemoBank()
  for (const amount of ["", "0", "12,345", "-1", "172300,01"]) {
    const result = bank.send("anna", amount)
    assert.ok(result.transfer.error)
    assert.equal(result.operations.length, 0)
    assert.equal(result.assessment, null)
    assert.equal(result.transfer.available, 17230000)
  }
  assert.equal(bank.send("anna", "0,01").operations[0].amountMinor, 1)
})

test("cancel releases only this transfer's reserve and preserves its screening decision", () => {
  const bank = createDemoBank()
  const held = bank.send("ivan", "7250,50")
  const cancelled = bank.cancel()
  assert.equal(cancelled.operations[0].stage, "cancelled")
  assert.equal(cancelled.operations[0].id, held.operations[0].id)
  assert.equal(cancelled.transfer.available, 17230000)
  assert.deepEqual(bank.confirm(), cancelled)
  assert.equal(cancelled.assessment.needsConfirmation, true)
})
