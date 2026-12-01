import test from 'node:test'
import assert from 'node:assert/strict'
import { fractionFromPercent, plannedMechanisms, copyGenerationConfig, applyBuiltinScenario } from '../../design/phase1/components/src/api/generation-config.ts'

test('mixed ATO percent is transmitted as an exact decimal fraction', () => {
  assert.equal(fractionFromPercent('33.3'), '0.333')
  assert.equal(fractionFromPercent('100'), '1')
  assert.equal(fractionFromPercent('0'), '0')
  assert.throws(() => fractionFromPercent('100.1'), /0 до 100/)
  assert.throws(() => fractionFromPercent('-1'), /0 до 100/)
})

test('configured mechanism count uses fraud attempts as its denominator', () => {
  assert.deepEqual(plannedMechanisms({ n: 11, fraud_ratio: '0.05', fraud_scenario: 'mixed', ato_fraction: '0.5' }), { fraud: 1, ato: 1, app: 0 })
  assert.deepEqual(plannedMechanisms({ n: 100, fraud_ratio: '0.05', fraud_scenario: 'social_engineering', ato_fraction: null }), { fraud: 5, ato: 0, app: 5 })
})

test('copying an old saved generation takes only generation fields and preserves the current form fallback', () => {
  const current = { n: 300, seed: 42, fraud_ratio: '0.05', duration_days: 30, clients: 30, fraud_scenario: 'mixed', ato_fraction: '0.5' }
  const source = { n: 100, seed: 7, fraud_ratio: '0.01', fraud_scenario: 'ato', mode: 'analytical', artifact_id: null, purpose: 'educational_probe' }
  assert.deepEqual(copyGenerationConfig(source, current), { ...current, n: 100, seed: 7, fraud_ratio: '0.01', fraud_scenario: 'ato', ato_fraction: null })
  assert.equal(source.mode, 'analytical')
})

test('builtin changes only the mechanism and initializes the mixed share explicitly', () => {
  const current = { n: 701, seed: 91, fraud_ratio: '0.01', duration_days: 45, clients: 27, fraud_scenario: 'ato', ato_fraction: null }
  assert.deepEqual(applyBuiltinScenario(current, 'mixed'), { ...current, fraud_scenario: 'mixed', ato_fraction: '0.5' })
  assert.deepEqual(applyBuiltinScenario(current, 'social_engineering'), { ...current, fraud_scenario: 'social_engineering' })
})
