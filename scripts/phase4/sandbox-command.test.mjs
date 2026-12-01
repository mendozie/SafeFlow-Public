import test from 'node:test'
import assert from 'node:assert/strict'
import { sandboxBody } from '../../design/phase1/components/src/api/sandbox-command.ts'

test('model-only sandbox sends no rule config and ignores disabled rule inputs', () => {
  assert.deepEqual(sandboxBody({basis:'ml',amount:'',velocity:'',threshold:'0.6',enabled:[],hiddenSignals:[]}),{basis:'ml',rules:null,threshold:0.6,hidden_signals:[]})
})
test('empty or non-finite active thresholds are rejected before server dispatch', () => {
  for(const threshold of ['', 'Infinity', 'NaN', '-0.1']) assert.throws(()=>sandboxBody({basis:'ml',amount:'5000',velocity:'3',threshold,enabled:[],hiddenSignals:[]}))
})
