import test from 'node:test';
import assert from 'node:assert/strict';
import { createDemoRun, advanceDemoRun, requestDemoCancellation, stopDemoRun, createLabSession } from '../../design/phase1/refined/lab-state.mjs';

const config = () => ({ events: 30000, fraudPercent: 5, seed: 42, calibration: false });

test('запуск сохраняет собственную конфигурацию и сначала ожидает очередь', () => {
  const input = config();
  const run = createDemoRun(input);
  input.seed = 43;
  assert.equal(run.status, 'queued');
  assert.equal(run.config.seed, 42);
  assert.deepEqual(run.config.split, [60, 20, 20]);
  assert.equal(run.modelStatus, 'unverified');
});

test('отдельная калибровка получает 10% до отложенного test', () => {
  const run = createDemoRun({ ...config(), calibration: true });
  assert.deepEqual(run.config.split, [50, 20, 10, 20]);
});

test('запуск отклоняет неполную или недопустимую конфигурацию', () => {
  for (const invalid of [
    { ...config(), events: 0 },
    { ...config(), events: 30000.5 },
    { ...config(), fraudPercent: 0 },
    { ...config(), fraudPercent: 100 },
    { ...config(), seed: -1 },
    { ...config(), seed: '' },
  ]) assert.throws(() => createDemoRun(invalid), /конфигурац/i);
});

test('очередь, подготовка, обучение и оценка предшествуют результату без активации модели', () => {
  let run = createDemoRun(config());
  for (const stage of ['preparing', 'training', 'evaluating']) {
    run = advanceDemoRun(run);
    assert.equal(run.status, 'running');
    assert.equal(run.stage, stage);
    assert.equal(run.hasResults, false);
  }
  run = advanceDemoRun(run);
  assert.equal(run.status, 'completed');
  assert.equal(run.hasResults, true);
  assert.equal(run.modelStatus, 'unverified');
});

test('запрос отмены в очереди или работе ждёт подтверждения и не выдаёт результат', () => {
  for (const initial of [createDemoRun(config()), advanceDemoRun(createDemoRun(config()))]) {
    const requested = requestDemoCancellation(initial);
    assert.equal(requested.status, 'cancel_requested');
    assert.equal(requested.hasResults, false);
    const cancelled = advanceDemoRun(requested);
    assert.equal(cancelled.status, 'cancelled');
    assert.equal(cancelled.hasResults, false);
    assert.equal(advanceDemoRun(cancelled).status, 'cancelled');
  }
});

test('ошибка и прерывание остаются разными неуспешными исходами', () => {
  for (const reason of ['failed', 'interrupted']) {
    const stopped = stopDemoRun(advanceDemoRun(createDemoRun(config())), reason);
    assert.equal(stopped.status, reason);
    assert.equal(stopped.hasResults, false);
    assert.equal(advanceDemoRun(stopped).status, reason);
    assert.equal(requestDemoCancellation(stopped).status, reason);
  }
});

test('завершённый результат не меняется от поздней отмены или ошибки', () => {
  let run = createDemoRun(config());
  for (let stage = 0; stage < 4; stage++) run = advanceDemoRun(run);
  assert.deepEqual(requestDemoCancellation(run), run);
  assert.deepEqual(stopDemoRun(run, 'failed'), run);
  assert.deepEqual(advanceDemoRun(run), run);
});

function controlledClock() {
  const pending = new Set();
  return {
    schedule(callback) { pending.add(callback); return callback; },
    cancel(handle) { pending.delete(handle); },
    advance() {
      const callback = pending.values().next().value;
      if (callback) { pending.delete(callback); callback(); }
    },
  };
}

test('смена роли сохраняет запуск и черновик, а демо продолжает этапы без открытого экрана', () => {
  const clock = controlledClock();
  const session = createLabSession(config(), clock);
  const disconnect = session.subscribe(() => {});
  session.updateDraft({ ...config(), events: 3000, seed: 43, calibration: true });
  session.start();
  clock.advance();
  disconnect();
  clock.advance();

  let returned = session.getSnapshot();
  assert.equal(returned.runs[0]?.id, 'EXP-025');
  assert.equal(returned.runs[0]?.stage, 'training');
  assert.equal(returned.runs[0]?.hasResults, false);
  assert.equal(returned.draft.seed, 43);
  assert.equal(returned.draft.calibration, true);
  const disconnectAgain = session.subscribe(state => { returned = state; });
  clock.advance();
  assert.equal(returned.runs[0].stage, 'evaluating');
  clock.advance();
  assert.equal(returned.runs[0].status, 'completed');
  assert.equal(session.start().id, 'EXP-026');
  session.requestCancellation();
  clock.advance();
  disconnectAgain();
});
