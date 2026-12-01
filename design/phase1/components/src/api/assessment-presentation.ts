export function qualityLabel(status: unknown): string {
  const labels: Record<string, string> = {
    quality_target_not_met: "Цель качества не достигнута",
    target_not_met: "Цель качества не достигнута",
    development_passed: "Пройдены проверки разработки",
    quality_target_met: "Учебная цель качества достигнута",
  }
  return (typeof status === "string" && labels[status]) || "Качество не оценено"
}

const record = (value: unknown): Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
const strings = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : []
const reasonLabels: Record<string, string> = {
  model_risk: "Скор модели достиг порога дополнительной проверки",
  new_device_unusual: "Новое устройство, новый получатель и нетипичная сумма",
  credit_fast_depletion:
    "Быстрое расходование кредитных средств новому получателю",
  released_credit_unusual:
    "Нетипичная сумма после освобождения кредитного лимита",
  repeated_declines_velocity: "Серия попыток после нескольких отказов",
  topup_fast_depletion: "Нетипичный перевод после пополнения со своего счёта",
  new_recipient_velocity:
    "Нетипичная сумма новому получателю после серии переводов",
}

type AssessmentReason = {
  code: string
  title: string
  comparison: string
  matched: boolean | null
  detail: string
  actual: Record<string, unknown>
  raw: unknown
}
const number = (value: unknown) =>
    typeof value === "number" && Number.isFinite(value) ? value : null
export function modelComparison(assessment: Record<string, unknown>) {
  const format = (value: number) => value.toFixed(6).replace(".", ",")
  const score = number(assessment.score) ?? number(assessment.model_score)
  const threshold = number(record(assessment.policy_config).threshold) ?? number(assessment.threshold)
  const matched = score !== null && threshold !== null ? score >= threshold : null
  const comparison = score !== null && threshold !== null
    ? `${format(score)} ${matched ? "≥" : "<"} ${format(threshold)}`
    : "Скор или порог не сохранён"
  return {score, threshold, matched, comparison}
}

export function assessmentReasons(
  assessment: Record<string, unknown>
): AssessmentReason[] {
  const rules = record(assessment.rules)
  const raw = Array.isArray(rules.reasons) ? rules.reasons : []
  const entries = [...raw, ...strings(assessment.reason_codes)]
  const seen = new Set<string>()
  return entries.flatMap<AssessmentReason>((entry) => {
    const saved = record(entry)
    const code =
      typeof entry === "string"
        ? entry
        : String(saved.rule_id ?? saved.id ?? "unknown")
    if (seen.has(code)) return []
    seen.add(code)
    if (code === "model_risk") {
      const {score, threshold, matched, comparison} = modelComparison(assessment)
      return [
        {
          code,
          title: "Скор модели выше порога проверки",
          comparison,
          matched,
          detail:
            "Сохранённый вывод модели сравнивается с порогом политики. Это условие дополнительной проверки. Вклады признаков рассчитываются отдельно по сохранённым входам и деревьям. Скор не является установленной вероятностью мошенничества.",
          actual: { score, threshold },
          raw: entry,
        },
      ]
    }
    const labels: Record<string, string> = {
      "new_recipient_device.v1": "Новое устройство и новый получатель",
      "new_recipient_amount.v1": "Крупная сумма новому получателю",
      "new_recipient_velocity.v1": "Серия переводов новому получателю",
    }
    const actual = record(saved.actual)
    const thresholds = record(saved.thresholds)
    const fields: Record<string, [string, string]> = {
      "new_recipient_amount.v1": ["amount_rub", "Сумма"],
      "new_recipient_device.v1": ["device_changed", "Смена устройства"],
      "new_recipient_velocity.v1": ["count_1h", "Попыток за час"],
    }
    const [field, label] = fields[code] ?? []
    const value = number(actual[field])
    const limit = number(thresholds[field])
    const recipient = number(actual.recipient_new)
    const recipientLimit = number(thresholds.recipient_new)
    const comparable =
      !!field &&
      value !== null &&
      limit !== null &&
      recipient !== null &&
      recipientLimit !== null
    const display = (n: number) =>
      `${n.toLocaleString("ru-RU", { maximumFractionDigits: 2 })}${field === "amount_rub" ? " ₽" : ""}`
    return [
      {
        code,
        title:
          reasonLabels[code] ??
          labels[code] ??
          "Сохранённое основание проверки",
        comparison: comparable
          ? `Новый получатель: ${recipient} ${recipient === recipientLimit ? "=" : "≠"} ${recipientLimit} · ${label}: ${display(value)} ${value >= limit ? "≥" : "<"} ${display(limit)}`
          : typeof saved.condition === "string"
            ? saved.condition
            : "Основание записано политикой",
        matched: comparable
          ? recipient === recipientLimit && value >= limit
          : null,
        detail: Object.keys(record(saved.actual)).length
          ? "Ниже показаны значения на момент проверки. Исходное условие и пороги доступны в технических данных."
          : "В записи сохранён код основания. Численные условия этого срабатывания не записаны; по текущим настройкам они не восстанавливаются.",
        actual,
        raw: entry,
      },
    ]
  })
}

export function matchesTeachingExample(
  payment: {
    id: string
    state: string
    confirmed_at: string | null
    assessment: Record<string, unknown> | null
    policy: Record<string, unknown> | null
  },
  expected: { id: string; snapshot: string; score: number; action: string; deployment: string }
) {
  const assessment = record(payment.assessment)
  return payment.id === expected.id &&
    assessment.input_snapshot_sha256 === expected.snapshot &&
    record(assessment.policy_config).deployment_hash === expected.deployment &&
    assessment.model_score === expected.score &&
    payment.policy?.action === expected.action &&
    payment.state === "settled" &&
    Boolean(payment.confirmed_at) === (expected.action === "confirm")
}

export function assessmentPresentation(assessment: Record<string, unknown>) {
  const isB179 = assessment.projector_version === "financial-prefix179.v1"
  const notEvaluated =
    assessment.financial_eligible === false ||
    (isB179 && assessment.model_status === "not_evaluated")
  const score = notEvaluated
    ? null
    : typeof assessment.score === "number" && Number.isFinite(assessment.score)
      ? assessment.score
      : assessment.model_score
  const hasScore = typeof score === "number" && Number.isFinite(score)
  const unknown = [
    ...strings(assessment.unknown_observations),
    ...strings(record(assessment.rules).unknown_signals),
  ]
  return {
    score: hasScore ? score.toFixed(6) : "Нет оценки",
    evaluation:
      assessment.financial_eligible === false
        ? "Не оценено: недостаточно средств"
        : hasScore
          ? "Сохранённая оценка модели"
          : "Модель не оценивала перевод",
    detector: String(
      assessment.detector ?? assessment.model_status ?? "Нет данных"
    ),
    quality: qualityLabel(assessment.quality_status),
    version: isB179
      ? "B179 · 179 признаков"
      : String(
          assessment.features_version ??
            assessment.projector_version ??
            "Не указана"
        ),
    scoreCaption: "Скор модели, не вероятность мошенничества",
    nativeSupport:
      assessment.native_support_status === "not_measured"
        ? "Качество на банковском потоке не измерено"
        : assessment.native_support_status === "NATIVE_DESCRIPTIVE_ONLY"
          ? "Только описательная проверка банковского потока"
          : isB179
            ? "Качество на банковском потоке не указано"
            : null,
    unknown: [...new Set(unknown)].map((name) =>
      name === "device_changed"
        ? "Смена устройства неизвестна"
        : `${name}: нет данных`
    ),
    reasons: strings(assessment.reason_codes).map(
      (code) => reasonLabels[code] ?? code
    ),
  }
}

export function assessmentAudit(assessment: Record<string, unknown>) {
  const config = record(assessment.policy_config)
  const snapshot = record(assessment.input_snapshot)
  const features = record(assessment.features179 ?? assessment.features)
  const savedText = (value: unknown) =>
    typeof value === "string" && value ? value : "Не указан"
  return {
    identifiers: {
      "Версия проектора": savedText(assessment.projector_version),
      "SHA-256 проектора": savedText(assessment.projector_hash),
      "SHA-256 модели": savedText(record(config.artifact).sha256),
      "SHA-256 конфигурации": savedText(config.deployment_hash),
      "SHA-256 протокола": savedText(config.protocol_hash),
      "SHA-256 snapshot": savedText(assessment.input_snapshot_sha256),
      "Схема snapshot": savedText(snapshot.schema),
    },
    sourceHashes: record(config.source_sha256),
    coverage: savedText(snapshot.coverage),
    historyEvents: Array.isArray(snapshot.history)
      ? snapshot.history.length
      : null,
    features,
    availableFeatures: Object.values(features).filter(
      (value) => typeof value === "number" && Number.isFinite(value)
    ).length,
    unknownFeatures: Object.entries(features)
      .filter(([, value]) => value === null)
      .map(([name]) => name),
  }
}

export type ClientAssessmentContext = {
  uncertain: boolean
  currentPaymentId?: string
}

export function clientTransferActions(input: {
  stage: string
  uncertain: boolean
  allowedActions?: readonly string[]
  requiresConfirmation: boolean
  terminal: boolean
}) {
  if (input.uncertain)
    return {
      submit: false,
      confirm: false,
      confirmIntent: false,
      cancel: false,
      recover: true,
      terminal: false,
    }
  return {
    submit: input.stage === "details",
    confirm:
      input.stage === "confirmation" &&
      input.allowedActions?.includes("confirm") === true,
    confirmIntent: input.stage === "cooling" && input.requiresConfirmation,
    cancel: input.allowedActions?.includes("cancel") === true,
    recover: input.stage === "error",
    terminal: input.terminal,
  }
}

function currentPaymentUncertain(
  id: string | undefined,
  context?: ClientAssessmentContext
) {
  return !!(
    context?.uncertain &&
    id !== undefined &&
    id === context.currentPaymentId
  )
}

export function clientOperationPresentation(
  operation: {
    id: string
    stage: string
    direction?: string
    statusLabel?: string
  },
  context?: ClientAssessmentContext
) {
  if (currentPaymentUncertain(operation.id, context))
    return {
      status: "Статус уточняется",
      statusKey: "error",
      moneyDetail:
        "Ответ на последний запрос не получен. Проверьте статус перевода, чтобы узнать результат операции.",
    }
  const incoming = operation.direction === "incoming"
  return {
    status:
      incoming && operation.stage === "settled"
        ? "Зачислено"
        : operation.statusLabel,
    statusKey: operation.stage,
    moneyDetail:
      operation.stage === "settled"
        ? incoming
          ? "Сумма зачислена на счёт."
          : "Сумма списана со счёта."
        : ["cancelled", "declined"].includes(operation.stage)
          ? "Деньги не списаны, резерв освобождён."
          : "Деньги ещё не списаны. Сумма зарезервирована на время обработки.",
  }
}

export function clientAssessmentPresentation(
  payment: {
    id?: string
    state: string
    assessment?: Record<string, unknown> | null
    policy?: Record<string, unknown> | null
    allowed_actions?: readonly string[]
    confirmed_at?: string | null
  },
  context?: ClientAssessmentContext
) {
  if (currentPaymentUncertain(payment.id, context))
    return {
      title: "Уточняем статус перевода",
      detail:
        "Ответ на последний запрос не получен. Результат операции пока неизвестен.",
      nextAction:
        "Нажмите «Проверить статус», чтобы получить ответ банка. Не создавайте повторный перевод до уточнения результата.",
      reasons: [],
    }
  const assessment = record(payment.assessment)
  const canConfirm = payment.allowed_actions?.includes("confirm") === true
  const canCancel = payment.allowed_actions?.includes("cancel") === true
  const clientReasons: Record<string, string> = {
    model_risk: "Банк назначил дополнительную проверку параметров перевода.",
    new_device_unusual:
      "Устройство, сумма и получатель отличаются от привычных переводов.",
    credit_fast_depletion:
      "Кредитные средства быстро переводятся новому получателю.",
    released_credit_unusual:
      "После восстановления кредитного лимита задана нетипичная сумма.",
    repeated_declines_velocity:
      "За короткое время было несколько попыток и отказов.",
    topup_fast_depletion:
      "После пополнения со своего счёта задан нетипичный перевод новому получателю.",
    new_recipient_velocity:
      "После серии переводов задана нетипичная сумма новому получателю.",
  }
  const reasons = strings(assessment.reason_codes)
    .map((code) => clientReasons[code])
    .filter((reason): reason is string => !!reason)
  let title = "Перевод обрабатывается"
  let detail = "Банк обрабатывает распоряжение."
  let nextAction =
    "Обновите состояние операции. Не создавайте повторный перевод, пока результат не известен."
  if (assessment.financial_eligible === false) {
    title = "Недостаточно средств"
    detail = "Доступной суммы не хватило для перевода."
    nextAction = "Проверьте доступный остаток и сумму перед новым переводом."
  } else if (payment.state === "awaiting_confirmation") {
    title = "Проверьте перевод"
    detail =
      "Банк запросил дополнительное подтверждение. Это не означает, что мошенничество установлено."
    if (canConfirm)
      nextAction =
        "Сверьте получателя и сумму. Подтвердите только свой перевод."
  } else if (payment.state === "cooling_off") {
    title = "Перевод на паузе"
    detail =
      "Деньги пока в резерве. Перевод может продолжиться после окончания паузы."
    nextAction =
      canConfirm &&
      payment.policy?.requires_confirmation === true &&
      !payment.confirmed_at
        ? "Сверьте получателя и сумму. Подтвердите только свой перевод. Подтверждение не сокращает паузу."
        : "Дождитесь окончания паузы и обновления статуса."
  } else if (payment.state === "settled") {
    title = "Перевод исполнен"
    detail = "Деньги списаны со счёта и зачислены получателю."
    nextAction = "Детали и подтверждение перевода доступны в истории."
  } else if (["cancelled", "expired", "declined"].includes(payment.state)) {
    title =
      payment.state === "expired"
        ? "Срок подтверждения истёк"
        : payment.state === "declined"
          ? "Перевод отклонён"
          : "Перевод отменён"
    detail = "Перевод не исполнен."
    nextAction =
      "При необходимости создайте новый перевод, проверив реквизиты и доступную сумму."
  } else if (payment.state === "failed") {
    title = "Обработка завершилась ошибкой"
    detail = "Банк не смог завершить обработку распоряжения."
  }
  if (canCancel && assessment.financial_eligible !== false)
    nextAction +=
      " Если не планировали этот перевод или сомневаетесь в получателе, отмените его."
  return {
    title,
    detail,
    nextAction,
    reasons:
      assessment.financial_eligible === false ? [] : [...new Set(reasons)],
  }
}
