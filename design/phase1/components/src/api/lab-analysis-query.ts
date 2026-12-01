import type { AnalysisFilters } from "./lab-analysis"

/** A single query for the charts, event table, and CSV export. */
export function analysisQuery(filters: AnalysisFilters = {}): URLSearchParams {
  const params = new URLSearchParams()
  if (filters.from && filters.to && filters.from > filters.to)
    throw new Error("Начальная дата позже конечной даты.")
  if (filters.from) params.set("from", `${filters.from}T00:00:00.000Z`)
  // Saved Python timestamps retain microseconds, including the final millisecond.
  if (filters.to) params.set("to", `${filters.to}T23:59:59.999999Z`)
  const money = [filters.amountMinRub, filters.amountMaxRub].map((raw) => {
    if (raw === undefined || raw === "") return null
    const value = Number(raw)
    if (
      !Number.isFinite(value) ||
      value < 0 ||
      !/^\d+(?:\.\d{1,2})?$/.test(String(raw))
    )
      throw new Error(
        "Укажите неотрицательную сумму в рублях с точностью до копеек."
      )
    return Math.round(value * 100)
  })
  if (money[0] !== null && money[1] !== null && money[0] > money[1])
    throw new Error("Минимальная сумма больше максимальной.")
  if (money[0] !== null) params.set("amount_min_minor", String(money[0]))
  if (money[1] !== null) params.set("amount_max_minor", String(money[1]))
  if (filters.scenario) params.set("scenario", filters.scenario)
  if (filters.decision) params.set("decision", filters.decision)
  return params
}

export function nextComparisonSelection<
  T extends {
    left: string
    right: string
    filters: AnalysisFilters
    revision?: number
  },
>(current: T, side: "left" | "right", value: string): T & { revision: number } {
  return { ...current, [side]: value, revision: (current.revision || 0) + 1 }
}
