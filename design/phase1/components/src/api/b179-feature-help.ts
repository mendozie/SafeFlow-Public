export type FeatureHelp = {
  name: string
  label: string
  unit: string
  meaning: string
  source: string
  kind:
    | "money"
    | "count"
    | "ratio"
    | "minutes"
    | "flag"
    | "log_money"
    | "log_seconds"
  group: "aggregates" | "payments" | "inflows"
  slot?: number
  index: number
}

type Definition = [string, string, FeatureHelp["kind"], string, string]

const aggregateFields: Definition[] = [
  [
    "amount_minor",
    "Сумма текущего перевода",
    "money",
    "Сумма распоряжения до его исполнения, без неизвестных комиссий.",
    "snapshot.candidate.amount_minor: сумма Payment или CreditInstruction.",
  ],
  [
    "recipient_new",
    "Новый получатель",
    "flag",
    "1: раньше не было исполнения этому получателю в сохранённом префиксе владельца. Для собственного счёта 0. Это не признак виновности получателя.",
    "snapshot.candidate.recipient_new; прошлые settle и frozen owned_recipient_ids.",
  ],
  [
    "recipient_new_missing",
    "Нет данных о знакомстве с получателем",
    "flag",
    "1: признак нового получателя неизвестен; 0: значение известно, в том числе известное «нет».",
    "Проверка recipient_new на null.",
  ],
  [
    "device_changed",
    "Изменилось устройство",
    "flag",
    "Исходное наблюдение о смене устройства. null не означает «устройство прежнее». В обычном web-переводе наблюдение отсутствует.",
    "snapshot.candidate.device_changed; не выводится из IP, User-Agent или LC01.",
  ],
  [
    "device_changed_missing",
    "Нет наблюдения об устройстве",
    "flag",
    "1: device_changed неизвестен; 0: наблюдение есть. Отсутствие данных не подтверждает атаку.",
    "Проверка device_changed на null.",
  ],
  [
    "available_minor",
    "Доступно перед переводом",
    "money",
    "Доступная сумма до нового резерва: остаток за вычетом резервов либо доступный кредитный лимит. Известный ноль сохраняется.",
    "snapshot.candidate.available_minor; зафиксированное банковским producer значение.",
  ],
  [
    "available_missing",
    "Нет данных о доступной сумме",
    "flag",
    "1: доступная сумма неизвестна; при известном нуле здесь 0.",
    "Проверка available_minor на null.",
  ],
  [
    "amount_to_available",
    "Сумма к доступному остатку",
    "ratio",
    "Сумма перевода / доступная сумма. При нулевом или неизвестном знаменателе результат null, а не ноль.",
    "candidate.amount_minor / candidate.available_minor.",
  ],
  [
    "attempt_count_24h",
    "Попыток за 24 часа",
    "count",
    "Число прошлых распоряжений, включая неисполненные. Текущая попытка исключена.",
    "Число kind=attempt в предшествующие 24 часа.",
  ],
  [
    "attempt_amount_24h",
    "Сумма попыток за 24 часа",
    "money",
    "Сумма прошлых распоряжений, включая отклонённые и ожидающие; не равна списанным деньгам.",
    "Сумма amount_minor событий kind=attempt за 24 часа.",
  ],
  [
    "settled_count_24h",
    "Исполнений за 24 часа",
    "count",
    "Количество наблюдённых исполнений, доступных до текущего решения.",
    "Число kind=settle за 24 часа; не сегодняшнее mutable Payment.state.",
  ],
  [
    "settled_amount_24h",
    "Сумма исполнений за 24 часа",
    "money",
    "Сумма событий исполнения без повторного сложения cash_outflow.",
    "Сумма amount_minor событий kind=settle за 24 часа.",
  ],
  [
    "decline_count_24h",
    "Отказов за 24 часа",
    "count",
    "Количество прошлых зарегистрированных отказов. Отказ сам по себе не означает мошенничество.",
    "Число kind=decline за 24 часа.",
  ],
  [
    "outstanding_reserved_minor",
    "Незакрытые резервы",
    "money",
    "Сумма резервов без соответствующего release или settle. Учитывается вся сохранённая история, включая резервы старше 30 дней.",
    "Журнал reserve/release/settle; связь по account_id и instruction_id.",
  ],
  [
    "cash_outflow_24h",
    "Фактические списания за 24 часа",
    "money",
    "Сумма записанных денежных списаний. Не подменяется суммой всех settle.",
    "Сумма amount_minor событий kind=cash_outflow за 24 часа.",
  ],
  [
    "settled_median_30d",
    "Типичная сумма исполнения за 30 дней",
    "money",
    "Медиана сумм исполнений. При отсутствии исполнений null. Это описание истории, а не допустимый лимит.",
    "Медиана amount_minor событий kind=settle за 30 дней.",
  ],
  [
    "amount_to_settled_median",
    "Сумма к типичной сумме",
    "ratio",
    "Текущая сумма / медиана прошлых исполнений. При отсутствии или нуле медианы результат null.",
    "candidate.amount_minor / settled_median_30d.",
  ],
  [
    "cash_inflow_24h",
    "Поступления денег за 24 часа",
    "money",
    "Сумма денежных поступлений. Восстановление кредитного лимита сюда не входит.",
    "Сумма amount_minor событий kind=cash_inflow за 24 часа.",
  ],
  [
    "history_count_30d",
    "Записей журнала за 30 дней",
    "count",
    "Все записи, включая opening, попытки и результаты. Это не число независимых переводов.",
    "Число всех событий сохранённого префикса в 30-дневном окне.",
  ],
  [
    "bank_credit_inflow_24h",
    "Кредитные поступления за 24 часа",
    "money",
    "Только денежные поступления с явно записанным типом bank_credit.",
    "cash_inflow с payload.inflow_type=bank_credit за 24 часа.",
  ],
  [
    "own_topup_inflow_24h",
    "Пополнения со своих счетов за 24 часа",
    "money",
    "Поступления с записанным типом own_topup. Локальный перевод между своими счетами не объявляется межбанковским СБП.",
    "cash_inflow с payload.inflow_type=own_topup за 24 часа.",
  ],
  [
    "salary_inflow_24h",
    "Зарплатные поступления за 24 часа",
    "money",
    "Только явно записанный тип salary. Тип не угадывается по сумме, имени или сообщению.",
    "cash_inflow с payload.inflow_type=salary за 24 часа.",
  ],
  [
    "unknown_inflow_24h",
    "Поступления с неопределённой категорией за 24 часа",
    "money",
    "В агрегате учитываются явный unknown и отсутствующий ключ типа. Явные other и None сюда не входят: это отличается от категории unknown в отдельных поступлениях.",
    "cash_inflow за 24 часа с payload.get(inflow_type, unknown)=unknown.",
  ],
  [
    "credit_released_24h",
    "Восстановленный кредитный лимит за 24 часа",
    "money",
    "Сумма увеличения доступного кредитного лимита. Это не денежное поступление на счёт.",
    "Сумма amount_minor событий kind=credit_limit_released за 24 часа.",
  ],
  [
    "minutes_since_cash_inflow",
    "Время после последнего поступления",
    "minutes",
    "Возраст последнего денежного поступления в 30-дневном окне. Нет события - null.",
    "Разница candidate.at и последнего cash_inflow, делённая на 60 секунд.",
  ],
  [
    "minutes_since_credit_release",
    "Время после восстановления лимита",
    "minutes",
    "Возраст последнего credit_limit_released в 30-дневном окне. Нет события - null.",
    "Разница candidate.at и последнего credit_limit_released, делённая на 60 секунд.",
  ],
  [
    "spend_to_inflow_24h",
    "Расходы с текущим переводом к поступлениям",
    "ratio",
    "(Сумма прошлых исполнений + текущая сумма) / поступления за 24 часа. При нулевых поступлениях null. Текущий перевод ещё не исполнен.",
    "(settled_amount_24h + candidate.amount_minor) / cash_inflow_24h.",
  ],
]

const paymentFields: Definition[] = [
  [
    "present",
    "Запись о попытке есть",
    "flag",
    "1: слот содержит прошлый attempt; 0: это padding, записи нет. Остальные поля пустого слота не описывают реальную операцию.",
    "Последние восемь допустимых attempt за 30 дней; slot 0 - новейший.",
  ],
  [
    "log_amount",
    "Сумма попытки",
    "log_money",
    "В модели ln(1 + сумма в копейках). Здесь обратное преобразование expm1 показано приблизительно в рублях; исходное число сохранено в технических деталях.",
    "amount_minor прошлого attempt; не сумма фактического списания.",
  ],
  [
    "log_age_seconds",
    "Давность попытки",
    "log_seconds",
    "В модели ln(1 + возраст в секундах) до текущего решения. Возраст 0 допустим при равном времени и меньшем sequence.",
    "candidate.at минус at прошлого attempt, в секундах.",
  ],
  [
    "log_previous_gap_seconds",
    "Интервал перед этой попыткой",
    "log_seconds",
    "Интервал до предыдущего допустимого attempt в 30-дневном окне. Он может ссылаться на девятую, не показанную попытку. Если предыдущей нет - null.",
    "at этой попытки минус at предыдущего допустимого attempt; затем ln(1 + секунды).",
  ],
  [
    "gap_missing",
    "Нет предыдущей попытки для интервала",
    "flag",
    "1: интервал не определён; 0: он известен, включая нулевой интервал.",
    "Наличие предыдущего допустимого attempt в окне.",
  ],
  [
    "credit_account",
    "Попытка с кредитного счёта",
    "flag",
    "1: account_id входит в frozen credit_account_ids; 0: известный счёт вне списка. При отсутствующем ID null.",
    "ID CreditFacility из сохранённого списка, не ID связанного cash Account.",
  ],
  [
    "account_missing",
    "Нет идентификатора счёта",
    "flag",
    "1: account_id отсутствует и credit_account неизвестен; 0: ID записан.",
    "account_id конверта прошлого attempt.",
  ],
  [
    "same_recipient",
    "Тот же получатель, что сейчас",
    "flag",
    "Сравнение идентификаторов получателей прошлой и текущей попыток. Если отсутствует любой ID, результат null.",
    "payload.recipient_id прошлого attempt и candidate.recipient_id.",
  ],
  [
    "recipient_missing",
    "Не хватает данных для сравнения получателей",
    "flag",
    "1: отсутствует прошлый или текущий recipient_id; 0: сравнение возможно.",
    "Наличие обоих сравниваемых идентификаторов; имена не используются.",
  ],
  [
    "device_changed",
    "Изменилось устройство при попытке",
    "flag",
    "Сохранённое nullable наблюдение прошлой попытки. Неизвестное значение не превращается в «нет».",
    "payload.device_changed прошлого attempt; null при отсутствии наблюдения.",
  ],
  [
    "device_missing",
    "Нет наблюдения об устройстве попытки",
    "flag",
    "1: device_changed этой попытки неизвестен; 0: наблюдение есть.",
    "Проверка device_changed прошлого attempt на null.",
  ],
  [
    "settled",
    "Попытка исполнена к моменту решения",
    "flag",
    "1: до текущего решения наблюдался связанный terminal settle. Позднейшее исполнение не учитывается.",
    "События attempt/settle, соединённые по account_id и instruction_id.",
  ],
  [
    "declined",
    "По попытке был отказ",
    "flag",
    "1: последний допустимый наблюдённый результат - decline. Отказ после release переводит результат в declined.",
    "Связанный terminal decline до текущего candidate.",
  ],
  [
    "released",
    "Резерв попытки снят",
    "flag",
    "1: наблюдался release без последующего decline. Это состояние резерва, а не вывод о законности.",
    "Связанные reserve/release до текущего решения.",
  ],
  [
    "pending",
    "Попытка без конечного результата",
    "flag",
    "1: terminal outcome не наблюдён. reserve также считается pending; при отсутствии ID для связи результат остаётся pending.",
    "Связанный lifecycle до candidate; outcomes без attempt не создают слот.",
  ],
]

const inflowFields: Definition[] = [
  [
    "present",
    "Запись о поступлении есть",
    "flag",
    "1: слот содержит cash_inflow; 0: padding, поступления нет. Нулевые флаги пустого слота не описывают источник денег.",
    "Последние четыре cash_inflow за 30 дней; slot 0 - новейший.",
  ],
  [
    "log_amount",
    "Сумма поступления",
    "log_money",
    "В модели ln(1 + сумма в копейках). Приблизительные рубли восстановлены через expm1; исходное число доступно отдельно.",
    "amount_minor события cash_inflow.",
  ],
  [
    "log_age_seconds",
    "Давность поступления",
    "log_seconds",
    "В модели ln(1 + возраст в секундах). В интерфейсе показан приблизительный возраст; это не минуты агрегатных полей.",
    "candidate.at минус at cash_inflow, в секундах.",
  ],
  [
    "bank_credit",
    "Источник - банковский кредит",
    "flag",
    "1 только для явно записанного bank_credit. Нулевой флаг сам по себе не устанавливает другой источник.",
    "payload.inflow_type=bank_credit.",
  ],
  [
    "salary",
    "Источник - зарплата",
    "flag",
    "1 только для явно записанного salary; не определяется по тексту или сумме.",
    "payload.inflow_type=salary.",
  ],
  [
    "own_topup",
    "Источник - собственный счёт",
    "flag",
    "1 только для явно записанного own_topup. Это не доказательство межбанковского СБП.",
    "payload.inflow_type=own_topup.",
  ],
  [
    "unknown",
    "Источник - прочий или неизвестный",
    "flag",
    "1 для явных unknown или other. Отсутствующий тип и None сюда не входят, в отличие от агрегата unknown_inflow_24h.",
    "payload.inflow_type; other нормализуется в residual unknown только для token.",
  ],
  [
    "source_missing",
    "Тип источника не записан",
    "flag",
    "1 при отсутствующем ключе или None; все четыре флага типа тогда равны 0. Это не означает, что денег не поступало.",
    "Наличие payload.inflow_type у cash_inflow.",
  ],
]

const units: Record<FeatureHelp["kind"], string> = {
  money: "копейки RUB; показаны рубли",
  count: "записи",
  ratio: "отношение, раз",
  minutes: "минуты",
  flag: "0 / 1",
  log_money: "ln(1 + копейки RUB)",
  log_seconds: "ln(1 + секунды)",
}
const expand = (
  definitions: Definition[],
  group: FeatureHelp["group"],
  slot?: number
) =>
  definitions.map(([name, label, kind, meaning, source]) => ({
    name:
      slot === undefined
        ? name
        : `${group === "payments" ? "payment" : "inflow"}_${slot}_${name}`,
    label,
    kind,
    meaning,
    source,
    unit: units[kind],
    group,
    slot,
  }))

export const B179_FEATURES: FeatureHelp[] = [
  ...expand(aggregateFields, "aggregates"),
  ...Array.from({ length: 8 }, (_, slot) =>
    expand(paymentFields, "payments", slot)
  ).flat(),
  ...Array.from({ length: 4 }, (_, slot) =>
    expand(inflowFields, "inflows", slot)
  ).flat(),
].map((field, index) => ({ ...field, index }))

export function findB179Features(query: string) {
  const text = query.trim().toLocaleLowerCase("ru")
  const aliases: Record<string, string> = {
    available_minor:
      "доступная сумма доступные средства доступный остаток доступная перед переводом",
  }
  return B179_FEATURES.filter((field) =>
    `${field.label} ${field.name} ${aliases[field.name] ?? ""}`
      .toLocaleLowerCase("ru")
      .includes(text)
  )
}

export function featureReading(
  field: FeatureHelp,
  features: Record<string, unknown>
) {
  const value = features[field.name]
  const raw = !Object.hasOwn(features, field.name)
    ? "Не сохранено"
    : value === null
      ? "null"
      : String(value)
  const prefix =
    field.slot === undefined
      ? null
      : `${field.group === "payments" ? "payment" : "inflow"}_${field.slot}_`
  const padding = prefix !== null && features[`${prefix}present`] === 0
  let display: string
  const number = (amount: number) =>
    amount.toLocaleString(
      "ru-RU",
      field.kind === "count"
        ? { maximumFractionDigits: 0 }
        : { maximumSignificantDigits: 12 }
    )
  const money = (minor: number) =>
    new Intl.NumberFormat("ru-RU", {
      style: "currency",
      currency: "RUB",
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(minor / 100)
  if (padding)
    display = field.name.endsWith("_present") ? "Нет записи (0)" : "Пустой слот"
  else if (!Object.hasOwn(features, field.name)) display = "Не сохранено"
  else if (value === null) display = "Нет данных"
  else if (typeof value !== "number" || !Number.isFinite(value))
    display = "Некорректное значение"
  else if (field.kind === "flag")
    display =
      value === 1 ? "Да (1)" : value === 0 ? "Нет (0)" : "Некорректный флаг"
  else if (field.kind === "money") display = money(value)
  else if (field.kind === "log_money" || field.kind === "log_seconds") {
    const original = Math.expm1(value)
    display = Number.isFinite(original)
      ? `≈ ${field.kind === "log_money" ? money(original) : `${number(original)} с`}`
      : "Нет представления в исходных единицах"
  } else
    display = `${number(value)}${field.kind === "ratio" ? " ×" : field.kind === "minutes" ? " мин" : ""}`
  return { display, raw, padding }
}

export const ASSESSMENT_HELP = {
  policy: {
    label: "Как банк обрабатывает перевод",
    meaning:
      "Политика назначает действие: продолжить перевод, запросить подтверждение, выдержать паузу или отказать. Это действие обработки, а не заключение аналитика о мошенничестве. Фактическое исполнение проверяйте по состоянию и журналу платежа.",
    source:
      "Сохранённое payment.policy.action и состояние payment.state; не пересчитывается при просмотре.",
  },
  score: {
    label: "Скор модели",
    meaning:
      "Числовой выход сохранённой модели. Он не откалиброван как вероятность мошенничества и не является вердиктом о человеке. Превышение настроенного порога может назначить проверку. Из одного числа нельзя определить вклад отдельных входов.",
    source:
      "Сохранённое assessment.score или model_score; заново при просмотре не рассчитывается.",
  },
  version: {
    label: "Версия модели и входов",
    meaning:
      "Идентификаторы указывают использованные модель или правила и схему подготовки входов. Точный набор входов зависит от сохранённой версии схемы. Версия проектора задаёт их порядок, единицы и правила расчёта. Обозначение версии не подтверждает качество.",
    source:
      "assessment.detector, projector_version или features_version; конфигурация сохранённой оценки.",
  },
  snapshot: {
    label: "Снимок данных решения",
    meaning:
      "Зафиксированные до исполнения данные: текущее распоряжение, видимая тогда история и списки собственных/кредитных счетов. Будущие результаты и сегодняшнее состояние счетов не добавляются при просмотре.",
    source:
      "assessment.input_snapshot; schema, candidate, history и frozen collections.",
  },
  coverage: {
    label: "Покрытие истории",
    meaning:
      "local_financial_journal означает локальный финансовый журнал выбранных владельца и мира, видимый на момент решения. Это не полная история человека во всех банках. Ноль записей не доказывает, что операций нигде не было.",
    source: "input_snapshot.coverage и сохранённый history.",
  },
  quality: {
    label: "Результат проверки качества",
    meaning:
      "Результат испытаний модели, отдельно от доступности модели и состояния перевода. «Цель качества не достигнута» сохраняет отрицательный результат; это не заключение по выбранной операции.",
    source:
      "assessment.quality_status; историческая оценка не становится качеством текущего банковского потока.",
  },
  native: {
    label: "Проверка на банковском потоке",
    meaning:
      "not_measured: качество переноса не измерено. NATIVE_DESCRIPTIVE_ONLY: есть только описательная проверка ограниченных сценариев. Ни один статус не подтверждает общий целевой уровень качества.",
    source: "assessment.native_support_status.",
  },
  hash: {
    label: "Контрольная сумма SHA-256",
    meaning:
      "Идентификатор конкретных байтов модели, проектора, конфигурации, протокола или снимка. Нужен для сверки и воспроизведения. Само наличие или совпадение хеша не доказывает корректность либо качество обнаружения.",
    source:
      "Сохранённые projector_hash, policy_config.artifact.sha256, deployment_hash, protocol_hash и input_snapshot_sha256.",
  },
  sources: {
    label: "Контрольные суммы исходников",
    meaning:
      "Показывают, какие версии файлов encoder и банковских producers связаны с решением. Помогают воспроизвести расчёт и обнаружить изменение кода. Это не репутация источника и не сигнал мошенничества.",
    source: "policy_config.source_sha256: путь файла в проекте и его SHA-256.",
  },
  inputs: {
    label: "Входы модели",
    meaning:
      "179 числовых координат: 27 агрегатов, восемь прошлых попыток по 15 полей и четыре поступления по восемь полей. Это наблюдения, а не 179 причин срабатывания. Текущая попытка не входит в собственную историю.",
    source:
      "PREFIX_FEATURE_NAMES и сохранённое assessment.features / features179.",
  },
}

export const B179_REVIEW_STEPS = [
  "Сверьте отправителя, получателя, сумму и состояние платежа. Проверка, резерв и исполнение - разные события.",
  "Прочитайте сохранённые основания проверки и журнал до решения. Неизвестное значение не заменяйте ответом «нет».",
  "Используйте скор как сигнал для разбора. Законный перевод может выглядеть так же; одно число не устанавливает мошенничество и не объясняет вклад признаков.",
  "Запишите обоснованное заключение в деле. Если фактов недостаточно, выберите «Недостаточно данных»; подтверждение клиента само по себе не доказывает законность.",
]

export type TreeExplanation = {
  status: "available"
  base_value: number
  raw_margin: number
  score: number
  contributions: Record<string, number>
  model_sha256: string
  snapshot_sha256: string
  method: string
  xgboost_version: string
}
export type ExplanationResponse = TreeExplanation | {
  status: "unavailable"
  reason: string
  message: string
}

export function contributionBreakdown(
  explanation: Pick<TreeExplanation, "base_value" | "raw_margin" | "contributions">
) {
  const rows = B179_FEATURES.map((field) => ({
    field,
    value: explanation.contributions[field.name],
  })).sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
  const others = rows.slice(3).reduce((sum, row) => sum + row.value, 0)
  let cumulative = explanation.base_value
  const steps = [
    { label: "База", value: cumulative, start: 0, end: cumulative },
    ...[
      ...rows.slice(0, 3).map(({field, value}) => ({label: featureTitle(field), value})),
      {label: "Остальные 176 признаков", value: others},
    ].map(({label, value}) => {
      const start = cumulative
      cumulative += value
      return {label, value, start, end: cumulative}
    }),
    { label: "Итог", value: explanation.raw_margin, start: 0, end: explanation.raw_margin },
  ]
  return {rows, steps}
}

export function featureTitle(field: FeatureHelp) {
  if (field.slot === undefined) return field.label
  const entry = field.group === "payments" ? "попытка" : "поступление"
  return `${field.label} · ${entry} ${field.slot + 1}`
}

export { featureFormula, featurePeriod } from "./b179-formulas.ts"

const chartNumber = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 })
const smallChartNumber = new Intl.NumberFormat("ru-RU", { maximumSignificantDigits: 3 })
export function contributionStepHelp(
  index: number,
  chart: ReturnType<typeof contributionBreakdown>,
  explanation: Pick<TreeExplanation, "score">,
  features: Record<string, unknown>
): { description: string; calculation: string; observation?: string } {
  const { start, end, value } = chart.steps[index]
  const number = (value: number) => {
    const formatter = value !== 0 && Math.abs(value) < 0.0001 ? smallChartNumber : chartNumber
    return formatter.format(value).replace("-", "−")
  }
  if (index === 0 || index === chart.steps.length - 1) {
    const base = index === 0
    const score = base ? 1 / (1 + Math.exp(-value)) : explanation.score
    return {
      description: base
        ? `Это средний внутренний выход деревьев модели. От него начинается разбор перевода. ${value < 0 ? "Отрицательная база соответствует оценке ниже 0,5." : value > 0 ? "Положительная база соответствует оценке выше 0,5." : "База 0 соответствует середине шкалы оценки (0,5)."}`
        : "Здесь показан внутренний выход модели после учёта всех 179 признаков. Из-за точности вычислений сумма вкладов с базой может отличаться от него в последних знаках. Банк сравнивает итоговую оценку на шкале 0–1 с порогом проверки.",
      calculation: `${number(value)} во внутренней шкале → ${number(score)} на шкале 0–1`,
    }
  }

  const rest = index === chart.steps.length - 2
  const subject = rest ? "Суммарный вклад остальных 176 признаков" : "Этот признак"
  const description = value === 0
    ? `${subject} оставил сумму прежней.`
    : `${subject} ${value > 0 ? "повысил" : "снизил"} промежуточную сумму на ${number(Math.abs(value))} по внутренней шкале модели.`
  const relation = [start, value, end].every(x => Number(x.toFixed(4)) === x) ? "=" : "≈"
  const calculation = `${number(start)} ${value < 0 ? "−" : "+"} ${number(Math.abs(value))} ${relation} ${number(end)}`
  if (rest) return {
    description: `${description} Здесь сложены их вклады со знаками, поэтому положительные и отрицательные могут частично компенсировать друг друга.`,
    calculation,
  }
  const field = chart.rows[index - 1].field
  const reading = featureReading(field, features)
  return {description, calculation, observation: `Наблюдение: ${reading.display}. Вход модели: ${reading.raw}.`}
}

const sixPlaces = new Intl.NumberFormat("ru-RU", {
  minimumFractionDigits: 6, maximumFractionDigits: 6, useGrouping: false,
})

// NR03_EVENT_WORLD_V2_RESULT.json, tuning_selection.models["B-0"].
// The public comparison contains only these aggregate results.
const b0ThresholdSelection = {
  count: 42,
  rows: [
    { threshold: 0.7742244234681128, recall: 0.31224999999999997, feasible: false },
    { threshold: 0.8049762032926083, recall: 0.2693333333333333, feasible: true },
    { threshold: 0.8394157689809805, recall: 0.21466666666666667, feasible: true },
  ],
  groupRecalls: [0.28, 0.2633333333333333, 0.275, 0.259],
}

export function thresholdHelp(modelSha256: string, threshold: number | null, score: number) {
  if (threshold === null) return {
    description: "Порог проверки не сохранён.",
    calculation: null, decision: null, selection: null,
  }
  const pinned = modelSha256 === "164a38371e9becc3cf8b6cdad38e5696f0e6f36e29309ae37e27c91b4128805f" &&
    threshold === b0ThresholdSelection.rows[1].threshold
  const difference = score - threshold
  const millionths = (value: number) => Math.round(value * 1_000_000)
  const magnitude = sixPlaces.format(Math.abs(difference))
  const sign = difference < 0 ? "−" : difference > 0 ? "+" : ""
  const relation = millionths(score) - millionths(threshold) === millionths(difference) ? "=" : "≈"
  const calculation = difference !== 0 && Math.abs(difference) < 0.000001
    ? (difference < 0 ? "−0,000001 < разница < 0" : "0 < разница < 0,000001")
    : `${sixPlaces.format(score)} − ${sixPlaces.format(threshold)} ${relation} ${sign}${magnitude}`
  return {
    description: pinned
      ? "Среди порогов, которые укладывались в лимиты лишних проверок, этот нашёл больше всего мошеннических переводов."
      : "Если оценка равна порогу или выше него, модель подаёт сигнал для проверки.",
    selection: pinned ? b0ThresholdSelection : null,
    decision: difference < 0 ? "Ниже порога" : "Порог достигнут",
    calculation,
  }
}
