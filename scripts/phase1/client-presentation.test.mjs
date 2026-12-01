import test from 'node:test'
import assert from 'node:assert/strict'
import { contactName, operationAmount } from '../../design/phase1/components/src/workspace/client-presentation.mjs'

test('contact labels show the full first name and surname initial, preserving compound first names', () => {
  assert.equal(contactName('Анна Морозова'), 'Анна М.')
  assert.equal(contactName('  Анна-Мария   Смирнова  '), 'Анна-Мария С.')
  assert.equal(contactName('Иван'), 'Иван')
  assert.equal(contactName(''), '')
})

test('operation amounts distinguish incoming and outgoing without dropping kopecks', () => {
  const normalized = value => value.replace(/\s/gu, ' ')
  assert.equal(normalized(operationAmount(348050, 'outgoing')), '−3 480,50 ₽')
  assert.equal(normalized(operationAmount(4800000, 'incoming')), '+48 000,00 ₽')
  assert.equal(normalized(operationAmount(1220000)), '−12 200,00 ₽')
})
