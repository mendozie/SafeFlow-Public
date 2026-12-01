export function summarizeAtThreshold(labels, scores, threshold) {
  validateEvaluation(labels, scores);
  if (!Number.isFinite(threshold) || threshold < 0 || threshold > 1) throw new Error('Недопустимый порог.');
  const counts = { tp: 0, fp: 0, fn: 0, tn: 0 };
  labels.forEach((label, index) => {
    const predicted = scores[index] >= threshold;
    counts[label === 1 ? (predicted ? 'tp' : 'fn') : (predicted ? 'fp' : 'tn')]++;
  });
  return { ...counts, total: labels.length, positives: counts.tp + counts.fn, negatives: counts.fp + counts.tn,
    predictedPositive: counts.tp + counts.fp, precision: counts.tp / (counts.tp + counts.fp) || 0, recall: counts.tp / (counts.tp + counts.fn) || 0 };
}

function validateEvaluation(labels, scores) {
  if (!Array.isArray(labels) || !Array.isArray(scores) || !labels.length || labels.length !== scores.length
    || labels.some(label => label !== 0 && label !== 1)
    || scores.some(score => !Number.isFinite(score) || score < 0 || score > 1)) throw new Error('Несопоставимые данные оценки.');
}

export function averagePrecision(labels, scores) {
  let previousRecall = 0;
  return precisionRecallPoints(labels, scores).reduce((sum, point) => {
    const contribution = (point.recall - previousRecall) * point.precision;
    previousRecall = point.recall;
    return sum + contribution;
  }, 0);
}

export function precisionRecallPoints(labels, scores) {
  validateEvaluation(labels, scores);
  return [...new Set(scores)].sort((a, b) => b - a).map(threshold => ({ threshold, ...summarizeAtThreshold(labels, scores, threshold) }));
}

export function compareDetectors(evaluation, { selectedIds = Object.keys(evaluation.scores), thresholds = {} } = {}) {
  return [...new Set(selectedIds)].map(id => {
    if (!Object.hasOwn(evaluation.scores, id)) throw new Error('Неизвестный детектор.');
    const threshold = thresholds[id] ?? .5;
    return { id, threshold, ...summarizeAtThreshold(evaluation.labels, evaluation.scores[id], threshold),
      ap: averagePrecision(evaluation.labels, evaluation.scores[id]), points: precisionRecallPoints(evaluation.labels, evaluation.scores[id]) };
  });
}

export const DEMO_DETECTORS = Object.freeze([
  { id: 'rules', name: 'Правила', description: 'Набор условий', color: '#26775B', tint: '#EDF6EE', short: 'Rules' },
  { id: 'ml', name: 'ML', description: 'Оценка модели', color: '#4569CF', tint: '#EEF2FC', short: 'ML' },
  { id: 'hybrid', name: 'Гибрид', description: 'Правила и ML', color: '#C56A4D', tint: '#FBF0E9', short: 'Hybrid' },
]);

export function createDemonstrationEvaluation() {
  // Assigned teaching scores, not trained or inferred model outputs.
  // Each [score, count] band is explicit so the example is reproducible.
  const bands = {
    rules: { positive: [[.94, 22], [.78, 25], [.60, 20], [.43, 13], [.26, 12], [.12, 8]], negative: [[.92, 4], [.75, 10], [.57, 18], [.40, 80], [.24, 188], [.08, 600]] },
    ml: { positive: [[.96, 28], [.82, 29], [.65, 23], [.46, 12], [.29, 6], [.10, 2]], negative: [[.95, 3], [.80, 6], [.61, 20], [.44, 41], [.27, 130], [.06, 700]] },
    hybrid: { positive: [[.97, 30], [.85, 26], [.66, 18], [.48, 14], [.30, 7], [.13, 5]], negative: [[.93, 2], [.79, 3], [.59, 12], [.41, 53], [.25, 180], [.07, 650]] },
  };
  const expand = entries => entries.flatMap(([score, count]) => Array(count).fill(score));
  return {
    id: 'LAB-DEMO-001', title: 'Учебный пример · заданные scores',
    labels: [...Array(100).fill(1), ...Array(900).fill(0)],
    scores: Object.fromEntries(Object.entries(bands).map(([id, parts]) => [id, [...expand(parts.positive), ...expand(parts.negative)]])),
  };
}
