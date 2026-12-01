import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as presentation from '../../design/phase1/components/src/api/assessment-presentation.ts'
import { applyWarningAction } from '../../design/phase1/components/src/api/transfer-warning.ts'
import * as featureHelp from '../../design/phase1/components/src/api/b179-feature-help.ts'
const { assessmentPresentation, qualityLabel } = presentation

test('an expired warning returns the authoritative payment without sending a money command', async () => {
  const expired = { id: 'p', state: 'expired', allowed_actions: [] }
  const requests = []
  const result = await applyWarningAction('p', 'confirm', async (url, body) => {
    requests.push([url, body])
    return expired
  })
  assert.deepEqual(result, expired)
  assert.deepEqual(requests, [['/api/transfers/p/warning/', {version:'transfer-warning.v1', event:'confirm_clicked'}]])
})

test('feature search accepts the available-amount wording shown in its own help', () => {
  assert.deepEqual(featureHelp.findB179Features('доступная сумма').map(field => field.name), ['available_minor'])
  assert.deepEqual(featureHelp.findB179Features('доступная перед переводом').map(field => field.name), ['available_minor'])
})

test('transfer footer preserves its ordinary draft, confirmation, cooling, error and terminal actions', () => {
  const ordinary = {
    uncertain: false,
    requiresConfirmation: true,
    terminal: false,
    allowedActions: ['confirm', 'cancel']
  }
  assert.deepEqual(
    presentation.clientTransferActions({ ...ordinary, stage: 'confirmation' }),
    {
      submit: false,
      confirm: true,
      confirmIntent: false,
      cancel: true,
      recover: false,
      terminal: false
    }
  )
  assert.equal(
    presentation.clientTransferActions({ ...ordinary, stage: 'cooling' })
      .confirmIntent,
    true
  )
  assert.equal(
    presentation.clientTransferActions({
      ...ordinary,
      stage: 'cooling',
      requiresConfirmation: false
    }).confirmIntent,
    false
  )
  assert.equal(
    presentation.clientTransferActions({ ...ordinary, stage: 'error' }).recover,
    true
  )
  assert.equal(
    presentation.clientTransferActions({ ...ordinary, stage: 'error' }).cancel,
    true
  )
  assert.equal(
    presentation.clientTransferActions({
      ...ordinary,
      stage: 'details',
      allowedActions: []
    }).submit,
    true
  )
  assert.equal(
    presentation.clientTransferActions({
      ...ordinary,
      stage: 'settled',
      terminal: true,
      allowedActions: []
    }).terminal,
    true
  )
})

test('an uncertain transfer footer offers only recovery despite stale actions, stage and an open cancel path', () => {
  for (const stage of [
    'error',
    'confirmation',
    'cooling',
    'details',
    'settled'
  ]) {
    assert.deepEqual(
      presentation.clientTransferActions({
        stage,
        uncertain: true,
        allowedActions: ['confirm', 'cancel'],
        requiresConfirmation: true,
        terminal: true
      }),
      {
        submit: false,
        confirm: false,
        confirmIntent: false,
        cancel: false,
        recover: true,
        terminal: false
      },
      stage
    )
  }
})

test('history and overview explanations recover only the current uncertain payment', () => {
  const context = { uncertain: true, currentPaymentId: 'payment-current' }
  const current = {
    id: 'payment-current',
    state: 'awaiting_confirmation',
    allowed_actions: ['confirm', 'cancel']
  }
  const other = { ...current, id: 'payment-older' }
  assert.equal(
    presentation.clientAssessmentPresentation(current, context).title,
    'Уточняем статус перевода'
  )
  assert.equal(
    presentation.clientAssessmentPresentation(other, context).title,
    'Проверьте перевод'
  )
  assert.match(
    presentation.clientAssessmentPresentation(other, context).nextAction,
    /Подтвердите только свой перевод/
  )
  assert.equal(
    presentation.clientAssessmentPresentation(current, {
      uncertain: false,
      currentPaymentId: current.id
    }).title,
    'Проверьте перевод'
  )
  assert.equal(
    presentation.clientAssessmentPresentation(current, {
      uncertain: true,
      currentPaymentId: undefined
    }).title,
    'Проверьте перевод'
  )
})

test('an uncertain current operation has neutral status and money text across stale saved states', () => {
  const context = { uncertain: true, currentPaymentId: 'payment-current' }
  const stale = {
    id: 'payment-current',
    direction: 'outgoing',
    stage: 'confirmation',
    statusLabel: 'Нужно подтверждение'
  }
  for (const stage of ['confirmation', 'settled', 'cancelled']) {
    const shown = presentation.clientOperationPresentation(
      { ...stale, stage },
      context
    )
    assert.equal(shown.status, 'Статус уточняется')
    assert.equal(shown.statusKey, 'error')
    assert.equal(
      shown.moneyDetail,
      'Ответ на последний запрос не получен. Проверьте статус перевода, чтобы узнать результат операции.'
    )
    assert.doesNotMatch(
      shown.moneyDetail,
      /не списаны|списана|зачислена|резерв/
    )
  }
  const other = presentation.clientOperationPresentation(
    { ...stale, id: 'payment-older' },
    context
  )
  assert.equal(other.status, 'Нужно подтверждение')
  assert.equal(other.statusKey, 'confirmation')
  assert.equal(
    other.moneyDetail,
    'Деньги ещё не списаны. Сумма зарезервирована на время обработки.'
  )
  const recovered = presentation.clientOperationPresentation(
    { ...stale, stage: 'settled', statusLabel: 'Исполнен' },
    { ...context, uncertain: false }
  )
  assert.equal(recovered.status, 'Исполнен')
  assert.equal(recovered.moneyDetail, 'Сумма списана со счёта.')
})

test('shared version help describes the selected schema without assigning B179 to legacy12 or A27', () => {
  assert.equal(
    assessmentPresentation({
      features_version: 'features.v2',
      model_status: 'ready'
    }).version,
    'features.v2'
  )
  assert.equal(
    assessmentPresentation({
      projector_version: 'financial-events.v1',
      score: 0.2
    }).version,
    'financial-events.v1'
  )
  assert.doesNotMatch(
    featureHelp.ASSESSMENT_HELP.version.meaning,
    /B179|B0|179 вход/
  )
  assert.match(
    featureHelp.ASSESSMENT_HELP.version.meaning,
    /сохранённой версии схемы/
  )
  assert.match(featureHelp.ASSESSMENT_HELP.version.source, /features_version/)
})

test('an uncertain confirm or cancel result takes priority over the stale payment and permits only status recovery', () => {
  const stale = {
    id: 'payment-current',
    state: 'awaiting_confirmation',
    allowed_actions: ['confirm', 'cancel'],
    assessment: { reason_codes: ['model_risk'] }
  }
  const context = { uncertain: true, currentPaymentId: stale.id }
  const shown = presentation.clientAssessmentPresentation(stale, context)
  assert.equal(shown.title, 'Уточняем статус перевода')
  assert.match(shown.detail, /Результат операции пока неизвестен/)
  assert.equal(
    shown.nextAction,
    'Нажмите «Проверить статус», чтобы получить ответ банка. Не создавайте повторный перевод до уточнения результата.'
  )
  assert.deepEqual(shown.reasons, [])
  assert.doesNotMatch(shown.nextAction, /Подтвердите|отмените/)
  assert.equal(
    presentation.clientAssessmentPresentation(
      {
        id: stale.id,
        state: 'declined',
        assessment: { financial_eligible: false }
      },
      context
    ).title,
    'Уточняем статус перевода'
  )
  assert.match(
    presentation.clientAssessmentPresentation(stale).nextAction,
    /Подтвердите только свой перевод/
  )
})

test('the Russian reference covers all 179 independently read canonical projector inputs in their exact order', () => {
  const aggregate = readFileSync(
    new URL('./event_policy_projector.py', import.meta.url),
    'utf8'
  )
  const prefix = readFileSync(
    new URL('./event_prefix_v2.py', import.meta.url),
    'utf8'
  )
  const tuple = (source, name) =>
    [
      ...source
        .match(new RegExp(`\\b${name}\\s*=\\s*\\(([\\s\\S]*?)\\)`))[1]
        .matchAll(/"([^"]+)"/g)
    ].map((match) => match[1])
  const expected = [
    ...tuple(aggregate, 'BASE_FEATURES'),
    ...tuple(aggregate, 'HISTORY_FEATURES'),
    ...tuple(aggregate, 'TYPED_FEATURES'),
    ...Array.from({ length: 8 }, (_, slot) =>
      tuple(prefix, 'PAYMENT_FIELDS').map((name) => `payment_${slot}_${name}`)
    ).flat(),
    ...Array.from({ length: 4 }, (_, slot) =>
      tuple(prefix, 'INFLOW_FIELDS').map((name) => `inflow_${slot}_${name}`)
    ).flat()
  ]
  assert.equal(expected.length, 179)
  assert.deepEqual(
    featureHelp.B179_FEATURES.map((field) => field.name),
    expected
  )
  assert.deepEqual(
    ['aggregates', 'payments', 'inflows'].map(
      (group) =>
        featureHelp.B179_FEATURES.filter((field) => field.group === group)
          .length
    ),
    [27, 120, 32]
  )
  for (const [index, field] of featureHelp.B179_FEATURES.entries()) {
    assert.equal(field.index, index)
    assert.match(field.label, /[А-Яа-я]/)
    assert.ok(
      field.unit && field.meaning && field.source,
      `Complete reference for ${field.name}`
    )
  }
})

test('human values keep zero, missing data and padding distinct and invert log1p only with an explicit approximation', () => {
  const field = (name) =>
    featureHelp.B179_FEATURES.find((item) => item.name === name)
  const read = (name, values) => featureHelp.featureReading(field(name), values)
  assert.equal(read('device_changed', { device_changed: 0 }).display, 'Нет (0)')
  assert.equal(
    read('device_changed', { device_changed: null }).display,
    'Нет данных'
  )
  assert.equal(read('device_changed', {}).display, 'Не сохранено')
  assert.equal(
    read('payment_0_device_changed', {
      payment_0_present: 0,
      payment_0_device_changed: null
    }).display,
    'Пустой слот'
  )
  assert.equal(
    read('payment_0_device_missing', {
      payment_0_present: 0,
      payment_0_device_missing: 1
    }).raw,
    '1'
  )
  const money = read('payment_0_log_amount', {
    payment_0_present: 1,
    payment_0_log_amount: Math.log1p(100)
  })
  assert.equal(money.display.replace(/\s/g, ' '), '≈ 1,00 ₽')
  assert.equal(money.raw, '4.61512051684126')
  assert.equal(
    read('payment_0_log_age_seconds', {
      payment_0_present: 1,
      payment_0_log_age_seconds: Math.log1p(60)
    }).display,
    '≈ 60 с'
  )
  assert.equal(
    read('amount_to_available', { amount_to_available: null }).display,
    'Нет данных'
  )
  assert.equal(read('attempt_count_24h', { attempt_count_24h: 0 }).display, '0')
})

test('help preserves the contract differences for missing sources, older reserves, the ninth attempt and undefined ratios', () => {
  const field = (name) =>
    featureHelp.B179_FEATURES.find((item) => item.name === name)
  assert.match(
    field('unknown_inflow_24h').meaning,
    /other и None сюда не входят/
  )
  assert.match(field('inflow_0_unknown').meaning, /unknown или other/)
  assert.match(
    field('inflow_0_source_missing').meaning,
    /отсутствующем ключе или None/
  )
  assert.match(field('outstanding_reserved_minor').meaning, /старше 30 дней/)
  assert.match(field('payment_7_log_previous_gap_seconds').meaning, /девятую/)
  assert.match(
    field('payment_0_pending').meaning,
    /reserve также считается pending/
  )
  assert.match(
    field('amount_to_available').meaning,
    /нулевом или неизвестном знаменателе/
  )
  assert.match(
    field('spend_to_inflow_24h').meaning,
    /нулевых поступлениях null/
  )
})

test('a small known nonzero ratio is not presented as a known zero', () => {
  const ratio = featureHelp.B179_FEATURES.find(
    (field) => field.name === 'amount_to_available'
  )
  const reading = featureHelp.featureReading(ratio, {
    amount_to_available: 0.00000001
  })
  assert.equal(reading.display, '0,00000001 ×')
  assert.equal(reading.raw, '1e-8')
})

test('the reference search accepts a Russian label or the exact technical coordinate', () => {
  assert.equal(
    featureHelp.findB179Features('  ДАВНОСТЬ ПОСТУПЛЕНИЯ ').length,
    4
  )
  assert.deepEqual(
    featureHelp
      .findB179Features('payment_7_log_previous_gap_seconds')
      .map((field) => field.name),
    ['payment_7_log_previous_gap_seconds']
  )
  assert.equal(featureHelp.findB179Features('').length, 179)
})

test('client guidance respects unavailable actions, a confirmed pause and an insufficient-funds refusal', () => {
  const waiting = presentation.clientAssessmentPresentation({
    state: 'awaiting_confirmation',
    allowed_actions: []
  })
  assert.doesNotMatch(waiting.nextAction, /Подтвердите|отмените/)
  const paused = presentation.clientAssessmentPresentation({
    state: 'cooling_off',
    allowed_actions: ['cancel'],
    confirmed_at: '2026-10-22T12:00:00Z',
    policy: { requires_confirmation: true }
  })
  assert.match(paused.nextAction, /Дождитесь окончания паузы/)
  assert.doesNotMatch(paused.nextAction, /Подтвердите/)
  const refused = presentation.clientAssessmentPresentation({
    state: 'declined',
    allowed_actions: [],
    assessment: { financial_eligible: false, reason_codes: ['model_risk'] }
  })
  assert.equal(refused.title, 'Недостаточно средств')
  assert.deepEqual(refused.reasons, [])
  assert.doesNotMatch(refused.detail, /мошеннич|модел|скор/)
})

test('the client reads the saved reason and next permitted action without bank-internal model data', () => {
  const shown = presentation.clientAssessmentPresentation({
    state: 'awaiting_confirmation',
    allowed_actions: ['confirm', 'cancel'],
    assessment: {
      score: 0.923456,
      projector_version: 'financial-prefix179.v1',
      reason_codes: ['model_risk'],
      quality_status: 'quality_target_not_met',
      input_snapshot: { owner_id: 'private-owner' },
      input_snapshot_sha256: 'private-hash'
    }
  })
  assert.equal(shown.title, 'Проверьте перевод')
  assert.deepEqual(shown.reasons, [
    'Банк назначил дополнительную проверку параметров перевода.'
  ])
  assert.match(shown.nextAction, /Подтвердите только свой перевод/)
  assert.match(shown.nextAction, /отмените/)
  assert.doesNotMatch(
    JSON.stringify(shown),
    /0\.923456|B179|179|score|quality|snapshot|hash|private-owner|вероятност/i
  )
})

test('the legacy detector target_not_met remains a saved negative result even without an active model', () => {
  const shown = assessmentPresentation({
    artifact_id: null,
    model_status: 'not_active',
    model_score: null,
    model_flagged: false,
    quality_status: 'target_not_met',
    validation_scope: 'synthetic_only',
    features_version: 'features.v2'
  })
  assert.equal(shown.quality, 'Цель качества не достигнута')
  assert.equal(shown.score, 'Нет оценки')
  assert.equal(shown.evaluation, 'Модель не оценивала перевод')
  assert.equal(qualityLabel('quality_not_evaluated'), 'Качество не оценено')
})

test('a saved native assessment remains visible even when historical aliases are empty', () => {
  const shown = assessmentPresentation({
    detector: 'financial-xgboost.v1',
    score: 0.0005407599965110421,
    model_score: null,
    model_status: 'not_evaluated',
    quality_status: 'quality_not_evaluated'
  })
  assert.equal(shown.score, '0.000541')
  assert.equal(shown.detector, 'financial-xgboost.v1')
  assert.equal(shown.quality, 'Качество не оценено')
})

test('quality evaluation is distinct from model availability and preserves negative findings', () => {
  assert.equal(
    qualityLabel('quality_target_not_met'),
    'Цель качества не достигнута'
  )
  assert.equal(qualityLabel(undefined), 'Качество не оценено')
  assert.equal(
    qualityLabel('development_passed'),
    'Пройдены проверки разработки'
  )
  assert.equal(
    qualityLabel('quality_target_met'),
    'Учебная цель качества достигнута'
  )
  assert.equal(
    assessmentPresentation({
      model_score: 0.125,
      model_status: 'ready',
      quality_status: 'quality_target_not_met'
    }).score,
    '0.125000'
  )
  assert.equal(assessmentPresentation({ score: NaN }).score, 'Нет оценки')
})

test('B179 shows the saved scalar, negative quality and unknown observations without exposing the snapshot', () => {
  const shown = assessmentPresentation({
    detector: 'financial-xgboost.v1',
    score: 0.8123456789,
    projector_version: 'financial-prefix179.v1',
    quality_status: 'quality_target_not_met',
    native_support_status: 'not_measured',
    unknown_observations: ['device_changed'],
    reason_codes: ['model_risk'],
    input_snapshot: {
      owner_id: 'private-owner',
      history: [{ event_id: 'private-event' }]
    }
  })
  assert.equal(shown.score, '0.812346')
  assert.equal(shown.version, 'B179 · 179 признаков')
  assert.equal(shown.scoreCaption, 'Скор модели, не вероятность мошенничества')
  assert.equal(shown.nativeSupport, 'Качество на банковском потоке не измерено')
  assert.equal(shown.quality, 'Цель качества не достигнута')
  assert.deepEqual(shown.unknown, ['Смена устройства неизвестна'])
  assert.deepEqual(shown.reasons, [
    'Скор модели достиг порога дополнительной проверки'
  ])
  assert.doesNotMatch(JSON.stringify(shown), /private-owner|private-event/)
})

test('insufficient funds and a B179 not-evaluated result cannot appear as low risk or inherit an old alias score', () => {
  const insufficient = assessmentPresentation({
    projector_version: 'financial-prefix179.v1',
    financial_eligible: false,
    model_status: 'not_evaluated',
    score: null,
    model_score: 0.04
  })
  assert.equal(insufficient.score, 'Нет оценки')
  assert.equal(insufficient.evaluation, 'Не оценено: недостаточно средств')
  assert.equal(
    assessmentPresentation({
      projector_version: 'financial-prefix179.v1',
      model_status: 'not_evaluated',
      score: 0.01
    }).score,
    'Нет оценки'
  )
  assert.equal(
    assessmentPresentation({
      projector_version: 'financial-prefix179.v1',
      score: 0
    }).evaluation,
    'Сохранённая оценка модели'
  )
})

test('the analyst audit preserves saved hashes, source coverage, feature names, zero and unknown separately', () => {
  const audit = presentation.assessmentAudit({
    projector_version: 'financial-prefix179.v1',
    projector_hash: 'projector-hash',
    input_snapshot_sha256: 'snapshot-hash',
    policy_config: {
      artifact: { sha256: 'model-hash' },
      deployment_hash: 'deployment-hash',
      protocol_hash: 'protocol-hash',
      source_sha256: { 'bank/financial_prefix.py': 'source-hash' }
    },
    input_snapshot: {
      schema: 'financial-prefix179.v1',
      coverage: 'local_financial_journal',
      history: []
    },
    features: { attempt_count_24h: 0, device_changed: null }
  })
  assert.equal(audit.identifiers['SHA-256 модели'], 'model-hash')
  assert.equal(audit.identifiers['SHA-256 snapshot'], 'snapshot-hash')
  assert.equal(audit.identifiers['SHA-256 проектора'], 'projector-hash')
  assert.equal(audit.identifiers['SHA-256 конфигурации'], 'deployment-hash')
  assert.equal(audit.identifiers['SHA-256 протокола'], 'protocol-hash')
  assert.equal(audit.coverage, 'local_financial_journal')
  assert.equal(audit.historyEvents, 0)
  assert.deepEqual(audit.sourceHashes, {
    'bank/financial_prefix.py': 'source-hash'
  })
  assert.deepEqual(audit.features, {
    attempt_count_24h: 0,
    device_changed: null
  })
  assert.equal(audit.availableFeatures, 1)
  assert.deepEqual(audit.unknownFeatures, ['device_changed'])
})

test('a descriptive native check remains separate from the negative model quality and missing observations', () => {
  const shown = assessmentPresentation({
    projector_version: 'financial-prefix179.v1',
    score: 0.125,
    quality_status: 'quality_target_not_met',
    native_support_status: 'NATIVE_DESCRIPTIVE_ONLY'
  })
  assert.equal(
    shown.nativeSupport,
    'Только описательная проверка банковского потока'
  )
  assert.equal(shown.quality, 'Цель качества не достигнута')
  assert.deepEqual(shown.unknown, [])
  assert.equal(
    assessmentPresentation({ projector_version: 'financial-prefix179.v1' })
      .nativeSupport,
    'Качество на банковском потоке не указано'
  )
  const audit = presentation.assessmentAudit({
    features179: { device_changed: null, attempt_count_24h: 0 }
  })
  assert.deepEqual(audit.features, {
    device_changed: null,
    attempt_count_24h: 0
  })
  assert.equal(audit.identifiers['SHA-256 модели'], 'Не указан')
  assert.equal(audit.historyEvents, null)
})

test('a saved teaching example rejects a changed score, decision or unconfirmed outcome', () => {
  const expected = { id: 'case', snapshot: 'input', score: 0.87, action: 'confirm', deployment: 'version' }
  const payment = { id: 'case', state: 'settled', confirmed_at: '2026-01-01', policy: { action: 'confirm' },
    assessment: { input_snapshot_sha256: 'input', model_score: 0.87, policy_config: { deployment_hash: 'version' } } }
  assert.equal(presentation.matchesTeachingExample(payment, expected), true)
  assert.equal(presentation.matchesTeachingExample({ ...payment, confirmed_at: null }, expected), false)
  assert.equal(presentation.matchesTeachingExample(payment, { ...expected, action: 'allow' }), false)
  assert.equal(presentation.matchesTeachingExample(payment, { ...expected, score: 0.70 }), false)
  assert.equal(presentation.matchesTeachingExample(payment, { ...expected, deployment: 'other' }), false)
})
