import test from 'node:test'
import assert from 'node:assert/strict'
import { parseAmount, createTransferCommand, operationTime } from '../../design/phase1/components/src/api/client-model.ts'
import { receiptData } from '../../design/phase1/components/src/workspace/receipt-data.ts'
import { loadPaymentHistory } from '../../design/phase1/components/src/api/payment-history.ts'

test('a transfer amount uses exact canonical integer kopecks', () => {
  assert.equal(parseAmount('1 234,56'), '123456')
  assert.equal(parseAmount('0.01'), '1')
  assert.throws(() => parseAmount('1.001'))
  assert.throws(() => parseAmount('0'))
  assert.throws(() => parseAmount('-1'))
})

test('lost response retries the same transfer key and body', async () => {
  const sent = []
  let next = 0
  const command = createTransferCommand(async body => {
    sent.push(body)
    if (sent.length === 1) throw new TypeError('connection lost after commit')
    return { id: 'saved-payment' }
  }, () => `key-${++next}`)
  const body = { source: 'alice', target: 'bob', amount_minor: '1250', note: '' }
  await assert.rejects(command.submit(body))
  await command.submit(body)
  assert.deepEqual(sent[0], sent[1])
})

test('live receipts preserve the persisted payment identifier', () => {
  const receipt = receiptData({ id: 'stored-uuid', receiptId: 'stored-uuid', stage: 'settled', amountMinor: 1250, recipient: 'Борис · Основной', date: '17-09-2026', note: '' }, true)
  assert.equal(receipt.number, 'SF-stored-uuid')
  assert.equal(receipt.contact, 'Борис · Основной')
})

test('double submit shares one in-flight request and changed body cannot reuse its key', async () => {
  let complete
  let calls = 0
  const command = createTransferCommand(() => { calls++; return new Promise(resolve => { complete = resolve }) }, () => 'same-key')
  const body = { source: 'alice', target: 'bob', amount_minor: '1250', note: '' }
  const first = command.submit(body)
  const second = command.submit(body)
  assert.equal(calls, 1)
  complete({ id: 'saved' })
  await Promise.all([first, second])
  await assert.rejects(command.submit({ ...body, amount_minor: '2500' }), /Сначала уточните/)
})

test('restored uncertain command reuses its original key after a page reload', async () => {
  const saved = { source: 'alice', target: 'bob', amount_minor: '1250', note: '', idempotency_key: 'persisted' }
  let actual
  const command = createTransferCommand(async body => { actual = body }, () => 'wrong-new-key', saved)
  await command.submit(saved)
  assert.deepEqual(actual, saved)
})

test('history loads every page at the first response sequence boundary', async t => {
  const urls = []
  t.mock.method(globalThis, 'fetch', async url => {
    urls.push(url)
    return new Response(JSON.stringify(urls.length === 1 ? [{id:'first'}] : [{id:'second'}]), {headers:{'Content-Type':'application/json','X-Total-Count':'2','X-Through-Seq':'89'}})
  })
  const history = await loadPaymentHistory('owned-account')
  assert.deepEqual(history.map(row => row.id), ['first', 'second'])
  assert.match(urls[1], /offset=1/)
  assert.match(urls[1], /through_seq=89/)
})

test('cash flow and receipt date follow settlement after cooling, not creation', () => {
  assert.equal(operationTime({state:'settled',created_at:'2026-09-17T10:00:00Z',journal:[{kind:'settled',at:'2026-09-19T10:00:00Z'}]}), '2026-09-19T10:00:00Z')
})


test('amount validity follows current available kopecks without changing the input', async () => {
  const { amountError } = await import('../../design/phase1/components/src/api/client-model.ts')
  assert.match(amountError('12,51', '1250'), /Недостаточно/)
  assert.equal(amountError('12,50', '1250'), '')
  assert.match(amountError('12,50', '1200'), /Недостаточно/)
  assert.equal(amountError('', '1250'), '')
  assert.match(amountError('1,234', '1250'), /копейки/)
})
