declare module "*refined/lab-state.mjs" {
  export interface LabConfig {
    events: number
    fraudPercent: number
    seed: number
    calibration: boolean
  }
  export type LabOutcome = "completed" | "failed" | "interrupted"
  export type LabStatus =
    | "queued"
    | "running"
    | "cancel_requested"
    | "cancelled"
    | "failed"
    | "interrupted"
    | "completed"
  export type LabStage =
    | "queued"
    | "preparing"
    | "training"
    | "evaluating"
    | "completed"
    | "cancelled"
    | "failed"
    | "interrupted"
  export interface LabRun {
    id: string
    config: LabConfig & { split: number[] }
    status: LabStatus
    stage: LabStage
    modelStatus: "unverified"
    hasResults: boolean
    outcome: LabOutcome
    dataset?: string
  }
  export interface LabSnapshot {
    draft: LabConfig
    outcome: LabOutcome
    runs: LabRun[]
    sequence: number
  }
  export function createLabSession(config: LabConfig): {
    getSnapshot(): LabSnapshot
    updateDraft(config: LabConfig, outcome?: LabOutcome): void
    start(config?: LabConfig, outcome?: LabOutcome): LabRun
    requestCancellation(): void
    subscribe(
      callback: (snapshot: LabSnapshot, kind: "draft" | "run") => void
    ): () => void
  }
}

declare module "*workspace/lab-comparison.mjs" {
  export type DetectorId = "rules" | "ml" | "hybrid"
  export interface ThresholdSummary {
    tp: number
    fp: number
    fn: number
    tn: number
    total: number
    positives: number
    negatives: number
    predictedPositive: number
    precision: number
    recall: number
  }
  export interface Evaluation {
    id: string
    title: string
    labels: number[]
    scores: Record<DetectorId, number[]>
  }
  export interface DetectorResult extends ThresholdSummary {
    id: DetectorId
    threshold: number
    ap: number
    points: (ThresholdSummary & { threshold: number })[]
  }
  export const DEMO_DETECTORS: readonly {
    id: DetectorId
    name: string
    description: string
    color: string
    tint: string
    short: string
  }[]
  export function createDemonstrationEvaluation(): Evaluation
  export function compareDetectors(
    evaluation: Evaluation,
    options?: {
      selectedIds?: DetectorId[]
      thresholds?: Partial<Record<DetectorId, number>>
    }
  ): DetectorResult[]
  export function summarizeAtThreshold(
    labels: number[],
    scores: number[],
    threshold: number
  ): ThresholdSummary
}
