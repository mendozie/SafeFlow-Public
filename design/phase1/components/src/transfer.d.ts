// Describes the existing demo module; no new banking logic.
declare module "*refined/transfer-state.mjs" {
  export interface Snapshot {
    stage:
      | "details"
      | "review"
      | "confirmation"
      | "cooling"
      | "settled"
      | "cancelled"
      | "declined"
      | "error"
    amount: string
    note: string
    confirmed: boolean
    error: string
    total: number
    reserved: number
    available: number
    minor?: number
  }
  export function createTransfer(balance?: {total?: number; reserved?: number}): {
    readonly snapshot: Snapshot
    next(amount: string, note?: string): void
    check(result?: "allow" | "confirmation" | "cooling" | "declined" | "error"): void
    confirm(): void
    cancel(): void
    recover(): void
    advanceTime(): void
    edit(): void
  }
}
