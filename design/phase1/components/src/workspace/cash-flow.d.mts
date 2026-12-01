import type { Operation } from './client-session.mjs'
export type CashFlowPeriod = 'week' | 'month'
export type CashFlowDay = {date:string; incoming:number; outgoing:number}
export type CashFlowSummary = {start:string; end:string; days:CashFlowDay[]; incoming:number; outgoing:number; invalidCount:number}
export function cashFlow(operations:readonly Operation[],period?:CashFlowPeriod,anchor?:string):CashFlowSummary
