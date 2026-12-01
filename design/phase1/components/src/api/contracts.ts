export type User = {
  id: string
  username: string
  roles: ("client" | "analyst" | "researcher")[]
}
export type Session = {
  authenticated: boolean
  user: User | null
  registration_available?: boolean
  demo_access_path?: string
}
export type Account = {
  id: string
  name: string
  world: string
  world_name: string
  world_clock?: string
  kind: "primary" | "savings"
  balance_minor: string
  reserved_minor: string
  available_minor: string
  writable?: boolean
  write_restriction?: string | null
}
export type Recipient = {
  id: string
  name: string
  owner_username?: string
  owner_name: string
  own: boolean
}
export type Payment = {
  id: string
  source: string
  target: string
  source_name: string
  target_name: string
  amount_minor: string
  fee_minor: string
  note: string
  state:
    | "screening"
    | "awaiting_confirmation"
    | "cooling_off"
    | "ready"
    | "processing"
    | "settled"
    | "declined"
    | "cancelled"
    | "expired"
    | "failed"
  created_at: string
  login_context?: { decision_at?: string; logical_at?: string } | null
  deadline: string | null
  not_before: string | null
  confirmed_at: string | null
  allowed_actions: ("confirm" | "cancel")[]
  assessment: Record<string, unknown> | null
  policy: Record<string, unknown> | null
  journal: { kind: string; at: string; payload: Record<string, unknown> }[]
}
