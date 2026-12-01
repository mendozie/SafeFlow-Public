const DAY = 86400000
function calendarDay(value) {
 const match=/^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
 if(!match) return null
 const time=Date.UTC(+match[1],+match[2]-1,+match[3])
 return new Date(time).toISOString().slice(0,10)===value ? time : null
}
function operationDay(value) {
 const match=/^(\d{2})-(\d{2})-(\d{4})(?:$|[ ·])/.exec(value ?? '')
 return match ? calendarDay(`${match[3]}-${match[2]}-${match[1]}`) : null
}
const iso=time=>new Date(time).toISOString().slice(0,10)
function today() {
 const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Moscow',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date())
 const part=type=>parts.find(p=>p.type===type).value
 return `${part('year')}-${part('month')}-${part('day')}`
}
export function cashFlow(operations, period='month', anchor) {
 const dates=operations.map(op=>operationDay(op.date)).filter(date=>date!==null)
 const end=anchor===undefined ? (dates.length ? dates.reduce((latest,date)=>Math.max(latest,date),dates[0]) : calendarDay(today())) : calendarDay(anchor)
 if(end===null || !['week','month'].includes(period)) throw new RangeError('Invalid cash-flow period')
 const start=period==='week' ? end-6*DAY : Date.UTC(new Date(end).getUTCFullYear(),new Date(end).getUTCMonth(),1)
 const days=[]
 for(let time=start;time<=end;time+=DAY) days.push({date:iso(time),incoming:0,outgoing:0})
 let incoming=0,outgoing=0,invalidCount=0
 for(const operation of operations) {
  if(operation.stage!=='settled') continue
  const date=operationDay(operation.date)
  if(date===null || !Number.isSafeInteger(operation.amountMinor) || operation.amountMinor<=0 || ![undefined,'incoming','outgoing'].includes(operation.direction)) {invalidCount++;continue}
  if(date<start || date>end) continue
  const total=operation.direction==='incoming' ? incoming : outgoing
  if(!Number.isSafeInteger(total+operation.amountMinor)) throw new RangeError('Cash-flow total exceeds safe minor units')
  const day=days[(date-start)/DAY]
  if(operation.direction==='incoming') {incoming+=operation.amountMinor;day.incoming+=operation.amountMinor}
  else {outgoing+=operation.amountMinor;day.outgoing+=operation.amountMinor}
 }
 return {start:iso(start),end:iso(end),days,incoming,outgoing,invalidCount}
}
