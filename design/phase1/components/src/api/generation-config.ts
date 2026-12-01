export type GenerationConfig = {
  n: number
  seed: number
  fraud_ratio: string
  duration_days: number
  clients: number
  fraud_scenario: "mixed" | "ato" | "social_engineering"
  ato_fraction: string | null
}

export function fractionFromPercent(raw: string): string | null {
  const value = raw.trim()
  if (!value) return null
  if (!/^\d+(?:\.\d{1,2})?$/.test(value) || Number(value) > 100)
    throw new Error("Укажите долю ATO от 0 до 100% с точностью до 0,01%.")
  const [integer, fractional = ""] = value.split(".")
  const units = Number(integer) * 100 + Number(fractional.padEnd(2, "0"))
  if (units === 10000) return "1"
  return `0.${String(units).padStart(4, "0")}`.replace(/0+$/, "").replace(/\.$/, "")
}

export function percentFromFraction(value: string | null): string {
  return value === null ? "" : String(Math.round(Number(value) * 10000) / 100)
}

export function plannedMechanisms(config: Pick<GenerationConfig, "n" | "fraud_ratio" | "fraud_scenario" | "ato_fraction">): { fraud: number; ato: number | null; app: number | null } {
  const fraud = Math.floor(config.n * Number(config.fraud_ratio) + 0.5)
  if (config.fraud_scenario === "ato") return { fraud, ato: fraud, app: 0 }
  if (config.fraud_scenario === "social_engineering") return { fraud, ato: 0, app: fraud }
  if (config.ato_fraction === null) return { fraud, ato: null, app: null }
  const ato = Math.floor(fraud * Number(config.ato_fraction) + 0.5)
  return { fraud, ato, app: fraud - ato }
}

export function applyBuiltinScenario(current: GenerationConfig, scenario: GenerationConfig["fraud_scenario"]): GenerationConfig {
  return { ...current, fraud_scenario: scenario, ato_fraction: scenario === "mixed" ? "0.5" : null }
}

export function copyGenerationConfig(source: Record<string, unknown>, fallback: GenerationConfig): GenerationConfig {
  const next = { ...fallback }
  for (const key of ["n", "seed", "duration_days", "clients"] as const)
    if (typeof source[key] === "number") next[key] = source[key]
  if (typeof source.fraud_ratio === "string") next.fraud_ratio = source.fraud_ratio
  if (source.fraud_scenario === "mixed" || source.fraud_scenario === "ato" || source.fraud_scenario === "social_engineering") {
    next.fraud_scenario = source.fraud_scenario
    next.ato_fraction = source.fraud_scenario === "mixed" && typeof source.ato_fraction === "string" ? source.ato_fraction : null
  }
  return next
}
