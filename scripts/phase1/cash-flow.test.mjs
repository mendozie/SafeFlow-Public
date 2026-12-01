import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { cashFlow } from '../../design/phase1/components/src/workspace/cash-flow.mjs'
const op=(id,amountMinor,date,stage='settled',direction='outgoing')=>({id,amountMinor,date,stage,direction})
test('cash flow counts only settled credits and debits in exact minor units',()=>{
 const result=cashFlow([op('credit',4800000,'10-09-2026 · 18:30','settled','incoming'),op('debit',348050,'11-09-2026 · 09:12'),op('debit2',89000,'10-09-2026 · 12:00'),op('reserve',1220000,'11-09-2026 · 09:41','processing'),op('cancel',399000,'09-09-2026 · 16:25','cancelled')],'month','2026-09-12')
 assert.equal(result.incoming,4800000);assert.equal(result.outgoing,437050)
})
test('week boundaries include seven days across months; month excludes earlier and future dates',()=>{
 const operations=[op('before',100,'24-08-2026'),op('first',200,'25-08-2026'),op('last',300,'31-08-2026'),op('next',400,'01-09-2026')]
 const week=cashFlow(operations,'week','2026-08-31')
 assert.equal(week.outgoing,500);assert.equal(week.start,'2026-08-25');assert.equal(week.days.length,7)
 const month=cashFlow(operations,'month','2026-09-01')
 assert.equal(month.outgoing,400);assert.equal(month.days.length,1);assert.equal(month.days[0].outgoing,400)
})
test('default period follows latest valid history date and reports unusable settled data',()=>{
 const result=cashFlow([op('valid',105,'02-02-2027'),op('anchor',400,'03-02-2027','processing'),op('bad-date',900,'31-02-2027'),op('bad-money',1.5,'02-02-2027')],'month')
 assert.equal(result.end,'2027-02-03');assert.equal(result.outgoing,105);assert.equal(result.invalidCount,2)
 assert.equal(result.days.reduce((sum,d)=>sum+d.outgoing,0),result.outgoing)
})
test('empty periods contain zero buckets and totals cannot silently overflow',()=>{
 const empty=cashFlow([],'week','2026-01-03')
 assert.equal(empty.start,'2025-12-28');assert.equal(empty.days.length,7);assert.equal(empty.outgoing,0)
 assert.throws(()=>cashFlow([op('one',Number.MAX_SAFE_INTEGER,'01-01-2026'),op('two',1,'01-01-2026')],'month','2026-01-03'),RangeError)
 assert.throws(()=>cashFlow([],'month','2026-02-30'),RangeError)
})
