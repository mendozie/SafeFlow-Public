// Demonstration state only. No bank service or persistence is connected.
export function createTransfer({total = 18450000, reserved = 1220000} = {}) {
  if (!Number.isSafeInteger(total) || !Number.isSafeInteger(reserved) || total < 0 || reserved < 0 || reserved > total) {
    throw new RangeError('Invalid opening balance or reserve');
  }
  const state = {stage: 'details', amount: '12500', note: '', confirmed: false, error: '', total, reserved};
  function settle() {
    state.total -= state.minor;
    state.reserved -= state.minor;
    state.stage = 'settled';
  }
  return {
    get snapshot() {return {...state, available: state.total - state.reserved};},
    next(amount, note = '') {
      if (state.stage !== 'details') return;
      const clean = amount.replace(/\s/g, '');
      const [whole, fraction = ''] = clean.split(/[.,]/);
      const minor = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
      Object.assign(state, {amount, note, error: ''});
      if (!/^\d+(?:[.,]\d{1,2})?$/.test(clean) || !Number.isSafeInteger(minor) || minor <= 0) {
        state.error = 'Введите сумму больше нуля, не более двух знаков после запятой.';
      } else if (minor > state.total - state.reserved) {
        state.error = 'На счёте недостаточно доступных средств.';
      } else {
        Object.assign(state, {minor, stage: 'review'});
      }
    },
    check(result = 'confirmation') {
      if (state.stage !== 'review') return;
      if (!['allow', 'confirmation', 'cooling', 'declined', 'error'].includes(result)) throw new RangeError('Unknown screening result');
      state.reserved += state.minor;
      state.stage = result;
      if (result === 'allow') settle();
      if (result === 'declined') state.reserved -= state.minor;
    },
    confirm() {
      if (state.stage === 'cooling') state.confirmed = true;
      if (state.stage === 'confirmation') settle();
    },
    cancel() {
      if (!['confirmation', 'cooling'].includes(state.stage)) return;
      state.reserved -= state.minor;
      state.stage = 'cancelled';
    },
    recover() {if (state.stage === 'error') state.stage = 'confirmation';},
    advanceTime() {
      if (state.stage !== 'cooling') return;
      if (state.confirmed) settle();
      else state.stage = 'confirmation';
    },
    edit() {if (state.stage === 'review') state.stage = 'details';},
  };
}
