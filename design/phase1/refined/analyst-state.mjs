const demoCases = [
  { id: 'SF-1048', recipient: 'Анна Морозова', initials: 'АМ', amountMinor: 1250000, time: '14:32', score: 0.82, risk: 'Повышенный', riskKind: 'danger', payment: 'awaiting_confirmation', paymentLabel: 'Ждёт подтверждения', paymentDetail: '12 500 ₽ в резерве. Получателю ещё не зачислены.', policy: 'Запросить подтверждение', policyAction: 'confirmation', analystStatus: 'new', conclusion: null },
  { id: 'SF-1047', recipient: 'Иван Кузнецов', initials: 'ИК', amountMinor: 4800000, time: '10:38', score: 0.68, risk: 'Средний', riskKind: 'warning', payment: 'cooling', paymentLabel: 'Период охлаждения', paymentDetail: '48 000 ₽ в резерве. Ожидание ещё не завершено.', policy: 'Обязательное ожидание', policyAction: 'cooling', analystStatus: 'new', conclusion: null },
  { id: 'SF-1046', recipient: 'Елена Соколова', initials: 'ЕС', amountMinor: 399000, time: '10:31', score: 0.14, risk: 'Низкий', riskKind: 'neutral', payment: 'executed', paymentLabel: 'Исполнен', paymentDetail: '3 990 ₽ зачислены получателю.', policy: 'Разрешить перевод', policyAction: 'allow', analystStatus: 'reviewed', conclusion: { verdict: 'legitimate', note: 'Операция соответствует предыдущим переводам в учебном сценарии.' } },
  { id: 'SF-1045', recipient: 'Дмитрий Беляев', initials: 'ДБ', amountMinor: 2500000, time: '10:24', score: 0.73, risk: 'Повышенный', riskKind: 'danger', payment: 'awaiting_confirmation', paymentLabel: 'Ждёт подтверждения', paymentDetail: '25 000 ₽ в резерве. Получателю ещё не зачислены.', policy: 'Запросить подтверждение', policyAction: 'confirmation', analystStatus: 'new', conclusion: null },
  { id: 'SF-1044', recipient: 'Наталья Кравцова', initials: 'НК', amountMinor: 10000000, time: '10:19', score: 0.91, risk: 'Повышенный', riskKind: 'danger', payment: 'declined', paymentLabel: 'Отклонён', paymentDetail: 'Средства не списаны. Резерв освобождён.', policy: 'Отказать в переводе', policyAction: 'decline', analystStatus: 'new', conclusion: null },
  { id: 'SF-1043', recipient: 'Алексей Лебедев', initials: 'АЛ', amountMinor: 725000, time: '10:12', score: 0.22, risk: 'Низкий', riskKind: 'neutral', payment: 'executed', paymentLabel: 'Исполнен', paymentDetail: '7 250 ₽ зачислены получателю.', policy: 'Разрешить перевод', policyAction: 'allow', analystStatus: 'new', conclusion: null },
];

export const verdictLabels = Object.freeze({
  suspicious: 'Подозрительная',
  legitimate: 'Допустимая',
  needs_data: 'Недостаточно данных',
});

/** Local presentation state only. It does not make banking decisions or call a backend. */
export function createAnalystReview() {
  const cases = structuredClone(demoCases);
  for (const item of cases) item.history = item.conclusion ? [structuredClone(item.conclusion)] : [];
  const state = { cases, selectedId: cases[0].id, view: 'queue', query: '', filter: 'all', queueScroll: 0, drafts: {} };
  for (const item of cases) state.drafts[item.id] = structuredClone(item.conclusion ?? { verdict: '', note: '' });
  const getCase = id => cases.find(item => item.id === id);
  return {
    getState: () => structuredClone(state),
    getQueue: () => structuredClone(cases.filter(item => {
      const query = state.query.trim().toLocaleLowerCase('ru');
      return (state.filter === 'all' || item.analystStatus === state.filter)
        && `${item.id} ${item.recipient}`.toLocaleLowerCase('ru').includes(query);
    })),
    setQuery(query) { state.query = String(query); },
    setFilter(filter) { state.filter = filter; },
    returnToQueue() { state.view = 'queue'; },
    openCase(id, { scrollTop = state.queueScroll } = {}) {
      if (!getCase(id)) return false;
      state.selectedId = id;
      state.view = 'detail';
      state.queueScroll = Math.max(0, Number(scrollTop) || 0);
      return true;
    },
    updateDraft(id, changes) {
      if (!getCase(id)) return false;
      for (const field of ['verdict', 'note']) {
        if (field in changes) state.drafts[id][field] = String(changes[field]);
      }
      return true;
    },
    saveConclusion(id) {
      const item = getCase(id);
      if (!item) return { ok: false, error: 'Операция не найдена.' };
      const draft = state.drafts[id];
      if (!Object.hasOwn(verdictLabels, draft.verdict)) return { ok: false, error: 'Выберите заключение.' };
      if (!draft.note.trim()) return { ok: false, error: 'Добавьте основание заключения.' };
      if (draft.note.length > 1500) return { ok: false, error: 'Сократите основание до 1500 символов.' };
      item.conclusion = { verdict: draft.verdict, note: draft.note.trim() };
      item.history.push(structuredClone(item.conclusion));
      state.drafts[id] = structuredClone(item.conclusion);
      item.analystStatus = 'reviewed';
      return { ok: true };
    },
  };
}
