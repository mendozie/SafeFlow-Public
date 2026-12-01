import test from 'node:test'
import assert from 'node:assert/strict'
import { createRefundCommand } from '../../design/phase1/components/src/api/use-analyst.ts'

test('uncertain refund response retries exactly the same payment, key and amount', async () => {
  const sent = []
  const command = createRefundCommand(async (path, body) => {
    sent.push({ path, body })
    if (sent.length === 1) throw new TypeError('connection lost after commit')
    return { id: 'refund-saved' }
  })
  await assert.rejects(command.submit('payment-1', '1250', 'Возврат по делу'))
  await command.submit('payment-1', '1250', 'Возврат по делу')
  assert.deepEqual(sent[1], sent[0])
})

test('refund retry remains idempotent after restoring the pending request', async () => {
  let pending = null
  const storage = { get: () => pending, set: value => { pending = value } }
  const sent = []
  const send = async (path, body) => { sent.push({path, body}); if (sent.length === 1) throw new TypeError('lost response'); return {id:'saved'} }
  await assert.rejects(createRefundCommand(send, storage).submit('payment-2','1','Возврат'))
  await createRefundCommand(send, storage).submit('payment-2','1','Возврат')
  assert.deepEqual(sent[1], sent[0])
  assert.equal(pending, null)
})
import { ApiError } from '../../design/phase1/components/src/api/http.ts'
test('permission rejection after an uncertain result preserves the original refund key', async () => {
  let step = 0; const sent=[]
  const command=createRefundCommand(async(path,body)=>{sent.push(body);step++;if(step===1)throw new TypeError('lost');if(step===2)throw new ApiError(403,'permission changed');return {id:'saved'}})
  await assert.rejects(command.submit('p','1','reason'))
  await assert.rejects(command.submit('p','1','reason'))
  assert.ok(command.pending)
  await command.submit('p','1','reason')
  assert.deepEqual(sent[0],sent[2])
})
