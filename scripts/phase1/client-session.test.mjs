import test from 'node:test';
import assert from 'node:assert/strict';
import {createTransfer} from '../../design/phase1/refined/transfer-state.mjs';

test('a subsequent transfer starts from the carried balance and reserve', () => {
  const transfer = createTransfer({total: 17200000, reserved: 1220000});
  assert.equal(transfer.snapshot.available, 15980000);
  transfer.next('159800.01');
  assert.equal(transfer.snapshot.stage, 'details');
  assert.ok(transfer.snapshot.error);
});

test('carried money rejects invalid balances before creating state', () => {
  for (const balance of [{total:-1,reserved:0},{total:1,reserved:2},{total:1.5,reserved:0},{total:100,reserved:-1},{total:Number.MAX_SAFE_INTEGER+1,reserved:0}]) {
    assert.throws(() => createTransfer(balance), RangeError);
  }
});
import {createClientSession} from '../../design/phase1/components/src/workspace/client-session.mjs';

test('client draft and active operation survive views without changing the recipient', () => {
  const session = createClientSession();
  session.updateDraft({recipientId:'ivan',amount:'1000',note:'Спасибо'});
  session.review(); session.check('confirmation');
  session.startNew('anna');
  const s=session.getSnapshot();
  assert.equal(s.draft.recipientId,'ivan');
  assert.equal(s.transfer.reserved,1320000);
  assert.equal(s.operations[0].recipient,'Иван Кузнецов');
  assert.equal(s.operations[0].stage,'confirmation');
  assert.equal(s.operations[0].amountMinor,100000);
});

test('completed transfers archive once and the next uses remaining money', () => {
  const session=createClientSession();
  session.review();session.check();session.confirm();session.confirm();
  assert.equal(session.startNew('ivan'),true);
  session.startNew('ivan');
  assert.equal(session.getSnapshot().transfer.available,15980000);
  session.updateDraft({amount:'800'});session.review();session.check();session.confirm();
  const s=session.getSnapshot();
  assert.equal(s.transfer.total,17120000);
  assert.equal(s.transfer.reserved,1220000);
  assert.deepEqual(s.operations.map(o=>[o.id,o.stage,o.amountMinor]),[['SF-1102','settled',80000],['SF-1101','settled',1250000]]);
});

test('a cancelled cooling transfer releases only its reserve before a fresh draft', () => {
  const session=createClientSession();session.review();session.check('cooling');session.confirm();
  session.cancel();session.cancel();session.startNew('elena');
  assert.equal(session.getSnapshot().transfer.available,17230000);
  assert.equal(session.getSnapshot().operations[0].stage,'cancelled');
});

test('client recovery continues the same operation without another reservation', () => {
  const session=createClientSession();session.review();session.check('error');
  session.recover();session.recover();
  assert.equal(session.getSnapshot().operations.length,1);
  assert.equal(session.getSnapshot().transfer.reserved,2470000);
  assert.equal(session.getSnapshot().transfer.stage,'confirmation');
});

test('editing a draft and finishing cooling preserves entered money and note', () => {
  const session=createClientSession();session.review();session.edit();
  session.updateDraft({amount:'123,45',note:'На ужин'});session.review();session.check('cooling');
  session.confirm();assert.equal(session.getSnapshot().transfer.stage,'cooling');
  session.advanceTime();session.advanceTime();
  assert.equal(session.getSnapshot().transfer.total,18437655);
  assert.equal(session.getSnapshot().operations[0].note,'На ужин');
});

test('an unknown recipient cannot replace a valid draft or archive an operation', () => {
  const session=createClientSession();
  assert.throws(()=>session.updateDraft({recipientId:'missing'}),RangeError);
  session.review();session.check();session.confirm();
  assert.throws(()=>session.startNew('missing'),RangeError);
  assert.equal(session.getSnapshot().operations.length,1);
  assert.equal(session.getSnapshot().draft.recipientId,'anna');
});

test('the general transfer action resumes the existing recipient and draft', () => {
  const session=createClientSession();session.updateDraft({recipientId:'ivan',amount:'9500',note:'Возврат'});
  session.startNew();
  assert.deepEqual(session.getSnapshot().draft,{recipientId:'ivan',amount:'9500',note:'Возврат'});
});
