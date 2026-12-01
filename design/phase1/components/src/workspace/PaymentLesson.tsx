import { useEffect, useState } from "react"
import type { Payment } from "../api/contracts"
import { api, errorMessage } from "../api/http"
import {
  clientAssessmentPresentation,
  modelComparison,
} from "../api/assessment-presentation"
import { conclusions, money, policyLabels } from "../api/payment-route"
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CardDescription,
} from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import AssessmentReasons from "./AssessmentReasons"
import { B179AssessmentDetails } from "./AssessmentHelp"

type LessonPayment = Payment & { case?: { conclusion: string } | null }

export default function PaymentLesson({
  id,
  detailed,
  canAnalyze,
}: {
  id: string
  detailed: boolean
  canAnalyze: boolean
}) {
  const [payment, setPayment] = useState<LessonPayment | null>(null)
  const [error, setError] = useState("")
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const prefix = detailed ? "/api/analyst/payments/" : "/api/transfers/"
    api<LessonPayment>(prefix + id + "/", undefined, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setPayment(value)
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(errorMessage(cause))
      })
    return () => controller.abort()
  }, [id, detailed, revision])
  const assessment = payment?.assessment
  const action = policyLabels[String(payment?.policy?.action)] ?? "Нет данных"
  const summary = payment && clientAssessmentPresentation(payment)
  return (
    <section className="client-workspace lesson-workspace">
      <a href={detailed ? "#analyst" : "#client/history"}>
        {detailed ? "К очереди аналитика" : "К истории операций"}
      </a>
      <h1>{detailed ? "Подробный разбор" : "Операция в истории"}</h1>
      {error && <p role="alert">{error}</p>}
      {(error || (payment && !["settled", "cancelled", "expired", "declined", "failed"].includes(payment.state))) &&
        <Button variant="outline" onClick={() => {
          setPayment(null)
          setError("")
          setRevision(value => value + 1)
        }}>Проверить статус</Button>}
      {!error && !payment && <p role="status">Загружаем операцию…</p>}
      {payment && summary && (
        <>
          <Card>
            <CardHeader>
              <CardDescription>
                {payment.source_name} → {payment.target_name}
              </CardDescription>
              <CardTitle>
                {money(payment.amount_minor)} · {summary.title}
              </CardTitle>
              <CardDescription>Операция {payment.id}</CardDescription>
            </CardHeader>
            <CardContent>
              <p>{summary.detail}</p>
              {["cancelled", "expired"].includes(payment.state) && (
                <p>
                  Резерв освобождён, сумма снова доступна отправителю.
                  Получатель денег не получил.
                </p>
              )}
              {payment.state === "awaiting_confirmation" && (
                <p>
                  Сумма зарезервирована и пока недоступна отправителю.
                  Получатель денег ещё не получил.
                </p>
              )}
              {payment.state === "cooling_off" && (
                <p>Получатель денег ещё не получил.</p>
              )}
              {payment.confirmed_at && (
                <p>Клиент подтвердил намерение перевести деньги.</p>
              )}
              {assessment && (
                <>
                  <p>Действие банка при проверке: {action}.</p>
                  {assessment.financial_eligible !== false &&
                    assessment.detector === "financial-rules.v1" && (
                      <p>
                        Перевод проверен правилами. Модель не вызывалась.
                        {Array.isArray(assessment.reason_codes) &&
                          assessment.reason_codes.length === 0 &&
                          " Ни одно правило не сработало."}
                      </p>
                    )}
                  {summary.reasons.map((reason) => (
                    <p key={reason}>{reason}</p>
                  ))}
                </>
              )}
              {!detailed && payment.allowed_actions.length > 0 && (
                <a href={`#client/transfer/${id}`}>Перейти к действиям по этой операции</a>
              )}
              {detailed && (
                <p>
                  Заключение аналитика:{" "}
                  {conclusions[payment.case?.conclusion ?? "unreviewed"] ??
                    "Неизвестно"}
                  .
                </p>
              )}
              {!detailed && canAnalyze && (
                <a href={`#analyst/payment/${id}`}>Открыть подробный разбор</a>
              )}
            </CardContent>
          </Card>
          {detailed && assessment && (assessment.projector_version === "financial-prefix179.v1" ? (
            <B179AssessmentDetails key={payment.id} paymentId={payment.id} assessment={assessment}
              action={action} raw={{ assessment, policy: payment.policy }} />
          ) : (
            <>
              {assessment.detector === "financial-xgboost.v1" && (
                <p>Сохранённая оценка модели и порог проверки: {modelComparison(assessment).comparison}</p>
              )}
              <AssessmentReasons assessment={assessment} action={action} />
            </>
          ))}
        </>
      )}
    </section>
  )
}
