import test from 'node:test'
import assert from 'node:assert/strict'
import { buildLabReport } from '../../design/phase1/components/src/api/lab-report.ts'

test('downloadable report preserves the displayed pair, filters, measured chart sources and limits', () => {
  const comparison = {
    left: { run_id: 'run-a', config: { seed: 42 }, attempts: 10, fraud_attempts: 2, amount_minor_total: 1000, days: { '2026-09-01': 10 }, amount_buckets: [{ min_minor: 0, max_minor: null, count: 10 }], metrics: { rules: { alerts: 3, counts: { fp: 1, fn: 0 } } } },
    right: { run_id: 'run-b', config: { seed: 43 }, attempts: 12, fraud_attempts: 3, amount_minor_total: 1500, days: { '2026-09-01': 12 }, amount_buckets: [{ min_minor: 0, max_minor: null, count: 12 }], metrics: { rules: { alerts: 4, counts: { fp: 2, fn: 1 } } } },
    paired_events: false, warnings: ['different_seed'], filters: { scenario: 'ato' },
  }
  const report = buildLabReport({
    generatedAt: '2026-09-27T10:00:00.000Z', comparison,
    passport: { manifest: { events_sha256: 'abc' }, warnings: ['passport_validation_problems'] },
    filters: { scenario: 'ato' },
    eventPage: { selected: 7, offset: 0, limit: 50, rows: [{ event: { event_id: 'event-1' } }] },
    selectedEvent: { event: { event_id: 'event-1' } },
    pairedEvent: { event: { event_id: 'event-2' } },
    episode: { episode_id: 'episode-1' },
    sandbox: { warnings: ['hypothetical_not_bank_activation'] },
    sandboxDirty: true,
    queue: null, graph: null,
  })
  assert.equal(report.version, 'lab.analysis.report.v1')
  assert.deepEqual(report.run_ids, ['run-a', 'run-b'])
  assert.deepEqual(report.filters, { scenario: 'ato' })
  assert.deepEqual(report.chart_sources.time.left, { '2026-09-01': 10 })
  assert.equal(report.chart_sources.amount.right[0].count, 12)
  assert.equal(report.measured_differences.alerts, 1)
  assert.equal(report.measured_differences.false_alerts, 1)
  assert.equal(report.selection.event_id, 'event-1')
  assert.equal(report.selection.paired_event_id, 'event-2')
  assert.equal(report.selection.episode_id, 'episode-1')
  assert.equal(report.event_page.selected, 7)
  assert.equal(report.event_page.included_rows, 1)
  assert.ok(report.limitations.includes('not_paired_events'))
  assert.ok(report.limitations.includes('passport_validation_problems'))
  assert.ok(report.limitations.includes('hypothetical_not_bank_activation'))
  assert.ok(report.limitations.includes('sandbox_parameters_changed_since_result'))
  assert.equal(report.conclusions, undefined)
})
