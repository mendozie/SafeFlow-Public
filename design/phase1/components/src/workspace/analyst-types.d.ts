// Types for the existing presentation model. Payment and detector logic stay in the source module.
declare module "*refined/analyst-state.mjs" {
  export type AnalystVerdict = "suspicious" | "legitimate" | "needs_data"
  export type AnalystFilter = "all" | "new" | "reviewed"
  export type AnalystRiskKind = "danger" | "warning" | "neutral"

  export interface AnalystConclusion {
    verdict: AnalystVerdict
    note: string
  }

  export interface AnalystDraft {
    verdict: AnalystVerdict | ""
    note: string
  }

  export interface AnalystCase {
    id: string
    recipient: string
    initials: string
    amountMinor: number
    time: string
    score: number
    risk: string
    riskKind: AnalystRiskKind
    payment: "awaiting_confirmation" | "cooling" | "executed" | "declined"
    paymentLabel: string
    paymentDetail: string
    policy: string
    policyAction: "confirmation" | "cooling" | "allow" | "decline"
    analystStatus: "new" | "reviewed"
    conclusion: AnalystConclusion | null
    history: AnalystConclusion[]
  }

  export interface AnalystSnapshot {
    cases: AnalystCase[]
    selectedId: string
    view: "queue" | "detail"
    query: string
    filter: AnalystFilter
    queueScroll: number
    drafts: Record<string, AnalystDraft>
  }

  export const verdictLabels: Readonly<Record<AnalystVerdict, string>>
  export function createAnalystReview(): {
    getState(): AnalystSnapshot
    getQueue(): AnalystCase[]
    setQuery(query: string): void
    setFilter(filter: AnalystFilter): void
    returnToQueue(): void
    openCase(id: string, options?: { scrollTop?: number }): boolean
    updateDraft(id: string, changes: Partial<AnalystDraft>): boolean
    saveConclusion(id: string): { ok: true } | { ok: false; error: string }
  }
}
