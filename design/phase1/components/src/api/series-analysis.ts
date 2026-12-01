export type SeriesRun = {
  id: string
  state: string
  config: {
    seed: number
    series_id?: string
    series_plan?: {
      parameter: string
      values: (string | number)[]
      seeds: number[]
    }
    fraud_ratio?: string
    clients?: number
    duration_days?: number
  }
  metrics?: {
    rules?: { fraud_rows: number; recall: number; confusion_matrix: number[][] }
  }
}
export type SeriesGroup = {
  value: string | number
  planned: number
  completed: number
  runIds: string[]
  recallRange: [number, number] | null
  falseAlertsRange: [number, number] | null
}
export function summarizeSeries(
  runs: SeriesRun[],
  seriesId: string
): { parameter: string; groups: SeriesGroup[]; complete: boolean } {
  const own = runs.filter((run) => run.config.series_id === seriesId)
  const plan = own[0]?.config.series_plan
  if (!plan || !plan.values.length || !plan.seeds.length)
    throw new Error("План серии недоступен.")
  const groups = plan.values.map((value) => {
    const matching = own.filter(
      (run) =>
        String((run.config as Record<string, unknown>)[plan.parameter]) ===
        String(value)
    )
    const completed = matching.filter(
      (run) => run.state === "succeeded" && run.metrics?.rules
    )
    const recalls = completed
      .filter((run) => (run.metrics?.rules?.fraud_rows ?? 0) > 0)
      .map((run) => run.metrics!.rules!.recall)
    const falseAlerts = completed.map(
      (run) => run.metrics!.rules!.confusion_matrix[0][1]
    )
    return {
      value,
      planned: plan.seeds.length,
      completed: completed.length,
      runIds: matching.map((run) => run.id),
      recallRange: recalls.length
        ? ([Math.min(...recalls), Math.max(...recalls)] as [number, number])
        : null,
      falseAlertsRange: falseAlerts.length
        ? ([Math.min(...falseAlerts), Math.max(...falseAlerts)] as [
            number,
            number,
          ])
        : null,
    }
  })
  return {
    parameter: plan.parameter,
    groups,
    complete: groups.every((group) => group.completed === group.planned),
  }
}
