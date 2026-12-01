export function createDemoRun(config) {
  if (!config || ![3000, 30000].includes(config.events)
    || !Number.isInteger(config.fraudPercent) || config.fraudPercent < 1 || config.fraudPercent > 20
    || !Number.isInteger(config.seed) || config.seed < 0 || config.seed > 2147483647) {
    throw new Error('Проверьте конфигурацию: объём, долю fraud и целочисленный seed.');
  }
  return {
    config: { ...config, split: config.calibration ? [50, 20, 10, 20] : [60, 20, 20] },
    status: 'queued',
    stage: 'queued',
    modelStatus: 'unverified',
    hasResults: false,
  };
}

export function advanceDemoRun(run) {
  if (run.status === 'cancel_requested') return { ...run, status: 'cancelled', stage: 'cancelled' };
  if (run.status === 'queued') return { ...run, status: 'running', stage: 'preparing' };
  if (run.status === 'running') {
    const next = { preparing: 'training', training: 'evaluating', evaluating: 'completed' }[run.stage];
    if (next === 'completed') return { ...run, status: 'completed', stage: next, hasResults: true };
    if (next) return { ...run, stage: next };
  }
  return run;
}

export function requestDemoCancellation(run) {
  if (['queued', 'running'].includes(run.status)) return { ...run, status: 'cancel_requested' };
  return run;
}

export function stopDemoRun(run, reason) {
  if (['queued', 'running', 'cancel_requested'].includes(run.status) && ['failed', 'interrupted'].includes(reason)) {
    return { ...run, status: reason, stage: reason, hasResults: false };
  }
  return run;
}

export function createLabSession(initialConfig, { schedule = setTimeout, cancel = clearTimeout } = {}) {
  let draft = { ...initialConfig };
  let outcome = 'completed';
  let runs = [];
  let sequence = 25;
  let timer;
  const subscribers = new Set();
  const snapshot = () => structuredClone({ draft, outcome, runs, sequence });
  const isActive = () => runs[0] && ['queued', 'running', 'cancel_requested'].includes(runs[0].status);
  const notify = (kind) => subscribers.forEach(callback => callback(snapshot(), kind));

  function scheduleNext() {
    cancel(timer);
    if (!isActive()) return;
    timer = schedule(() => {
      const run = runs[0];
      runs[0] = run.status === 'running' && run.stage === 'preparing' && run.outcome !== 'completed'
        ? stopDemoRun(run, run.outcome) : advanceDemoRun(run);
      notify('run');
      scheduleNext();
    }, runs[0].status === 'cancel_requested' ? 1100 : 2200);
  }

  return {
    getSnapshot: snapshot,
    updateDraft(config, nextOutcome = outcome) {
      draft = { ...config };
      outcome = ['completed', 'failed', 'interrupted'].includes(nextOutcome) ? nextOutcome : 'completed';
      notify('draft');
    },
    start(config = draft, desiredOutcome = outcome) {
      if (isActive()) throw new Error('Завершите или отмените текущий демонстрационный запуск.');
      const created = createDemoRun(config);
      draft = { ...config };
      outcome = ['completed', 'failed', 'interrupted'].includes(desiredOutcome) ? desiredOutcome : 'completed';
      const run = { ...created, id: `EXP-${String(sequence++).padStart(3, '0')}`, outcome };
      runs.unshift(run);
      notify('run');
      scheduleNext();
      return structuredClone(run);
    },
    requestCancellation() {
      if (!runs[0]) return;
      runs[0] = requestDemoCancellation(runs[0]);
      notify('run');
      scheduleNext();
    },
    subscribe(callback) {
      subscribers.add(callback);
      // The demo belongs to the browser tab; leaving this role only detaches its view.
      return () => subscribers.delete(callback);
    },
  };
}
