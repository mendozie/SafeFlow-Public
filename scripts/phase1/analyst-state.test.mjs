import test from 'node:test';
import assert from 'node:assert/strict';
import { createAnalystReview } from '../../design/phase1/refined/analyst-state.mjs';

test('saving an analyst conclusion leaves the payment and original detector result unchanged', () => {
  const review = createAnalystReview();
  review.updateDraft('SF-1048', { verdict: 'legitimate', note: 'Получатель подтверждён в учебном сценарии.' });
  assert.equal(review.saveConclusion('SF-1048').ok, true);
  const saved = review.getState().cases.find(item => item.id === 'SF-1048');
  assert.deepEqual(saved.conclusion, { verdict: 'legitimate', note: 'Получатель подтверждён в учебном сценарии.' });
  assert.equal(saved.analystStatus, 'reviewed');
  assert.equal(saved.payment, 'awaiting_confirmation');
  assert.equal(saved.score, 0.82);
  assert.equal(saved.policyAction, 'confirmation');
});

test('revising a conclusion retains earlier reasoning in the case journal', () => {
  const review = createAnalystReview();
  review.updateDraft('SF-1048', { verdict: 'needs_data', note: 'Нужно уточнить получателя.' });
  review.saveConclusion('SF-1048');
  review.updateDraft('SF-1048', { verdict: 'legitimate', note: 'Получатель подтверждён.' });
  review.saveConclusion('SF-1048');
  const item = review.getState().cases[0];
  assert.deepEqual(item.history, [
    { verdict: 'needs_data', note: 'Нужно уточнить получателя.' },
    { verdict: 'legitimate', note: 'Получатель подтверждён.' },
  ]);
  assert.equal(item.conclusion.note, 'Получатель подтверждён.');
  assert.equal(item.score, 0.82);
});

test('incomplete or unsupported conclusions cannot replace a case result', () => {
  for (const draft of [
    { verdict: '', note: 'Причина есть, решение не выбрано.' },
    { verdict: 'suspicious', note: '   ' },
    { verdict: 'allow_payment', note: 'Платёжное действие не является заключением.' },
    { verdict: 'needs_data', note: 'а'.repeat(1501) },
  ]) {
    const review = createAnalystReview();
    review.updateDraft('SF-1048', draft);
    assert.equal(review.saveConclusion('SF-1048').ok, false);
    assert.equal(review.getState().cases[0].conclusion, null);
    assert.equal(review.getState().cases[0].analystStatus, 'new');
  }
});

test('returning to the queue preserves search, review filter and previous scroll position', () => {
  const review = createAnalystReview();
  review.setFilter('new');
  review.setQuery('Кузнецов');
  review.openCase('SF-1047', { scrollTop: 280 });
  review.returnToQueue();
  const returned = review.getState();
  assert.equal(returned.view, 'queue');
  assert.equal(returned.query, 'Кузнецов');
  assert.equal(returned.filter, 'new');
  assert.equal(returned.queueScroll, 280);
  assert.equal(returned.selectedId, 'SF-1047');
});

test('queue search and review filter combine without changing case data', () => {
  const review = createAnalystReview();
  review.setQuery('  СОКОЛОВА  ');
  assert.deepEqual(review.getQueue().map(item => item.id), ['SF-1046']);
  review.setFilter('new');
  assert.deepEqual(review.getQueue(), []);
  review.setQuery('SF-1048');
  assert.deepEqual(review.getQueue().map(item => item.id), ['SF-1048']);
  review.setFilter('reviewed');
  assert.deepEqual(review.getQueue(), []);
  assert.equal(review.getState().cases.length, 6);
});

test('switching cases retains each unsaved conclusion separately', () => {
  const review = createAnalystReview();
  review.openCase('SF-1048');
  review.updateDraft('SF-1048', { verdict: 'needs_data', note: 'Уточнить устройство отправителя.' });
  review.openCase('SF-1047');
  assert.equal(review.getState().selectedId, 'SF-1047');
  assert.deepEqual(review.getState().drafts['SF-1047'], { verdict: '', note: '' });
  review.updateDraft('SF-1047', { note: 'Проверить историю переводов.' });
  review.openCase('SF-1048');
  assert.equal(review.getState().view, 'detail');
  assert.deepEqual(review.getState().drafts['SF-1048'], { verdict: 'needs_data', note: 'Уточнить устройство отправителя.' });
  assert.equal(review.getState().drafts['SF-1047'].note, 'Проверить историю переводов.');
  assert.equal(review.getState().cases[0].conclusion, null);
});
