export type ReleaseCapabilities = {
  private_compute?: boolean
  world_writes?: boolean
  sandbox_rules?: boolean
  engineering_world_ids?: string[]
  engineering_run_ids?: string[]
  frozen_world_ids?: string[]
  frozen_run_ids?: string[]
}

export function accountWriteAllowed(
  account: { writable?: boolean } | null | undefined
) {
  return account?.writable === true
}

export function releaseActions(
  caps: ReleaseCapabilities | null | undefined,
  world: string,
  run: string,
  runWorld?: string | null
) {
  const privateCompute = caps?.private_compute === true
  const frozenScopeKnown =
    Array.isArray(caps?.frozen_world_ids) && Array.isArray(caps?.frozen_run_ids)
  const worldWritable =
    frozenScopeKnown && !!world && !caps.frozen_world_ids!.includes(world)
  const runWritable =
    frozenScopeKnown &&
    !!run &&
    !caps.frozen_run_ids!.includes(run) &&
    (runWorld === null ||
      (typeof runWorld === "string" &&
        !!runWorld &&
        !caps.frozen_world_ids!.includes(runWorld)))
  const runWrite =
    runWritable &&
    (privateCompute ||
      (caps?.sandbox_rules === true &&
        caps.engineering_run_ids?.includes(run) === true))
  return {
    privateCompute,
    worldWrite:
      worldWritable &&
      (privateCompute ||
        (caps?.world_writes === true &&
          caps.engineering_world_ids?.includes(world) === true)),
    runWrite,
    sandboxRules: runWrite,
  }
}

export function savedModelDescription(
  model: {
    features_version?: string | null
    model_status?: string
    feasible: boolean | null
    threshold: number | null
    reload_verified: boolean
  },
  metadataOnly = false
) {
  const threshold =
    model.feasible === false
      ? "Допустимый порог не найден."
      : model.threshold === null
        ? "Порог не указан."
        : `Сохранённый порог score: ${model.threshold}.${model.feasible === null ? " Его допустимость в descriptor не указана." : ""}`
  const reload = metadataOnly
    ? "В этом режиме загрузка модели не выполнялась; показаны сохранённые метаданные."
    : model.reload_verified
      ? "Повторная загрузка проверена."
      : "Повторная загрузка не подтверждена."
  return `${model.features_version ?? "Версия входов не указана"}. ${threshold} ${reload}`
}
