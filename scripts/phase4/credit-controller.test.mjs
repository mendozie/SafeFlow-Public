import test from 'node:test'
import assert from 'node:assert/strict'
import { createCreditController } from '../../design/phase1/components/src/api/credit-controller.ts'

test('a lost spend response retries the same monetary command and key', async () => {
  const sent = []
  let fail = true
  const controller = createCreditController(async (path, body) => {
    if (body) {
      sent.push({path, body:structuredClone(body)})
      if (fail) { fail=false; throw new TypeError('connection lost') }
    }
    return {id:'card-1'}
  }, 'account-1', () => 'stable-key')
  await controller.command('card-1', {command:'spend',amount_minor:'1000000',operation_kind:'transfer',target:'account-2'})
  await controller.retry()
  assert.equal(sent.length, 2)
  assert.deepEqual(sent[0], sent[1])
  assert.equal(sent[1].body.idempotency_key, 'stable-key')
  assert.equal(controller.getSnapshot().pending, null)
  assert.equal(controller.getSnapshot().card.id, 'card-1')
})

test('a stale list response cannot replace a completed monetary command', async () => {
  let finish
  const controller = createCreditController(async (path, body) => body ? {id:'card-1',account:'account-1',principal_minor:'10000'} : new Promise(resolve=>{finish=resolve}), 'account-1', ()=>'key')
  const loading = controller.refresh()
  await controller.command('card-1', {command:'spend',amount_minor:'10000',operation_kind:'purchase'})
  finish([{id:'card-1',account:'account-1',principal_minor:'0'}])
  await loading
  assert.equal(controller.getSnapshot().card.principal_minor, '10000')
})

test('an unresolved command blocks new mutations and survives controller recreation', async () => {
  let saved
  const controller = createCreditController(async()=>{throw new TypeError('offline')}, 'account-1', ()=>'key', null, value=>{saved=value})
  await controller.command('card-1',{command:'repay',amount_minor:'1200'})
  await controller.command('card-1',{command:'repay',amount_minor:'9999'})
  assert.equal(saved.body.amount_minor,'1200')
  const sent=[]
  const recovered=createCreditController(async(path,body)=>{sent.push({path,body}); return {id:'card-1'}}, 'account-1', ()=>'new-key', saved)
  await recovered.retry()
  assert.equal(sent[0].body.idempotency_key,'key')
  assert.equal(sent[0].body.amount_minor,'1200')
})

test('definitive validation failure clears pending but preserves the error', async () => {
  const controller=createCreditController(async()=>{throw Object.assign(new Error('insufficient capacity'),{status:400})},'account-1',()=>'key')
  await controller.command('card-1',{command:'spend',amount_minor:'10000',operation_kind:'cash'})
  assert.equal(controller.getSnapshot().pending,null)
  assert.equal(controller.getSnapshot().error,'insufficient capacity')
})

test('a validation response after a lost reply cannot erase an unresolved monetary command', async () => {
  let attempt=0
  const controller=createCreditController(async()=>{if(attempt++ === 0) throw new TypeError('offline');throw Object.assign(new Error('permission changed'),{status:403})},'account-1',()=>'key')
  await controller.command('card-1',{command:'spend',amount_minor:'10000',operation_kind:'cash'})
  await controller.retry()
  assert.equal(controller.getSnapshot().pending.body.idempotency_key,'key')
})

test('editing spend details invalidates an in-flight quote so old price cannot be submitted', async () => {
  let finish
  const controller = createCreditController(() => new Promise(resolve=>{finish=resolve}), 'account-1')
  const request = controller.quote('card-1',{operation_kind:'transfer',amount_minor:'1000000',target:'old-recipient'})
  controller.clearQuote()
  finish({amount_minor:'1000000',fee_minor:'60000',total_minor:'1060000'})
  await request
  assert.equal(controller.getSnapshot().quote,null)
  assert.equal(controller.getSnapshot().quoting,false)
})

test('a monetary command is not sent when its recovery key cannot be persisted', async()=>{
  let sends=0
  const controller=createCreditController(async()=>{sends++;return {id:'card'}},'account',()=> 'key',null,()=>{throw new Error('storage unavailable')})
  await controller.command('card',{command:'refund',operation_id:'op',amount_minor:'100'})
  assert.equal(sends,0)
  assert.match(controller.getSnapshot().error,/storage unavailable/)
})
