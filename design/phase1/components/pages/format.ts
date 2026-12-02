import type { BankRecord } from "./demo-bank"

const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
})
export const money = (minor: number) => rubles.format(minor / 100)
export const reference = (item: BankRecord) => "SF-" + item.key
export const outcome = (item: BankRecord) =>
  ({
    settled: "Перевод исполнен",
    confirmation: "Ожидает подтверждения",
    cancelled: "Перевод отменён",
  })[item.operation.stage as "settled" | "confirmation" | "cancelled"]
export const receiptLink = (item: BankRecord) => "#client/history/" + item.key
export const analystLink = (item: BankRecord) => "#analyst/payment/" + item.key
export const analystVerdicts = [
  "Законная операция",
  "Мошенничество",
  "Недостаточно данных",
] as const
