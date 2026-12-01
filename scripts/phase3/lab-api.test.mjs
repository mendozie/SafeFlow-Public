import test from 'node:test'
import assert from 'node:assert/strict'
import { createLabRunCommand, labCommandStorage } from '../../design/phase1/components/src/api/lab-command.ts'
import { ApiError } from '../../design/phase1/components/src/api/http.ts'
const input = {n:30, seed:42, fraud_ratio:'0.05', duration_days:30, clients:3, pace_per_second:5, mode:'analytical', artifact_id:null}
function storage() {
  let value = null
  return { get: () => structuredClone(value), set: next => { value = structuredClone(next) } }
}
test('a first definitive validation rejection releases the form for corrected config', async () => {
  const persisted = storage()
  const sent = []
  let index = 0
  const command = createLabRunCommand(async body => {
    sent.push(body)
    if (sent.length === 1) throw new ApiError(400, 'invalid config')
    return {id:'run'}
  }, persisted, () => `key-${++index}`)
  await assert.rejects(command.submit(input))
  assert.equal(command.pending, null)
  assert.equal(persisted.get(), null)
  await command.submit({...input, n:60})
  assert.equal(sent[1].n, 60)
  assert.notEqual(sent[0].idempotency_key, sent[1].idempotency_key)
})
test('unknown response survives reload and later forbidden response cannot discard the key', async () => {
  const persisted = storage()
  const first = createLabRunCommand(async () => { throw new TypeError('lost response') }, persisted, ()=>'original-key')
  await assert.rejects(first.submit(input))
  const retryBodies = []
  const reloaded = createLabRunCommand(async body => { retryBodies.push(body); throw new ApiError(403,'session expired') }, persisted)
  await assert.rejects(reloaded.submit(input))
  assert.equal(reloaded.pending.body.idempotency_key, 'original-key')
  assert.equal(persisted.get().body.idempotency_key, 'original-key')
  const authenticatedAgain = createLabRunCommand(async body => { retryBodies.push(body); return {id:'same-saved-run'} }, persisted)
  await authenticatedAgain.submit(input)
  assert.deepEqual(retryBodies[0], retryBodies[1])
  assert.equal(persisted.get(), null)
})

test('an in-flight reload is uncertain and storage is isolated by authenticated user', async () => {
  const values = new Map()
  const browser = {getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)}
  let finish
  const owner = labCommandStorage(browser,'researcher-1')
  const command = createLabRunCommand(()=>new Promise(resolve=>{finish=resolve}),owner,()=> 'pending-key')
  const request = command.submit(input)
  await Promise.resolve()
  assert.equal(labCommandStorage(browser,'researcher-2').get(), null)
  const reloaded = createLabRunCommand(async()=>{throw new ApiError(403,'session expired')}, owner)
  await assert.rejects(reloaded.submit(input))
  assert.equal(owner.get().body.idempotency_key,'pending-key')
  finish({id:'saved'})
  await request
})
