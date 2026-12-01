export type AnalysisFilters = {
  from?: string
  to?: string
  amountMinRub?: string
  amountMaxRub?: string
  scenario?: string
  decision?: string
}
export type Counts = { tp: number; fp: number; fn: number; tn: number }
export type Outcome = {
  counts: Counts
  alerts: number
  unknown_labels: number
  rates: {
    precision: number | null
    recall: number | null
    false_positive_rate: number | null
  }
  denominators: {
    precision: number
    recall: number
    false_positive_rate: number
  }
}
export type RunSummary = {
  run_id: string
  generator: string | null
  data_role: string | null
  config: Record<string, unknown>
  attempts: number
  fraud_attempts: number
  unknown_labels: number
  amount_minor_total: number
  days: Record<string, number>
  amount_buckets: {
    min_minor: number
    max_minor: number | null
    count: number
  }[]
  metrics: { rules: Outcome }
}
export type Comparison = {
  left: RunSummary
  right: RunSummary
  compatible: { generator: boolean; filter_basis: boolean }
  paired_events: boolean
  filters: Record<string, unknown>
  warnings: string[]
}
export type Passport = {
  run_id: string
  state: string
  configured: Record<string, unknown>
  actual: {
    attempts: number
    fraud_attempts: number
    unknown_labels: number
    by_scenario: Record<string, number>
    by_legitimate_kind: Record<string, number>
    amount_minor_total: number
    period: { from: string | null; to: string | null }
    unknown_signals: Record<string, number>
    episodes: number
  }
  manifest: Record<string, unknown>
  checks: {
    complete: boolean
    hash_valid: boolean
    hash_scope: "events_truth_assessments" | "events_only"
    hash_status: "verified" | "missing"
    aligned: boolean
    structure_valid: boolean
    problem_count: number
    problem_reasons: Record<string, number>
  }
  problem_events: { event_id: string; reason: string }[]
  problem_events_truncated: boolean
  warnings: string[]
}
export type EventRow = {
  position: number
  event: {
    event_id: string
    occurred_at: string
    money: { amount_minor: string }
    source_account_id: string
    target_account_id: string
    recipient_new: boolean | null
    device_changed: boolean | null
    [key: string]: unknown
  }
  truth: {
    is_fraud: boolean | null
    scenario: string
    episode_id: string | null
    legitimate_kind: string | null
  }
  assessment: {
    rules: {
      flagged: boolean
      score: number
      reasons: { rule_id: string; condition?: string }[]
      unknown_signals?: string[]
    }
    model_score?: number | null
    model_flagged?: boolean | null
    features?: Record<string, number>
    [key: string]: unknown
  }
  payment_id: string | null
}
export type EventPage = {
  run_id: string
  total: number
  selected: number
  offset: number
  limit: number
  filters: Record<string, unknown>
  rows: EventRow[]
}
export type EventDetail = EventRow & {
  context: { previous: EventRow[]; next: EventRow[] }
}
export type Episode = {
  run_id: string
  episode_id: string
  rows: EventRow[]
  prior_observations: EventRow[]
  truth_scope: string
}
export type SandboxResult = {
  run_id: string
  basis: string
  original: Outcome
  variant: Outcome
  by_group: Record<string, { original: Outcome; variant: Outcome }>
  changed: {
    total: number
    rows: {
      event_id: string
      position: number
      before: boolean
      after: boolean
    }[]
    truncated: boolean
  }
  source_config: Record<string, unknown>
  variant_config: Record<string, unknown>
  warnings: string[]
  observation_projection?: {
    source_events_sha256: string
    masked_signals: string[]
    recomputed_features: boolean
  }
  threshold_curve: ({ threshold: number } & Outcome)[] | null
}
export type SandboxJob = {
  id: string
  state:
    "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted"
  run_id: string
  input_version: string
  source_sha256: string
  config: Record<string, unknown>
  result: SandboxResult | null
  error: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  retry_of: string | null
  resource_usage: { elapsed_ms: number; rows_evaluated: number } | null
}
export type QueueResult = {
  run_id: string
  unit: string
  capacity: number
  order: string
  alert_basis: string
  cutoff: string | null
  arrived: number
  available_alerts: number
  reviewed: number
  fraud_episodes_found: number
  fraud_episodes_arrived: number
  episode_recall: number | null
  false_reviews: number
  unknown_review_labels: number
  unknown_episodes_arrived: number
  unknown_episodes_reviewed: number
  unknown_unlinked_rows: number
  missed_fraud_episodes: number
  usefulness_by_capacity: {
    capacity: number
    reviews: number
    fraud_episodes_found: number
    unknown_episodes_reviewed: number
  }[]
  rows_truncated: boolean
  rows: {
    event_id: string
    position: number
    occurred_at: string
    episode_id: string | null
    is_fraud: boolean | null
  }[]
  warnings: string[]
}
export type ObservedGraph = {
  run_id: string
  focus_event_id: string
  selected: number
  total_local_events: number
  total_nodes: number
  total_edges: number
  omitted_nodes: number
  omitted_edges: number
  basis: string
  nodes: { id: string; incoming: number; outgoing: number }[]
  edges: {
    source: string
    target: string
    count: number
    amount_minor_total: number
    event_ids: string[]
    truncated: boolean
  }[]
}
