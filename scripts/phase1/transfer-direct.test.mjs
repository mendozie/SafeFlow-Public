import test from 'node:test'
import assert from 'node:assert/strict'
import {createClientSession} from '../../design/phase1/components/src/workspace/client-session.mjs'

test('one normal submit settles once and keeps other reserves intact', () => {
  const session = createClientSession()
  session.updateDraft({amount:'12500'})
  session.submit()
  session.submit()
  const result=session.getSnapshot()
  assert.equal(result.transfer.stage,'settled')
  assert.equal(result.transfer.total,17200000)
  assert.equal(result.transfer.reserved,1220000)
  assert.equal(result.operations.length,1)
})

test('single submit retains validation and conditional antifraud gates', () => {
  const invalid=createClientSession()
  invalid.updateDraft({amount:'0'})
  invalid.submit()
  assert.equal(invalid.getSnapshot().transfer.stage,'details')
  assert.equal(invalid.getSnapshot().transfer.reserved,1220000)
  const gated=createClientSession()
  gated.submit('cooling')
  gated.confirm()
  assert.equal(gated.getSnapshot().transfer.stage,'cooling')
  assert.equal(gated.getSnapshot().transfer.total,18450000)
  gated.advanceTime()
  assert.equal(gated.getSnapshot().transfer.stage,'settled')
  assert.equal(gated.getSnapshot().transfer.total,17200000)
})

test('receipt identity and transaction time persist after opening another transfer', () => {
  const session = createClientSession()
  session.submit()
  const saved=session.getSnapshot().operations[0]
  assert.match(saved.receiptId, /^[0-9a-f-]{36}$/)
  assert.match(saved.date, /^\d{2}-\d{2}-\d{4} · \d{2}:\d{2}$/)
  assert.equal(saved.recipientAccount,'•• 9012')
  session.startNew('ivan')
  session.updateDraft({amount:'100'})
  session.submit()
  const operations=session.getSnapshot().operations
  assert.notEqual(operations[0].receiptId,saved.receiptId)
  assert.deepEqual(operations[1],saved)
})
