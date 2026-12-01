import { useEffect, useState } from "react"
import { CircleHelp } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Field, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import AssessmentReasons from "./AssessmentReasons"
import ModelContributions from "./ModelContributions"
import { api, errorMessage } from "../api/http"
import { assessmentAudit, modelComparison } from "../api/assessment-presentation"
import {
  ASSESSMENT_HELP,
  B179_REVIEW_STEPS,
  featureReading,
  findB179Features,
  type FeatureHelp,
  type ExplanationResponse,
} from "../api/b179-feature-help"
import "./assessment-help.css"

export function AssessmentFieldHelp({
  help,
  label = help.label,
  code,
  raw,
}: {
  help: { label: string; meaning: string; source: string; unit?: string }
  label?: string
  code?: string
  raw?: string
}) {
  return (
    <span className="assessment-help-label">
      <span>{label}</span>
      <Dialog>
        <DialogTrigger
          type="button"
          render={<Button variant="ghost" size="icon-xs" />}
          aria-label={`Справка: ${help.label}`}
        >
          <CircleHelp aria-hidden="true" />
        </DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{help.label}</DialogTitle>
            <DialogDescription>{help.meaning}</DialogDescription>
          </DialogHeader>
          <dl className="assessment-help-description">
            {help.unit && (
              <div>
                <dt>Единицы входа модели</dt>
                <dd>{help.unit}</dd>
              </div>
            )}
            <div>
              <dt>Откуда берётся значение</dt>
              <dd>{help.source}</dd>
            </div>
            {code && (
              <div>
                <dt>Техническое имя</dt>
                <dd>
                  <code>{code}</code>
                </dd>
              </div>
            )}
            {raw !== undefined && (
              <div>
                <dt>Сохранённый вход</dt>
                <dd>
                  <code>{raw}</code>
                </dd>
              </div>
            )}
          </dl>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>
              Понятно
            </DialogClose>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </span>
  )
}

export function AssessmentReviewGuide() {
  return (
    <details className="assessment-review-guide assessment-route-guide">
      <summary>
        Как разбирать перевод{" "}
        <span>
          Сверьте операцию → прочитайте основание → сохраните заключение
        </span>
      </summary>
      <Card>
        <CardHeader>
          <CardTitle>Как разбирать перевод</CardTitle>
          <CardDescription>
            Статус платежа, сигнал модели и заключение аналитика имеют разный
            смысл.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ol className="assessment-review-steps">
            {B179_REVIEW_STEPS.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </CardContent>
      </Card>
    </details>
  )
}

function FeatureRows({
  fields,
  values,
}: {
  fields: FeatureHelp[]
  values: Record<string, unknown>
}) {
  return (
    <dl className="assessment-feature-list">
      {fields.map((field) => {
        const reading = featureReading(field, values)
        return (
          <div className="assessment-feature-row" key={field.name}>
            <dt>
              <AssessmentFieldHelp
                help={field}
                code={field.name}
                raw={reading.raw}
              />
              <code className="assessment-field-code">{field.name}</code>
            </dt>
            <dd>
              <strong>{reading.display}</strong>
              <span className="assessment-raw-value">
                Исходный вход: <code>{reading.raw}</code>
              </span>
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

const groupDescriptions = [
  {
    id: "aggregates",
    title: "Общая картина: 27 агрегатов",
    description:
      "Сумма и доступность текущего перевода, история владельца за 24 часа и 30 дней. Незакрытые резервы учитывают и более старую историю.",
  },
  {
    id: "payments",
    title: "Предыдущие попытки: 8 × 15 полей",
    description:
      "Показаны последние допустимые попытки за 30 дней: слот 0 - новейший. Попытка не обязательно исполнена. Вспомогательный перевод с кредитного счёта на свой денежный счёт исключён только из этих слотов и их интервалов, а не из агрегатов.",
  },
  {
    id: "inflows",
    title: "Последние поступления: 4 × 8 полей",
    description:
      "Четыре последних cash_inflow за 30 дней, слот 0 - новейший. Тип other, явный unknown и отсутствующий тип имеют разные правила; откройте подсказку нужного поля.",
  },
] as const

export function B179AssessmentDetails({
  paymentId,
  assessment,
  action,
  raw,
}: {
  assessment: Record<string, unknown>
  paymentId: string
  raw: unknown
  action: string
}) {
  const [explanation, setExplanation] = useState<ExplanationResponse | null>(
    null
  )
  const [request, setRequest] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    api<ExplanationResponse>(
      `/api/analyst/payments/${paymentId}/explanation/`,
      undefined,
      controller.signal
    )
      .then((result) => {
        if (!controller.signal.aborted) setExplanation(result)
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setExplanation({
            status: "unavailable",
            reason: "request_failed",
            message: errorMessage(error),
          })
      })
    return () => controller.abort()
  }, [paymentId, request])
  const [query, setQuery] = useState("")
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const audit = assessmentAudit(assessment)
  const fields = findB179Features(query)
  const filtering = query.trim().length > 0
  return (
    <Card className="assessment-guide" id="analyst-inputs" tabIndex={-1}>
      <CardHeader>
        <CardTitle>Как модель оценила перевод</CardTitle>
        <CardDescription>
          Разбор использует версию модели и данные, сохранённые при проверке
          перевода.
        </CardDescription>
      </CardHeader>
      <CardContent className="assessment-guide-body">
        {explanation === null ? (
          <p role="status">Загружаем вклады модели…</p>
        ) : explanation.status === "available" ? (
          <ModelContributions
            explanation={explanation}
            threshold={modelComparison(assessment).threshold}
            features={audit.features}
            snapshot={assessment.input_snapshot}
          />
        ) : (
          <div role="status">
            <strong>Вклады модели недоступны</strong>
            <p>{explanation.message}</p>
            {explanation.reason === "request_failed" && (
              <Button
                variant="outline"
                onClick={() => {
                  setExplanation(null)
                  setRequest((value) => value + 1)
                }}
              >
                Повторить запрос
              </Button>
            )}
          </div>
        )}
        {explanation && <details className="assessment-technical" open={explanation.status === "unavailable"}>
          <summary>Сохранённые основания и действие банка</summary>
          <AssessmentReasons assessment={assessment} action={action} />
        </details>}
        <dl className="assessment-context">
          <div>
            <dt>
              <AssessmentFieldHelp help={ASSESSMENT_HELP.snapshot} />
            </dt>
            <dd>
              {audit.historyEvents === null
                ? "Число записей не сохранено"
                : `${audit.historyEvents} записей в сохранённом префиксе`}
            </dd>
          </div>
          <div>
            <dt>
              <AssessmentFieldHelp help={ASSESSMENT_HELP.coverage} />
            </dt>
            <dd>
              {audit.coverage === "local_financial_journal"
                ? "Локальный финансовый журнал"
                : audit.coverage}
            </dd>
          </div>
        </dl>
        <details className="assessment-explanation">
          <summary>
            Как читать значения: ноль, пропуск, пустой слот и логарифм
          </summary>
          <p>
            <strong>0</strong> - известный ноль или «нет» у заполненной записи.{" "}
            <strong>null</strong> - нет числового значения, а не доказанный
            ноль. Флаг missing=1 поясняет отсутствие связанного значения.
          </p>
          <p>
            <strong>Пустой слот</strong> (present=0) означает отсутствие записи
            истории. Его нулевые категории, null и missing=1 - padding; они не
            описывают реальную операцию.
          </p>
          <p>
            <strong>log1p(x) = ln(1+x)</strong>. В суммах x задан в копейках, во
            временных полях слотов - в секундах. Для чтения используется expm1,
            рубли дополнительно делятся на 100; «≈» отмечает обратное
            преобразование и округление. Исходное число показано рядом. Агрегаты
            minutes_since_* уже заданы в минутах.
          </p>
          <p>
            <strong>Результат попытки</strong> учитывает только связанные
            события до текущего решения. Исполнение не является меткой
            законности; отказ и резерв не являются метками мошенничества.
          </p>
        </details>
        {explanation?.status === "unavailable" && (
          <section aria-label="Справочник 179 входов модели">
            <h3>
              <AssessmentFieldHelp help={ASSESSMENT_HELP.inputs} />
            </h3>
            <Field>
              <FieldLabel htmlFor="b179-feature-search">
                Найти вход по названию или коду
              </FieldLabel>
              <Input
                id="b179-feature-search"
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Например, доступная сумма или device_changed"
              />
            </Field>
            {filtering && <p role="status">Найдено: {fields.length} из 179.</p>}
            {filtering && fields.length === 0 && (
              <p className="assessment-search-empty">
                Ничего не найдено. Попробуйте «сумма», «получатель» или код
                поля.{" "}
                <Button variant="link" size="sm" onClick={() => setQuery("")}>
                  Сбросить поиск
                </Button>
              </p>
            )}
            <p className="assessment-search-hint">
              Поиск временно раскрывает совпадения. Ваши раскрытые группы
              сохранятся после очистки.
            </p>
            {groupDescriptions.map((group) => {
              const matching = fields.filter(
                (field) => field.group === group.id
              )
              if (!matching.length) return null
              return (
                <details
                  className="assessment-feature-group"
                  key={`${group.id}-${filtering ? "search" : "browse"}`}
                  open={filtering || expanded[group.id] === true}
                  onToggle={(event) => {
                    if (!filtering) {
                      const open = event.currentTarget.open
                      setExpanded((previous) =>
                        previous[group.id] === open
                          ? previous
                          : { ...previous, [group.id]: open }
                      )
                    }
                  }}
                >
                  <summary>
                    {group.title}
                    {filtering && ` · найдено ${matching.length}`}
                  </summary>
                  <p>{group.description}</p>
                  {group.id === "aggregates" ? (
                    <FeatureRows fields={matching} values={audit.features} />
                  ) : (
                    Array.from(
                      { length: group.id === "payments" ? 8 : 4 },
                      (_, slot) => {
                        const rows = matching.filter(
                          (field) => field.slot === slot
                        )
                        if (!rows.length) return null
                        const present =
                          audit.features[
                            `${group.id === "payments" ? "payment" : "inflow"}_${slot}_present`
                          ]
                        return (
                          <details
                            className="assessment-feature-slot"
                            key={`${slot}-${filtering ? "search" : "browse"}`}
                            open={
                              filtering ||
                              expanded[`${group.id}-${slot}`] === true
                            }
                            onToggle={(event) => {
                              event.stopPropagation()
                              if (!filtering) {
                                const open = event.currentTarget.open
                                const id = `${group.id}-${slot}`
                                setExpanded((previous) =>
                                  previous[id] === open
                                    ? previous
                                    : { ...previous, [id]: open }
                                )
                              }
                            }}
                          >
                            <summary>
                              {group.id === "payments"
                                ? "Попытка"
                                : "Поступление"}{" "}
                              {slot + 1}
                              {slot === 0
                                ? group.id === "payments"
                                  ? " - самая новая"
                                  : " - самое новое"
                                : ""}{" "}
                              <small>
                                слот {slot};{" "}
                                {present === 0
                                  ? "пустой"
                                  : present === 1
                                    ? "есть запись"
                                    : "наличие не сохранено"}
                              </small>
                            </summary>
                            <FeatureRows
                              fields={rows}
                              values={audit.features}
                            />
                          </details>
                        )
                      }
                    )
                  )}
                </details>
              )
            })}
          </section>
        )}
        <details className="assessment-technical">
          <summary>Технический аудит: версии и контрольные суммы</summary>
          <p>
            Эти идентификаторы нужны для сверки сохранённого решения и
            воспроизведения; они не являются признаками риска.
          </p>
          <dl className="assessment-identifiers">
            {Object.entries(audit.identifiers).map(([label, value]) => (
              <div key={label}>
                <dt>
                  <AssessmentFieldHelp
                    help={
                      label.includes("SHA-256")
                        ? ASSESSMENT_HELP.hash
                        : label.includes("snapshot")
                          ? ASSESSMENT_HELP.snapshot
                          : ASSESSMENT_HELP.version
                    }
                    label={label}
                  />
                </dt>
                <dd>
                  <code>{value}</code>
                </dd>
              </div>
            ))}
            <div>
              <dt>
                <AssessmentFieldHelp help={ASSESSMENT_HELP.native} />
              </dt>
              <dd>
                <code>
                  {String(assessment.native_support_status ?? "Не сохранено")}
                </code>
              </dd>
            </div>
          </dl>
          <h4>
            <AssessmentFieldHelp help={ASSESSMENT_HELP.sources} />
          </h4>
          {Object.keys(audit.sourceHashes).length ? (
            <dl className="assessment-identifiers">
              {Object.entries(audit.sourceHashes).map(([path, hash]) => (
                <div key={path}>
                  <dt>
                    <code>{path}</code>
                  </dt>
                  <dd>
                    <code>{String(hash)}</code>
                  </dd>
                </div>
              ))}
            </dl>
          ) : (
            <p>Хеши исходников не записаны.</p>
          )}
          <details className="assessment-raw-disclosure">
            <summary>Исходный JSON: событие, оценка, снимок и политика</summary>
            <pre
              tabIndex={0}
              aria-label="Технический аудит сохранённой операции"
            >
              {JSON.stringify(raw, null, 2)}
            </pre>
          </details>
        </details>
      </CardContent>
    </Card>
  )
}
