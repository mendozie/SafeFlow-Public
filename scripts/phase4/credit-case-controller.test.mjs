import test from 'node:test'
import assert from 'node:assert/strict'
import {apiResponse,setExpectedActor} from '../../design/phase1/components/src/api/http.ts'
import {createCreditCaseCommand} from '../../design/phase1/components/src/api/credit-cases.ts'

test('case PUT keeps the actor binding and sends the revision as JSON',async()=>{
  const original=globalThis.fetch
  let request
  globalThis.fetch=async(_url,options)=>{request=options;return new Response(JSON.stringify({case:{revision:1}}),{status:200,headers:{'Content-Type':'application/json'}})}
  setExpectedActor('analyst-7')
  try {
    await apiResponse('/api/credit/cases/op/',{expected_revision:0},undefined,'PUT')
    assert.equal(request.method,'PUT')
    assert.equal(request.headers.get('X-SafeFlow-Actor'),'analyst-7')
    assert.equal(JSON.parse(request.body).expected_revision,0)
  } finally {globalThis.fetch=original;setExpectedActor(null)}
})

test('case recovery reuses the saved revision and does not replace the draft with another operation',async()=>{
  let saved=null
  const storage={get:()=>saved,set:value=>{saved=value}}
  const input={operation_id:'op',conclusion:'fraud',note:'manual assessment',expected_revision:3}
  const first=createCreditCaseCommand(async()=>{throw new TypeError('offline')},storage,()=> 'case-key')
  await assert.rejects(first.submit(input))
  assert.equal(saved.expected_revision,3)
  const sent=[]
  const retry=createCreditCaseCommand(async body=>{sent.push(body);return {case:{revision:4}}},storage)
  await assert.rejects(retry.submit({...input,operation_id:'other'}))
  await retry.submit(input)
  assert.equal(sent[0].idempotency_key,'case-key')
  assert.equal(saved,null)
})

test('an optimistic conflict requires a new explicit revision and preserves the supplied draft',async()=>{
  let saved=null
  let fail=true
  const input={operation_id:'op',conclusion:'fraud',note:'preserve this',expected_revision:2}
  const sent=[]
  const controller=createCreditCaseCommand(async body=>{sent.push(body);if(fail){fail=false;throw Object.assign(new Error('changed'),{status:409})}return {case:{revision:4}}},{get:()=>saved,set:value=>{saved=value}},()=>String(sent.length))
  await assert.rejects(controller.submit(input))
  assert.equal(controller.pending,null)
  assert.equal(input.note,'preserve this')
  await controller.submit({...input,expected_revision:3})
  assert.equal(sent[1].expected_revision,3)
  assert.notEqual(sent[0].idempotency_key,sent[1].idempotency_key)
})
