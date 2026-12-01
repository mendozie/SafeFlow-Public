import test from 'node:test'
import assert from 'node:assert/strict'
import { generationCommand } from '../../design/phase1/components/src/api/generation-command.ts'

test('lost generation response retains body and key across reload, isolated by actor', async () => {
  const values = new Map()
  const storage = {getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k)}
  const first = generationCommand(storage, '1', async()=>{throw new TypeError('lost')}, ()=> 'key-one')
  await assert.rejects(first.submit('/probe/', {config:{n:100}}))
  const sent = []
  const retry = generationCommand(storage, '1', async(path,body)=>{sent.push({path,body});return {id:'saved'}})
  assert.equal(generationCommand(storage,'2',async()=>({})).pending, null)
  await assert.rejects(retry.submit('/probe/', {config:{n:200}}), /предыдущ/)
  await retry.retry()
  assert.deepEqual(sent,[{path:'/probe/',body:{config:{n:100},idempotency_key:'key-one'}}])
  assert.equal(retry.pending,null)
})
