import test from 'node:test';
import assert from 'node:assert/strict';
import {createTransfer} from '../../design/phase1/refined/transfer-state.mjs';

test('review shows the entered amount without reserving money', () => {
  const transfer = createTransfer();
  transfer.next('12500', 'На подарок');
  assert.equal(transfer.snapshot.stage, 'review');
  assert.equal(transfer.snapshot.minor, 1250000);
  assert.equal(transfer.snapshot.reserved, 1220000);
  assert.equal(transfer.snapshot.available, 17230000);
});

test('screening reserves a transfer once and waits for confirmation', () => {
  const transfer = createTransfer();
  transfer.next('12 500,00');
  transfer.check('confirmation');
  transfer.check('confirmation');
  assert.equal(transfer.snapshot.stage, 'confirmation');
  assert.equal(transfer.snapshot.reserved, 2470000);
  assert.equal(transfer.snapshot.available, 15980000);
  assert.equal(transfer.snapshot.total, 18450000);
});

test('confirmation never shortens cooling', () => {
  const transfer = createTransfer();
  transfer.next('12500');
  transfer.check('cooling');
  transfer.confirm();
  assert.equal(transfer.snapshot.confirmed, true);
  assert.equal(transfer.snapshot.stage, 'cooling');
  assert.equal(transfer.snapshot.total, 18450000);
  assert.equal(transfer.snapshot.reserved, 2470000);
});

test('confirmation settles once and preserves other transfers reserve', () => {
  const transfer = createTransfer();
  transfer.next('12500');
  transfer.check();
  transfer.confirm();
  transfer.confirm();
  assert.equal(transfer.snapshot.stage, 'settled');
  assert.equal(transfer.snapshot.total, 17200000);
  assert.equal(transfer.snapshot.reserved, 1220000);
  assert.equal(transfer.snapshot.available, 15980000);
});

test('invalid or unavailable amounts never advance to review', () => {
  for (const amount of ['0', '-1', '12.345', 'not money', '172300.01', '999999999999999999999']) {
    const transfer = createTransfer();
    transfer.next(amount);
    assert.equal(transfer.snapshot.stage, 'details', amount);
    assert.ok(transfer.snapshot.error, amount);
    assert.equal(transfer.snapshot.available, 17230000);
  }
});

test('status recovery never reserves a transfer twice', () => {
  const transfer = createTransfer();
  transfer.next('12500');
  transfer.check('error');
  transfer.recover();
  assert.equal(transfer.snapshot.stage, 'confirmation');
  assert.equal(transfer.snapshot.reserved, 2470000);
});

test('cancellation releases only the current reserve and does not repeat', () => {
  const transfer = createTransfer();
  transfer.next('12500');
  transfer.check('cooling');
  transfer.cancel();
  transfer.cancel();
  assert.equal(transfer.snapshot.stage, 'cancelled');
  assert.equal(transfer.snapshot.total, 18450000);
  assert.equal(transfer.snapshot.reserved, 1220000);
});

test('cooling requires both elapsed time and confirmation before settlement', () => {
  const transfer = createTransfer();
  transfer.next('12500');
  transfer.check('cooling');
  transfer.advanceTime();
  assert.equal(transfer.snapshot.stage, 'confirmation');
  assert.equal(transfer.snapshot.total, 18450000);
  transfer.confirm();
  assert.equal(transfer.snapshot.stage, 'settled');
  assert.equal(transfer.snapshot.total, 17200000);
});

test('decline releases the current reservation without changing the balance', () => {
  const transfer = createTransfer();
  transfer.next('12500');
  transfer.check('declined');
  assert.equal(transfer.snapshot.stage, 'declined');
  assert.equal(transfer.snapshot.reserved, 1220000);
  assert.equal(transfer.snapshot.total, 18450000);
});
