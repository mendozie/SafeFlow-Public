type Saved = { id: string; created_at: string | null; updated_at: string }
export function mergeSavedRuns<T extends Saved>(
  current: T[],
  incoming: T[]
): T[] {
  const byId = new Map(current.map((row) => [row.id, row]))
  for (const row of incoming) {
    const old = byId.get(row.id)
    if (!old || Date.parse(row.updated_at) >= Date.parse(old.updated_at))
      byId.set(row.id, row)
  }
  return [...byId.values()].sort(
    (a, b) =>
      Date.parse(b.created_at ?? b.updated_at) -
        Date.parse(a.created_at ?? a.updated_at) || b.id.localeCompare(a.id)
  )
}
type ConfusionMatrix = [[number, number], [number, number]]

function savedConfusionMatrix(value: unknown): ConfusionMatrix | null {
  if (
    !Array.isArray(value) ||
    value.length !== 2 ||
    [value[0], value[1]].some(
      (row) =>
        !Array.isArray(row) ||
        row.length !== 2 ||
        [row[0], row[1]].some(
          (count: unknown) =>
            typeof count !== "number" ||
            !Number.isSafeInteger(count) ||
            count < 0
        )
    )
  )
    return null
  const matrix: ConfusionMatrix = [
    [value[0][0], value[0][1]],
    [value[1][0], value[1][1]],
  ]
  if (
    !Number.isSafeInteger(matrix.flat().reduce((sum, count) => sum + count, 0))
  )
    return null
  return matrix
}

export function measuredRates(value: unknown) {
  const matrix = savedConfusionMatrix(value)
  if (!matrix) return { precision: null, recall: null, fpr: null }
  const [[tn, fp], [fn, tp]] = matrix
  return {
    precision: tp + fp ? tp / (tp + fp) : null,
    recall: tp + fn ? tp / (tp + fn) : null,
    fpr: tn + fp ? fp / (tn + fp) : null,
  }
}

export type SavedMetricView = {
  id: string
  rows: number
  fraud_rows: number
  flagged_rows: number
  average_precision: number | null
  confusion_matrix: ConfusionMatrix
  counts_source: "saved" | "matrix"
  counts_mismatch: boolean
}
export type SavedMetricsView = {
  detectors: SavedMetricView[]
  unreadable: string[]
  quality_status: string | null
  format: "empty" | "readable" | "unreadable"
}

export function normalizeSavedMetrics(value: unknown): SavedMetricsView {
  const result: SavedMetricsView = {
    detectors: [],
    unreadable: [],
    quality_status: null,
    format: "empty",
  }
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    result.format = "unreadable"
    return result
  }
  const payload = value as Record<string, unknown>
  result.quality_status =
    typeof payload.quality_status === "string" && payload.quality_status.trim()
      ? payload.quality_status
      : null
  const candidates = Object.hasOwn(payload, "confusion_matrix")
    ? [["saved", payload] as const]
    : ["rules", "ml", "hybrid"]
        .filter((id) => Object.hasOwn(payload, id))
        .map((id) => [id, payload[id]] as const)
  for (const [id, candidate] of candidates) {
    const raw =
      candidate && typeof candidate === "object" && !Array.isArray(candidate)
        ? (candidate as Record<string, unknown>)
        : null
    const matrix = savedConfusionMatrix(raw?.confusion_matrix)
    if (!matrix) {
      result.unreadable.push(id)
      continue
    }
    const [[tn, fp], [fn, tp]] = matrix
    const counts = {
      rows: tn + fp + fn + tp,
      fraud_rows: fn + tp,
      flagged_rows: fp + tp,
    }
    const suppliedCounts = Object.entries(counts)
    result.detectors.push({
      id,
      ...counts,
      confusion_matrix: matrix,
      average_precision:
        typeof raw?.average_precision === "number" &&
        Number.isFinite(raw.average_precision) &&
        raw.average_precision >= 0 &&
        raw.average_precision <= 1
          ? raw.average_precision
          : null,
      counts_source: suppliedCounts.every(
        ([name, count]) => raw?.[name] === count
      )
        ? "saved"
        : "matrix",
      counts_mismatch: suppliedCounts.some(
        ([name, count]) =>
          raw && Object.hasOwn(raw, name) && raw[name] !== count
      ),
    })
  }
  result.format = result.detectors.length
    ? "readable"
    : result.unreadable.length ||
        Object.keys(payload).some((key) => key !== "quality_status")
      ? "unreadable"
      : "empty"
  return result
}
