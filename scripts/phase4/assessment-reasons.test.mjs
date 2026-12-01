import test from 'node:test'
import assert from 'node:assert/strict'
import * as presentation from '../../design/phase1/components/src/api/assessment-presentation.ts'

test('a saved model signal explains the saved score comparison, rather than inventing a feature contribution', () => {
  const result = presentation.assessmentReasons({
    score: 0.91,
    policy_config: { mode: 'ml', threshold: 0.75 },
    rules: { reasons: ['model_risk'] },
    reason_codes: ['model_risk'],
    features: { amount_minor: 4500000, recipient_new: 1, device_changed: null }
  })
  assert.equal(result.length, 1)
  assert.equal(result[0].code, 'model_risk')
  assert.equal(result[0].title, 'Скор модели выше порога проверки')
  assert.equal(result[0].comparison, '0,910000 ≥ 0,750000')
  assert.equal(result[0].matched, true)
  assert.match(result[0].detail, /Вклады признаков рассчитываются отдельно/)
  assert.doesNotMatch(result[0].detail, /91.*%|вероятность.*91/)
})

test('a missing model threshold stays unknown and a contradictory saved reason is exposed', () => {
  const missing = presentation.assessmentReasons({ score: 0.9, reason_codes: ['model_risk'] })[0]
  assert.equal(missing.comparison, 'Скор или порог не сохранён')
  assert.equal(missing.matched, null)
  const conflict = presentation.assessmentReasons({ score: 0.2, policy_config: { threshold: 0.8 }, reason_codes: ['model_risk'] })[0]
  assert.equal(conflict.comparison, '0,200000 < 0,800000')
  assert.equal(conflict.matched, false)
})

test('legacy rule observations and unknown codes remain available without inferred current thresholds', () => {
  const raw = {rule_id:'new_recipient_amount.v1',condition:'recipient_new == 1 and amount_rub >= threshold',actual:{recipient_new:1,amount_rub:12000},thresholds:{amount_rub:5000}}
  const known = presentation.assessmentReasons({rules:{reasons:[raw]}})[0]
  assert.equal(known.title, 'Крупная сумма новому получателю')
  assert.deepEqual(known.actual, {recipient_new:1,amount_rub:12000})
  assert.deepEqual(known.raw, raw)
  const unknown = presentation.assessmentReasons({reason_codes:['future_rule']})[0]
  assert.equal(unknown.code, 'future_rule')
  assert.match(unknown.detail, /не записаны/)
})

test('an object rule explains its original observed amount and original numeric threshold', () => {
  const shown = presentation.assessmentReasons({rules:{reasons:[{
    rule_id:'new_recipient_amount.v1', actual:{recipient_new:1,amount_rub:12000}, thresholds:{recipient_new:1,amount_rub:5000}
  }]}})[0]
  assert.match(shown.comparison.replace(/\s/g,' '), /12 000 ₽ ≥ 5 000 ₽/)
  assert.equal(shown.matched,true)
})

test('an allowed scored transfer still explains the saved threshold, without adding a triggered reason', () => {
  const record = {score: 0.6686, policy_config: {threshold: 0.805}, reason_codes: []}
  assert.deepEqual(presentation.assessmentReasons(record), [])
  assert.equal(presentation.modelComparison(record).comparison, '0,668600 < 0,805000')
})

test('the analyst waterfall ranks by magnitude, adds the other signed contributions and retains zero fields', async () => {
  const dictionary = await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const contributions = Object.fromEntries(dictionary.B179_FEATURES.map(field => [field.name, 0]))
  Object.assign(contributions, {amount_minor: 2, recipient_new: -3, available_minor: 1, device_changed: -0.25, cash_inflow_24h: 0.125})
  const result = dictionary.contributionBreakdown({contributions, base_value: -1, raw_margin: -1.125})
  assert.deepEqual(result.rows.slice(0, 3).map(({field}) => field.name), ['recipient_new', 'amount_minor', 'available_minor'])
  assert.equal(result.rows.length, 179)
  assert.deepEqual(result.steps.map(({start, end}) => [start, end]), [[0, -1], [-1, -4], [-4, -2], [-2, -1], [-1, -1.125], [0, -1.125]])
  assert.equal(result.steps[4].value, -0.125)
})

test('an analyst can inspect the original operands for a ratio, a sum and the logarithm of an eligible attempt', async () => {
  const dict = await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const derive = (name) => dict.featureFormula(dict.B179_FEATURES.find(field => field.name === name), {
    amount_minor: 3000, available_minor: 6000, amount_to_available: 0.5, settled_amount_24h: 300,
    payment_0_log_amount: Math.log1p(100), payment_0_present: 1, payment_1_present: 0, payment_1_log_amount: null,
  }, {
    candidate: {at:'2026-11-20T10:00:00Z', owner_id:'a', sequence:10},
    credit_account_ids:['credit'], owned_recipient_ids:['owned'],
    history: [
      {at:'2026-11-19T11:00:00Z', sequence:1, kind:'attempt', amount_minor:100, owner_id:'a', account_id:'cash'},
      {at:'2026-11-19T11:00:00Z', sequence:2, kind:'settle', amount_minor:100, owner_id:'a'},
      {at:'2026-11-20T09:00:00Z', sequence:3, kind:'settle', amount_minor:200, owner_id:'a'},
      {at:'2026-11-20T09:30:00Z', sequence:4, kind:'attempt', amount_minor:500, owner_id:'a', account_id:'credit',payload:{operation_kind:'transfer',recipient_id:'owned'}},
    ],
  })
  assert.match(derive('amount_to_available'), /3000 ÷ 6000 = 0.5/)
  assert.match(derive('settled_amount_24h'), /100 \+ 200 = 300/)
  assert.match(derive('payment_0_log_amount'), /ln\(1 \+ 100\)/)
  assert.match(derive('payment_1_log_amount'), /пуст/i)
})

test('a missing gap is a negative predicate for present slots, and an empty slot keeps its padding', async () => {
  const {B179_FEATURES, featureFormula} = await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const history = ['2026-11-19T11:00:00Z','2026-11-20T09:00:00Z'].map(at => ({at, kind:'attempt'}))
  const snapshot = {candidate: {at:'2026-11-20T10:00:00Z'}, history}
  const inputs = {payment_0_present:1, payment_0_gap_missing:0, payment_1_present:1, payment_1_gap_missing:1, payment_2_present:0, payment_2_gap_missing:1}
  const formula = slot => featureFormula(B179_FEATURES.find(field => field.name === `payment_${slot}_gap_missing`),inputs,snapshot)
  assert.match(formula(0), /Предыдущая попытка в окне есть.*флаг отсутствия интервала равен 0/)
  assert.match(formula(1), /Предыдущей попытки в окне нет.*флаг отсутствия интервала равен 1/)
  assert.match(formula(2), /Пустая позиция истории/)
})

test('undefined B179 ratios explain the zero or missing denominator without displaying a division', async () => {
  const {B179_FEATURES, featureFormula} = await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  for (const [name, operand] of [['amount_to_available','available_minor'],['amount_to_settled_median','settled_median_30d'],['spend_to_inflow_24h','cash_inflow_24h']]) {
    for (const divisor of [0,null]) {
      const inputs = {amount_minor:3000, settled_amount_24h:200, [operand]:divisor, [name]:null}
      const explanation = featureFormula(B179_FEATURES.find(field => field.name===name),inputs,{})
      assert.match(explanation, divisor===0 ? /равен 0/ : /неизвестен/)
      assert.match(explanation, /Отношение не определено.*null/)
      assert.doesNotMatch(explanation, /÷/)
    }
  }
})

test('waterfall help explains signed steps, raw observations and the two different score scales', async () => {
  const dict=await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const contributions=Object.fromEntries(dict.B179_FEATURES.map(field=>[field.name,0]))
  Object.assign(contributions,{recipient_new:-3,amount_minor:2,available_minor:1,device_changed:0.5})
  const explanation={contributions,base_value:0,raw_margin:0.5,score:0.622459331}
  const chart=dict.contributionBreakdown(explanation)
  const help=index=>dict.contributionStepHelp(index,chart,explanation,{recipient_new:1,amount_minor:4500000,available_minor:5500000})
  assert.match(help(0).calculation,/0,5 на шкале 0–1/)
  assert.match(help(1).observation,/Вход модели: 1/)
  assert.match(help(1).calculation,/0 − 3 = −3/)
  assert.match(help(1).description,/снизил/)
  assert.match(help(2).calculation,/−3 \+ 2 = −1/)
  assert.match(help(3).calculation,/−1 \+ 1 = 0/)
  assert.match(help(4).description,/176/)
  assert.match(help(4).calculation,/0 \+ 0,5 = 0,5/)
  assert.match(help(5).calculation,/0,6225 на шкале 0–1/)
})

test('a negative baseline is explained relative to the middle of the score scale and the final step identifies the validated raw margin', async () => {
  const dict=await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const contributions=Object.fromEntries(dict.B179_FEATURES.map(field=>[field.name,0]))
  const explanation={contributions,base_value:-3,raw_margin:-3.000001,score:0.0474258}
  const chart=dict.contributionBreakdown(explanation)
  assert.match(dict.contributionStepHelp(0,chart,explanation,{}).description,/ниже 0,5/)
  const final=dict.contributionStepHelp(5,chart,explanation,{}).description
  assert.match(final,/выход модели/)
  assert.match(final,/точност/)
})

test('threshold help calculates the signed distance using the saved values and keeps a missing comparison unknown', async () => {
  const { thresholdHelp } = await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const selected=0.8049762032926083
  assert.equal(thresholdHelp('other',selected,0.8514660000801086).calculation,'0,851466 − 0,804976 = +0,046490')
  assert.equal(thresholdHelp('other',selected,0.6685795187950134).calculation,'0,668580 − 0,804976 ≈ −0,136397')
  assert.equal(thresholdHelp('other',selected,selected).decision,'Порог достигнут')
  assert.equal(thresholdHelp('other',selected,0.8049762032926082).decision,'Ниже порога')
  assert.equal(thresholdHelp('other',null,0.8).calculation,null)
  assert.match(thresholdHelp('other',null,0.8).description,/не сохранён/)
})

test('only the frozen B0 cutoff shows the neighboring NR-03 candidates and recalls of its four tuning groups', async () => {
  const { readFile }=await import('node:fs/promises')
  const { thresholdHelp }=await import('../../design/phase1/components/src/api/b179-feature-help.ts')
  const path=new URL('../../docs/phase4/NR03_EVENT_WORLD_V2_RESULT.json',import.meta.url)
  const selected=JSON.parse(await readFile(path,'utf8')).tuning_selection.models['B-0']
  const candidates=selected.selection_attempts.toSorted((a,b)=>a.config.threshold-b.config.threshold)
  const cutoff=selected.config.threshold
  const index=candidates.findIndex(row=>row.config.threshold===cutoff)
  const pinned='164a38371e9becc3cf8b6cdad38e5696f0e6f36e29309ae37e27c91b4128805f'
  const actual=thresholdHelp(pinned,cutoff,0.9).selection
  assert.equal(actual.count,candidates.length)
  assert.deepEqual(actual.rows,candidates.slice(index-1,index+2).map(row=>({
    threshold:row.config.threshold,recall:row.macro_recall,feasible:row.feasible,
  })))
  assert.deepEqual(actual.groupRecalls,selected.metrics.map(group=>group.recall))
  for (const [model,threshold] of [[pinned,0.804976],['different',cutoff],[pinned,null]]) {
    assert.equal(thresholdHelp(model,threshold,0.9).selection,null)
  }
})
