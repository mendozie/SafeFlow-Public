import type {
  AnalysisFilters,
  Comparison,
  Episode,
  EventDetail,
  EventPage,
  ObservedGraph,
  Passport,
  QueueResult,
  SandboxResult,
} from "./lab-analysis"

type ReportInput = {
  generatedAt: string
  comparison: Comparison
  passport: Passport
  filters: AnalysisFilters
  eventPage: EventPage | null
  selectedEvent: EventDetail | null
  pairedEvent: EventDetail | null
  episode: Episode | null
  sandbox: SandboxResult | null
  sandboxDirty: boolean
  queue: QueueResult | null
  graph: ObservedGraph | null
}

/** Serialize only saved measurements and the current analysis selection. */
export function buildLabReport(input: ReportInput) {
  const {
    comparison,
    passport,
    eventPage,
    selectedEvent,
    pairedEvent,
    episode,
    sandbox,
    queue,
    graph,
  } = input
  const left = comparison.left
  const right = comparison.right
  return {
    version: "lab.analysis.report.v1",
    generated_at: input.generatedAt,
    run_ids: [left.run_id, right.run_id],
    filters: input.filters,
    paired_events: comparison.paired_events,
    source_manifest: passport.manifest,
    passport,
    source_config: { left: left.config, right: right.config },
    chart_sources: {
      time: { left: left.days, right: right.days },
      amount: { left: left.amount_buckets, right: right.amount_buckets },
      rules: { left: left.metrics.rules, right: right.metrics.rules },
    },
    measured_differences: {
      attempts: right.attempts - left.attempts,
      fraud_attempts: right.fraud_attempts - left.fraud_attempts,
      amount_minor_total: right.amount_minor_total - left.amount_minor_total,
      alerts: right.metrics.rules.alerts - left.metrics.rules.alerts,
      false_alerts:
        right.metrics.rules.counts.fp - left.metrics.rules.counts.fp,
      missed_fraud_attempts:
        right.metrics.rules.counts.fn - left.metrics.rules.counts.fn,
    },
    selection: {
      event_id: selectedEvent?.event.event_id ?? null,
      paired_event_id: pairedEvent?.event.event_id ?? null,
      episode_id: episode?.episode_id ?? null,
    },
    event_page: eventPage
      ? {
          selected: eventPage.selected,
          offset: eventPage.offset,
          limit: eventPage.limit,
          included_rows: eventPage.rows.length,
          rows: eventPage.rows,
          all_rows_exported: eventPage.rows.length === eventPage.selected,
        }
      : null,
    selected_event: selectedEvent,
    paired_event: pairedEvent,
    selected_episode: episode,
    sandbox,
    sandbox_parameters_changed_since_result: input.sandboxDirty,
    queue,
    graph,
    limitations: [
      ...(!comparison.paired_events ? ["not_paired_events"] : []),
      ...comparison.warnings,
      ...passport.warnings,
      ...(sandbox?.warnings ?? []),
      ...(input.sandboxDirty
        ? ["sandbox_parameters_changed_since_result"]
        : []),
      ...(queue?.warnings ?? []),
      ...(eventPage && eventPage.rows.length < eventPage.selected
        ? ["event_table_page_only"]
        : []),
    ],
    interpretation_scope:
      "Measured differences describe these saved synthetic runs and selected filters; they do not establish a causal effect or real-bank quality.",
  }
}
