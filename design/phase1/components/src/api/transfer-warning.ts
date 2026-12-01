import type { Payment } from "./contracts"

export const warningVersion = "transfer-warning.v1"
export const warningMessage = "Если кто-то по телефону или в переписке просит вас перевести деньги, остановитесь и проверьте просьбу. Свяжитесь с человеком по знакомому номеру, а с организацией - по номеру с её официального сайта"

export type WarningEvent = "shown" | "closed" | "confirm_clicked" | "cancel_clicked"
type PostPayment = (url: string, body: unknown) => Promise<Payment>

export function warningEvent(id: string, event: WarningEvent, post: PostPayment) {
  return post(`/api/transfers/${id}/warning/`, {version: warningVersion, event})
}

export async function applyWarningAction(id: string, action: "confirm" | "cancel", post: PostPayment) {
  const latest = await warningEvent(id, `${action}_clicked`, post)
  return latest.allowed_actions.includes(action)
    ? post(`/api/transfers/${id}/${action}/`, {})
    : latest
}
