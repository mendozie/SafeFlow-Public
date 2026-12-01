import test from 'node:test';
import assert from 'node:assert/strict';
import { analysisQuery, nextComparisonSelection } from '../../design/phase1/components/src/api/lab-analysis-query.ts';

test('one filter set drives charts, page one, and CSV with inclusive day bounds', () => {
  const filters = { from: '2026-09-01', to: '2026-09-02', amountMinRub: '100', amountMaxRub: '200', scenario: 'ato', decision: 'flagged' };
  const query = analysisQuery(filters);
  assert.deepEqual([...query.entries()], [
    ['from', '2026-09-01T00:00:00.000Z'], ['to', '2026-09-02T23:59:59.999999Z'],
    ['amount_min_minor', '10000'], ['amount_max_minor', '20000'],
    ['scenario', 'ato'], ['decision', 'flagged'],
  ]);
  assert.equal(query.toString(), analysisQuery(filters).toString());
});

test('invalid money and reversed ranges fail before a request', () => {
  assert.throws(() => analysisQuery({ amountMinRub: '-1' }), /сумм/i);
  assert.throws(() => analysisQuery({ amountMinRub: '3', amountMaxRub: '2' }), /сумм/i);
  assert.throws(() => analysisQuery({ from: '2026-09-03', to: '2026-09-02' }), /дат/i);
});

test('switching either run clears a stale comparison while keeping filters', () => {
  assert.deepEqual(nextComparisonSelection({ left: 'a', right: 'b', filters: { scenario: 'ato' } }, 'left', 'c'), {
    left: 'c', right: 'b', filters: { scenario: 'ato' }, revision: 1,
  });
});
