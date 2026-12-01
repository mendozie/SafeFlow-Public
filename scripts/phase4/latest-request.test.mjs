import test from 'node:test'
import assert from 'node:assert/strict'
import { latestRequest } from '../../design/phase1/components/src/api/latest-request.ts'

test('a late reply or error cannot replace a newer selection', async () => {
  const gate = latestRequest()
  const shown = []
  let resolveOld, rejectOld
  const oldReply = new Promise((resolve) => { resolveOld = resolve })
  const oldError = new Promise((_, reject) => { rejectOld = reject })
  const first = gate.run(oldReply, (value) => shown.push(value), (error) => shown.push(error.message))
  const second = gate.run(Promise.resolve('new selection'), (value) => shown.push(value))
  resolveOld('old selection')
  await Promise.all([first, second])
  assert.deepEqual(shown, ['new selection'])

  const third = gate.run(oldError, (value) => shown.push(value), (error) => shown.push(error.message))
  gate.invalidate()
  rejectOld(new Error('old failure'))
  await third
  assert.deepEqual(shown, ['new selection'])
})
