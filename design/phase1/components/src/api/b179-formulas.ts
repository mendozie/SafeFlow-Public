import type { FeatureHelp } from "./b179-feature-help"

type Envelope = {
  at: string
  kind: string
  amount_minor: number
  instruction_id?: string
  account_id?: string
  payload?: {
    operation_kind?: string
    recipient_id?: string
    device_changed?: boolean
    inflow_type?: string | null
  }
}

type Snapshot = {
  candidate?: { at: string; recipient_id?: string; [key: string]: unknown }
  history?: Envelope[]
  credit_account_ids?: string[]
  owned_recipient_ids?: string[]
}

// The validated native snapshot contains only the owner's ordered pre-decision prefix.
// Preserve sub-millisecond precision at the 24-hour and 30-day boundaries.
function micros(iso: string) {
  const fraction = iso.match(/\.(\d+)/)?.[1] ?? ""
  return Date.parse(iso) * 1000 + Number(fraction.padEnd(6, "0").slice(3, 6))
}

const literal = (value: unknown): string =>
  value === undefined ? "не записано" : value === null ? "null" : String(value)
const amountSum = (events: Envelope[]) =>
  events.map((row) => row.amount_minor).join(" + ") || "0"
const totalKinds: Record<string, string> = {
  attempt_count_24h: "attempt",
  attempt_amount_24h: "attempt",
  settled_count_24h: "settle",
  settled_amount_24h: "settle",
  decline_count_24h: "decline",
  cash_outflow_24h: "cash_outflow",
  cash_inflow_24h: "cash_inflow",
  credit_released_24h: "credit_limit_released",
}

export function featurePeriod(field: FeatureHelp) {
  if (field.name.includes("24h")) return "24 часа до решения"
  if (
    field.slot !== undefined ||
    field.name.includes("30d") ||
    field.name.startsWith("minutes_since_") ||
    field.name === "amount_to_settled_median"
  )
    return "30 дней до решения"
  if (
    field.name === "outstanding_reserved_minor" ||
    field.name.startsWith("recipient_new")
  )
    return "Вся доступная история до решения"
  return "На момент распоряжения"
}

export function featureFormula(
  field: FeatureHelp,
  values: Record<string, unknown>,
  frozen: unknown
): string {
  const snapshot = (frozen ?? {}) as Snapshot
  const { candidate, history } = snapshot
  const key = field.name
  const result = literal(values[key])
  const finish = (formula: string) => `${formula} = ${result}`
  const value = (name: string) => literal(values[name])
  const denominator = {
    amount_to_available: "available_minor",
    amount_to_settled_median: "settled_median_30d",
    spend_to_inflow_24h: "cash_inflow_24h",
  }[key]
  if (denominator) {
    const divisor = values[denominator]
    if (divisor == null || divisor === 0) {
      const observation = divisor === 0 ? "равен 0" : "неизвестен"
      return `Знаменатель ${denominator} ${observation}. Отношение не определено. Сохранённое значение: ${result}.`
    }
    const numerator = key === "spend_to_inflow_24h"
      ? `(${value("settled_amount_24h")} + ${value("amount_minor")})`
      : value("amount_minor")
    return finish(`${numerator} ÷ ${literal(divisor)}`)
  }
  if (field.group === "aggregates" && key.endsWith("_missing")) {
    const source =
      key === "available_missing"
        ? "available_minor"
        : key.replace(/_missing$/, "")
    return finish(`1, если ${source} (${value(source)}) неизвестен, иначе 0`)
  }
  if (!candidate || !Array.isArray(history))
    return `${field.source} Исходные операнды в снимке недоступны.`
  if (
    [
      "amount_minor",
      "available_minor",
      "recipient_new",
      "device_changed",
    ].includes(key)
  ) {
    return finish(`candidate.${key} (${literal(candidate[key])})`)
  }
  const at = micros(candidate.at)
  const day = 86400 * 1_000_000
  const month = history.filter((row) => micros(row.at) >= at - 30 * day)
  if (field.slot !== undefined) {
    const token = key.replace(/^(payment|inflow)_\d+_/, "")
    const prefix = key.slice(0, key.length - token.length)
    if (values[prefix + "present"] === 0)
      return `Пустая позиция истории. Значение заполнителя для ${token} = ${result}.`
    const records = month.filter((row) =>
      field.group === "inflows"
        ? row.kind === "cash_inflow"
        : row.kind === "attempt" &&
          !(
            row.account_id &&
            snapshot.credit_account_ids?.includes(row.account_id) &&
            row.payload?.operation_kind === "transfer" &&
            row.payload.recipient_id &&
            snapshot.owned_recipient_ids?.includes(row.payload.recipient_id)
          )
    )
    const index = records.length - 1 - field.slot
    const row = records[index]
    if (!row) return `${field.source} Исходная запись недоступна.`
    const previous = records[index - 1]
    const payload = row.payload ?? {}
    const seconds = (later: string, earlier: string) =>
      (micros(later) - micros(earlier)) / 1_000_000
    switch (token) {
      case "present":
        return finish("Запись в позиции есть")
      case "log_amount":
        return finish(`ln(1 + ${row.amount_minor})`)
      case "log_age_seconds":
        return finish(`ln(1 + ${seconds(candidate.at, row.at)})`)
      case "log_previous_gap_seconds":
        return previous
          ? finish(`ln(1 + ${seconds(row.at, previous.at)})`)
          : finish("Предыдущей попытки в окне нет")
      case "gap_missing":
        return `${previous ? "Предыдущая попытка в окне есть" : "Предыдущей попытки в окне нет"}, поэтому флаг отсутствия интервала равен ${result}.`
      case "credit_account":
        return finish(
          `${literal(row.account_id)} входит в сохранённый список кредитных счетов?`
        )
      case "account_missing":
        return finish(`ID счёта (${literal(row.account_id)}) отсутствует?`)
      case "same_recipient":
        return finish(
          `ID получателей совпадают? ${literal(payload.recipient_id)} и ${literal(candidate.recipient_id)}`
        )
      case "recipient_missing":
        return finish(
          `Одно из двух значений отсутствует? ${literal(payload.recipient_id)} и ${literal(candidate.recipient_id)}`
        )
      case "device_changed":
        return finish(
          `Признак устройства из попытки (${literal(payload.device_changed)})`
        )
      case "device_missing":
        return finish(
          `Признак устройства (${literal(payload.device_changed)}) отсутствует?`
        )
      case "source_missing":
        return finish(
          `Тип поступления (${literal(payload.inflow_type)}) отсутствует?`
        )
      case "salary":
      case "bank_credit":
      case "own_topup":
      case "unknown":
        return finish(
          `Тип поступления (${literal(payload.inflow_type)}) соответствует ${token === "unknown" ? "other или unknown" : token}?`
        )
      default: {
        const states =
          row.account_id && row.instruction_id
            ? month
                .filter(
                  (event) =>
                    event.account_id === row.account_id &&
                    event.instruction_id === row.instruction_id &&
                    [
                      "attempt",
                      "reserve",
                      "release",
                      "decline",
                      "settle",
                    ].includes(event.kind)
                )
                .map((event) => event.kind)
            : ["attempt"]
        const expected: Record<string, string> = {
          settled: "settle",
          released: "release",
          declined: "decline",
          pending: "attempt или reserve",
        }
        return finish(
          `Последняя запись в цепочке ${states.join(" → ")} соответствует ${expected[token]}?`
        )
      }
    }
  }
  if (key === "history_count_30d")
    return finish(`Число записей в окне (${month.length})`)
  if (key === "settled_median_30d") {
    const amounts = month
      .filter((row) => row.kind === "settle")
      .map((row) => row.amount_minor)
    return finish(`медиана(${amounts.join(", ") || "нет исполнений"})`)
  }
  if (key === "outstanding_reserved_minor") {
    const open = new Map<string, Envelope>()
    for (const row of history) {
      const id = JSON.stringify([row.account_id, row.instruction_id])
      if (row.kind === "reserve") open.set(id, row)
      if (row.kind === "release" || row.kind === "settle") open.delete(id)
    }
    return finish(amountSum([...open.values()]))
  }
  if (key.startsWith("minutes_since_")) {
    const kind =
      key === "minutes_since_cash_inflow"
        ? "cash_inflow"
        : "credit_limit_released"
    const last = month.findLast((row) => row.kind === kind)
    return finish(
      last
        ? `(${candidate.at} − ${last.at}) в секундах ÷ 60`
        : `В окне нет ${kind}`
    )
  }
  const kind = totalKinds[key] ?? "cash_inflow"
  const type = totalKinds[key] ? null : key.replace(/_inflow_24h$/, "")
  const rows = month.filter(
    (row) =>
      micros(row.at) >= at - day &&
      row.kind === kind &&
      (type === null ||
        (row.payload?.inflow_type === undefined
          ? "unknown"
          : row.payload.inflow_type) === type)
  )
  return finish(
    key.includes("_count_")
      ? `Число записей ${kind} в окне (${rows.length})`
      : amountSum(rows)
  )
}
