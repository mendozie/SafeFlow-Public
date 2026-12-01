import test from 'node:test'
import assert from 'node:assert/strict'
import { saveCaseRevision } from '../../design/phase1/components/src/api/case-revision.ts'

const draft = { conclusion: 'fraud', note: 'reviewed' }
const changeId = '00000000-0000-4000-8000-000000000009'

test('lost response is confirmed only by the same server change id', async () => {
  const sends = []
  const result = await saveCaseRevision(
    async body => { sends.push(body); throw new TypeError('response lost') },
    async () => ({ ...draft, revision: 1, last_change_id: changeId }),
    draft, null, changeId
  )
  assert.equal(result.status, 'saved')
  assert.deepEqual(sends[0], { ...draft, expected_revision: null, change_id: changeId })
})

test('another editor with identical text is not mistaken for this save', async () => {
  const result = await saveCaseRevision(
    async () => { throw new TypeError('response lost') },
    async () => ({ ...draft, revision: 1, last_change_id: 'another-id' }),
    draft, null, changeId
  )
  assert.equal(result.status, 'conflict')
})

test('when neither response nor readback arrives the result remains unknown', async () => {
  const result = await saveCaseRevision(
    async () => { throw new TypeError('response lost') },
    async () => { throw new TypeError('offline') },
    draft, null, changeId
  )
  assert.equal(result.status, 'unknown')
})
