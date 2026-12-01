import test from 'node:test'
import assert from 'node:assert/strict'
import {createFinancialSandboxController} from '../../design/phase1/components/src/api/financial-sandbox.ts'

test('an uncertain sandbox run survives navigation and retries the original scenario and key', async()=>{
  let saved=null
  const storage={get:()=>saved,set:value=>{saved=value}}
  const sent=[]
  const input={scenario:'quiet_app',response_profile:'all_confirm'}
  const first=createFinancialSandboxController(async body=>{sent.push(body);throw new TypeError('offline')},storage,()=> 'original')
  await assert.rejects(first.submit(input))
  assert.equal(saved.idempotency_key,'original')
  const restored=createFinancialSandboxController(async body=>{sent.push(body);return {id:'run'}},storage,()=> 'new')
  await assert.rejects(restored.submit({...input,scenario:'ato'}))
  await restored.submit(input)
  assert.deepEqual(sent[0],sent[1])
  assert.equal(saved,null)
})

test('concurrent clicks share one request and recovery retains the key after a 403', async()=>{
  let saved=null
  let resolve
  let calls=0
  const storage={get:()=>saved,set:value=>{saved=value}}
  const input={scenario:'ato',response_profile:'normal'}
  const controller=createFinancialSandboxController(()=>{calls++;return new Promise(done=>{resolve=done})},storage,()=> 'one')
  const first=controller.submit(input)
  const second=controller.submit(input)
  assert.equal(first,second)
  await Promise.resolve()
  assert.equal(calls,1)
  resolve({id:'one'})
  await first
  assert.equal(saved,null)
  saved={...input,idempotency_key:'uncertain'}
  const recovery=createFinancialSandboxController(async()=>{throw Object.assign(new Error('forbidden'),{status:403})},storage)
  await assert.rejects(recovery.submit(input))
  assert.equal(saved.idempotency_key,'uncertain')
})
