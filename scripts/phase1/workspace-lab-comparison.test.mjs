import test from 'node:test';
import assert from 'node:assert/strict';
import { summarizeAtThreshold, averagePrecision, precisionRecallPoints, compareDetectors, createDemonstrationEvaluation } from '../../design/phase1/workspace/lab-comparison.mjs';

test('порог 0,5 даёт согласованные TP/FP/FN/TN, precision и recall', () => {
  const result = summarizeAtThreshold([1, 0, 1, 0], [.9, .8, .4, .2], .5);
  assert.equal(result.tp, 1);
  assert.equal(result.fp, 1);
  assert.equal(result.fn, 1);
  assert.equal(result.tn, 1);
  assert.equal(result.precision, .5);
  assert.equal(result.recall, .5);
});

test('порог выше всех scores явно даёт нулевую выдачу, precision 0 и recall 0', () => {
  const result = summarizeAtThreshold([1, 0, 1, 0], [.9, .8, .4, .2], 1);
  assert.equal(result.predictedPositive, 0);
  assert.equal(result.precision, 0);
  assert.equal(result.recall, 0);
  assert.equal(result.fn, 2);
});

test('несопоставимые массивы, некорректные метки и scores отклоняются', () => {
  for (const args of [ [[1, 0], [.5], .5], [[2], [.5], .5], [[1], [NaN], .5], [[1], [1.1], .5], [[1], [.5], -1] ]) {
    assert.throws(() => summarizeAtThreshold(...args), /данные|порог/i);
  }
});

test('AP использует прирост recall и группирует одинаковые scores, без трапеций', () => {
  // При 0,9: P=1, R=1/2. При 0,8: P=2/3, R=1. AP=1/2+1/2*2/3=5/6.
  const ap = averagePrecision([1, 1, 0, 0], [.9, .8, .8, .1]);
  assert.ok(Math.abs(ap - 5 / 6) < 1e-12);
});

test('сравнение использует выбранные детекторы и собственный порог каждого', () => {
  const evaluation = { labels: [1, 0, 1, 0], scores: { rules: [.9, .8, .4, .2], ml: [.9, .3, .8, .2] } };
  const compared = compareDetectors(evaluation, { selectedIds: ['ml'], thresholds: { ml: .85, rules: .5 } });
  assert.equal(compared.length, 1);
  assert.equal(compared[0].id, 'ml');
  assert.equal(compared[0].threshold, .85);
  assert.equal(compared[0].tp, 1);
  assert.equal(compared[0].fn, 1);
  assert.equal(compared[0].ap, 1);
});

test('учебная выборка содержит 100 fraud из 1000 и объявленные исходы порога 0,5', () => {
  const evaluation = createDemonstrationEvaluation();
  assert.equal(evaluation.labels.length, 1000);
  assert.equal(evaluation.labels.filter(label => label === 1).length, 100);
  const compared = compareDetectors(evaluation);
  assert.deepEqual(compared.map(result => [result.id, result.tp, result.fp, result.fn, result.tn]), [
    ['rules', 67, 32, 33, 868], ['ml', 80, 29, 20, 871], ['hybrid', 74, 17, 26, 883],
  ]);
});

test('одинаковые scores дают одну PR-точку, а снижение порога меняет только выбранный подход', () => {
  const points = precisionRecallPoints([1, 1, 0, 0], [.9, .8, .8, .1]);
  assert.deepEqual(points.map(point => [point.threshold, point.tp, point.fp]), [[.9, 1, 0], [.8, 2, 1], [.1, 2, 2]]);
  const evaluation = createDemonstrationEvaluation();
  const changed = compareDetectors(evaluation, { thresholds: { ml: .3 } });
  assert.deepEqual(changed.map(result => [result.id, result.tp, result.fp]), [['rules', 67, 32], ['ml', 92, 70], ['hybrid', 74, 17]]);
});
