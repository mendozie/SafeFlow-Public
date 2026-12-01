import test from 'node:test';
import assert from 'node:assert/strict';
import { summarizeSeries } from '../../design/phase1/components/src/api/series-analysis.ts';

const metric = (fraud, recall, fp) => ({ fraud_rows: fraud, recall, confusion_matrix: [[100 - fp, fp], [fraud * (1 - recall), fraud * recall]] });
const run = (id, value, seed, state, metrics) => ({ id, state, config: { seed, fraud_ratio: value, series_id: 'series-1', series_plan: { parameter: 'fraud_ratio', values: ['0.01', '0.05'], seeds: [42, 43] } }, metrics });

test('saved series summarizes completed repeats without treating unavailable recall as zero', () => {
  const runs = [
    run('a', '0.01', 42, 'succeeded', { rules: metric(0, 0, 1) }),
    run('b', '0.01', 43, 'succeeded', { rules: metric(5, 0.6, 2) }),
    run('c', '0.05', 42, 'succeeded', { rules: metric(10, 0.8, 3) }),
    run('d', '0.05', 43, 'running', {}),
  ];
  const result = summarizeSeries(runs, 'series-1');
  assert.equal(result.groups[0].completed, 2);
  assert.equal(result.groups[0].planned, 2);
  assert.deepEqual(result.groups[0].recallRange, [0.6, 0.6]);
  assert.deepEqual(result.groups[0].falseAlertsRange, [1, 2]);
  assert.equal(result.groups[1].completed, 1);
  assert.equal(result.complete, false);
  assert.deepEqual(result.groups[1].recallRange, [0.8, 0.8]);
});

test('runs from another saved series do not enter this series', () => {
  const other = { ...run('z', '0.01', 42, 'succeeded', { rules: metric(5, 1, 50) }), config: { ...run('z', '0.01', 42, 'succeeded', {}).config, series_id: 'series-2' } };
  const result = summarizeSeries([run('a', '0.01', 42, 'succeeded', { rules: metric(5, 0.6, 2) }), other], 'series-1');
  assert.deepEqual(result.groups[0].falseAlertsRange, [2, 2]);
});
