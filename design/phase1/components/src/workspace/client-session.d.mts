import type { Snapshot } from "../../../refined/transfer-state.mjs"
export type Recipient = {
  id: string
  name: string
  initials: string
  account: string
}
export type Draft = { recipientId: string; amount: string; note: string }
export type Operation = {
  receiptId?: string
  recipientAccount?: string
  direction?: "incoming" | "outgoing"
  id: string
  recipient: string
  amountMinor: number
  stage: Snapshot["stage"] | "processing"
  date: string
  note: string
}
export type ClientSnapshot = {
  transfer: Snapshot
  draft: Draft
  operations: Operation[]
}
export const recipients: readonly Recipient[]
export function createClientSession(): {
  submit(
    outcome?: "allow" | "confirmation" | "cooling" | "declined" | "error"
  ): void
  getSnapshot(): ClientSnapshot
  updateDraft(changes: Partial<Draft>): void
  review(): void
  check(
    outcome?: "allow" | "confirmation" | "cooling" | "declined" | "error"
  ): void
  confirm(): void
  cancel(): void
  recover(): void
  edit(): void
  advanceTime(): void
  startNew(recipientId?: string): boolean
}
