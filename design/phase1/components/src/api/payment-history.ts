import { apiResponse } from "./http.ts"
import type { Payment } from "./contracts.ts"
export async function loadPaymentHistory(
  source: string,
  signal?: AbortSignal
): Promise<Payment[]> {
  const root = `/api/transfers/?source=${encodeURIComponent(source)}&page_size=500`
  const first = await apiResponse<Payment[]>(
    `${root}&offset=0`,
    undefined,
    signal
  )
  const totalText = first.headers.get("X-Total-Count")
  const through = first.headers.get("X-Through-Seq")
  if (
    !totalText ||
    !/^\d+$/.test(totalText) ||
    !through ||
    !/^\d+$/.test(through)
  )
    throw new Error(
      "Сервер не указал границы истории. Полнота данных не подтверждена."
    )
  const total = Number(totalText)
  if (!Number.isSafeInteger(total))
    throw new Error("Некорректный размер истории.")
  const records = new Map(first.data.map((payment) => [payment.id, payment]))
  let offset = first.data.length
  while (offset < total) {
    const page: { data: Payment[]; headers: Headers } = await apiResponse<
      Payment[]
    >(`${root}&offset=${offset}&through_seq=${through}`, undefined, signal)
    if (
      !page.data.length ||
      page.headers.get("X-Through-Seq") !== through ||
      page.headers.get("X-Total-Count") !== totalText
    )
      throw new Error("История изменилась во время загрузки. Обновите данные.")
    page.data.forEach((payment) => records.set(payment.id, payment))
    offset += page.data.length
  }
  if (records.size !== total)
    throw new Error("Получена неполная история. Обновите данные.")
  return [...records.values()]
}
