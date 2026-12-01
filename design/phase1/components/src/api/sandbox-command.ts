export type SandboxInput = {basis: "rules" | "ml" | "hybrid"; amount: string; velocity: string; threshold: string; enabled: string[]; hiddenSignals: string[]}
export function sandboxBody(input: SandboxInput) {
  const amount = Number(input.amount), velocity = Number(input.velocity), threshold = Number(input.threshold)
  if(input.basis !== "ml" && (!input.amount.trim() || !Number.isFinite(amount) || amount <= 0 || !Number.isInteger(velocity) || velocity < 1)) throw new Error("Укажите положительную сумму и целое число попыток за час.")
  if(input.basis !== "rules" && (!input.threshold.trim() || !Number.isFinite(threshold) || threshold < 0 || threshold > 1)) throw new Error("Укажите порог от 0 до 1.")
  return {basis: input.basis, rules: input.basis === "ml" ? null : {enabled: input.enabled, amount_threshold_rub: amount, velocity_count_1h: velocity}, threshold: input.basis === "rules" ? null : threshold, hidden_signals: input.basis === "rules" ? input.hiddenSignals : []}
}
