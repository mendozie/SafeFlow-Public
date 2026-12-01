export type CreditKind = "purchase" | "transfer" | "cash"
export type CreditOperation = {
  id: string
  kind: CreditKind
  amount_minor: string
  fee_minor: string
  state: string
  created_at: string
  target: string | null
  merchant: string | null
  deadline: string | null
  not_before: string | null
  assessment: Record<string, unknown> | null
  allowed_actions: string[]
  refunded_minor?: string
}
export type CreditStatement = {
  id: string
  period_start: string
  period_end: string
  created_at: string
  due_at: string
  principal_minor: string
  interest_minor: string
  fees_minor: string
  minimum_due_minor: string
  remaining_due_minor: string
  grace_payoff_minor: string
}
export type CreditEntry = {
  id: string
  kind: string
  created_at: string
  amount_minor: string
  operation_id?: string | null
  component?: string
}
export type CreditCard = {
  id: string
  account: string
  world: string
  world_clock: string
  terms_version: string
  status: string
  limit_minor: string
  increase_offers_minor: string[]
  cash_position_minor: string
  released_limit_minor: string
  pending_limit_minor: string
  available_at: string | null
  available_minor: string
  reserved_minor: string
  principal_minor: string
  interest_minor: string
  conditional_interest_minor: string
  fees_minor: string
  minimum_due_minor: string
  grace_payoff_minor: string
  full_payoff_minor: string
  overdue_minor: string
  due_at: string | null
  operations: CreditOperation[]
  statements: CreditStatement[]
  entries: CreditEntry[]
}
export type CreditQuote = {
  amount_minor: string
  fee_minor: string
  total_minor: string
  operation_kind: CreditKind
  available_minor: string
  grace_eligible: boolean
  annual_rate: string
}
export type CreditQuoteInput = {
  operation_kind: CreditKind
  amount_minor: string
  target?: string
}
export type CreditCommand = {
  command:
    | "accept"
    | "increase"
    | "spend"
    | "repay"
    | "confirm"
    | "cancel"
    | "refund"
    | "freeze"
    | "unfreeze"
    | "close"
  amount_minor?: string
  limit_minor?: string
  operation_kind?: CreditKind
  target?: string
  operation_id?: string
  merchant?: string
}
export type CreditPending = { path: string; body: Record<string, string> }
