import type { User } from "./contracts"

export function paymentRoute(raw: string, roles: User["roles"]) {
  const match =
    /^(client\/history|client\/transfer|analyst\/payment)\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i.exec(
      raw
    )
  if (!match) return null
  const page = match[1]
  const role = page.startsWith("client/") ? "client" : "analyst"
  return roles.includes(role) ? { page, id: match[2] } : null
}

export const policyLabels: Record<string, string> = {
  allow: "Разрешить",
  confirm: "Подтверждение клиента",
  cool_off: "Обязательное охлаждение",
  decline: "Отказать",
}
export const money = (minor: string) =>
  new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" }).format(
    Number(minor) / 100
  )

export const conclusions: Record<string, string> = {
  unreviewed: "Без заключения",
  legitimate: "Законная операция",
  fraud: "Мошенничество",
  inconclusive: "Недостаточно данных",
}
