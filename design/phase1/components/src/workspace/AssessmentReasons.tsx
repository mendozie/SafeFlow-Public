import { ArrowRight, ScanSearch } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card"
import {
  assessmentAudit,
  assessmentReasons,
} from "../api/assessment-presentation"
import { B179_FEATURES, featureReading } from "../api/b179-feature-help"

export default function AssessmentReasons({
  assessment,
  action,
}: {
  assessment: Record<string, unknown>
  action: string
}) {
  const reasons = assessmentReasons(assessment)
  const audit = assessmentAudit(assessment)
  const b179 = assessment.projector_version === "financial-prefix179.v1" && assessment.detector === "financial-xgboost.v1" && typeof assessment.model_score === "number"
  const facts = B179_FEATURES.filter((field) =>
    [
      "amount_minor",
      "available_minor",
      "recipient_new",
      "amount_to_settled_median",
      "own_topup_inflow_24h",
      "device_changed",
    ].includes(field.name)
  )
  return (
    <Card className="analyst-reason-panel" id="analyst-reasons">
      <CardHeader>
        <CardDescription className="analyst-step-label">
          <ScanSearch aria-hidden="true" /> Основание проверки
        </CardDescription>
        <CardTitle>{reasons.length ? "Почему перевод привлёк внимание" : "Основание решения банка"}</CardTitle>
        <CardDescription>
          Решение банка сохранено в момент операции.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {reasons.length ? (
          reasons.map((reason) => (
            <section className="analyst-reason" key={reason.code}>
              <div className="analyst-section-head">
                <h3>{reason.title}</h3>
                <Badge variant="outline">
                  {reason.code === "model_risk" ? "Модель + порог" : "Правило"}
                </Badge>
              </div>
              <p className="analyst-reason-comparison">{reason.comparison}</p>
              {reason.matched === false && (
                <p role="alert">
                  Сохранённый код и сравнение расходятся. Проверьте исходную
                  запись; сигнал не пересчитывается.
                </p>
              )}
              <p>{reason.detail}</p>
              {reason.code !== "model_risk" &&
                Object.keys(reason.actual).length > 0 && (
                  <dl className="analyst-reason-values">
                    {Object.entries(reason.actual).map(([name, value]) => (
                      <div key={name}>
                        <dt>
                          {B179_FEATURES.find((field) => field.name === name)
                            ?.label ?? name}
                        </dt>
                        <dd>{String(value)}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              <details className="analyst-reason-raw">
                <summary>Код и сохранённые данные</summary>
                <code>{reason.code}</code>
                <pre>
                  {JSON.stringify(
                    { reason: reason.raw, observed: reason.actual },
                    null,
                    2
                  )}
                </pre>
              </details>
            </section>
          ))
        ) : (
          <p>
            Срабатывания не записаны. Это не подтверждение безопасности; оцените
            наблюдения и журнал.
          </p>
        )}
        {assessment.detector === "financial-rules.v1" && <p>Вклады модели недоступны. Перевод проверен только правилами.</p>}
        {b179 && (
          <details className="analyst-model-method">
            <summary>Как получен скор и что известно об этой операции</summary>
            <p>
              Сохранённая модель XGBoost получила 179 входов: 27 агрегатов,
              восемь предыдущих попыток и четыре поступления. Деревья модели
              обрабатывают эти входы совместно; итоговый скор сохранён отдельно
              от порогового решения политики.
            </p>
            <p>
              Ниже - факты, доступные модели. Это контекст для разбора, а не
              вклады отдельных полей. Расчёт по деревьям доступен ниже при наличии закреплённой модели и снимка операции.
            </p>
            <dl className="analyst-reason-values">
              {facts.map((field) => (
                <div key={field.name}>
                  <dt>{field.label}</dt>
                  <dd>{featureReading(field, audit.features).display}</dd>
                </div>
              ))}
            </dl>
            <a
              href="#analyst-inputs"
              onClick={(event) => {
                event.preventDefault()
                const target = document.getElementById("analyst-inputs")
                target?.focus({ preventScroll: true })
                target?.scrollIntoView({ block: "start", behavior: "instant" })
              }}
            >
              Открыть все 179 входов <ArrowRight aria-hidden="true" />
            </a>
          </details>
        )}
        <div className="analyst-reason-action">
          <span>Действие политики при создании</span>
          <strong>{action}</strong>
          <p>
            Состояние денег показано в сводке. Заключение аналитика сохраняется
            отдельно.
          </p>
        </div>
      </CardContent>
    </Card>
  )
}
