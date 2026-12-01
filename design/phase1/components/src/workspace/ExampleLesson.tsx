import { useEffect, useState } from "react"
import type { Payment } from "../api/contracts"
import { api, errorMessage } from "../api/http"
import {
  assessmentAudit,
  matchesTeachingExample,
  clientAssessmentPresentation,
} from "../api/assessment-presentation"
import { money, policyLabels } from "../api/payment-route"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CardDescription,
} from "@/components/ui/card"

type ExamplePair = {
  title: string
  outcome: string
  comparison: string
  rows: {
    name: string
    id: string
    score: number
    action: string
    snapshot: string
  }[]
}

type Examples =
  | { status: "available"; deployment: string; pairs: ExamplePair[] }
  | { status: "unavailable"; message: string }

const percent = new Intl.NumberFormat("ru-RU", {
  style: "percent",
  maximumFractionDigits: 2,
})
const score = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 })

function Comparison({
  pair,
  deployment,
}: {
  pair: ExamplePair
  deployment: string
}) {
  const [payments, setPayments] = useState<Payment[]>([])
  const [stage, setStage] = useState(0)
  const [error, setError] = useState("")
  useEffect(() => {
    const controller = new AbortController()
    Promise.all(
      pair.rows.map(async (row) => {
        const payment = await api<Payment>(
          "/api/analyst/payments/" + row.id + "/",
          undefined,
          controller.signal
        )
        if (!matchesTeachingExample(payment, { ...row, deployment }))
          throw new Error(
            "Запись отличается от учебного примера по данным проверки, решению или денежному исходу."
          )
        return payment
      })
    )
      .then((values) => {
        if (!controller.signal.aborted) setPayments(values)
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(errorMessage(cause))
      })
    return () => controller.abort()
  }, [pair, deployment])
  return (
    <>
      <h2>{pair.title}</h2>
      {!payments.length && (
        <p role={error ? "alert" : "status"}>
          {error || "Загружаем сохранённые операции…"}
        </p>
      )}
      {!!payments.length && (
        <>
          {stage >= 2 && <p role="status">{pair.outcome}</p>}
          {stage < 2 && (
            <Button onClick={() => setStage(stage + 1)}>
              {stage === 0
                ? "Показать решение банка"
                : "Открыть исход и сценарий"}
            </Button>
          )}
          <div className="example-pair">
            {payments.map((payment, index) => {
              const assessment = payment.assessment!
              const features = assessmentAudit(assessment).features
              const ratio = features.amount_to_settled_median
              const share = features.amount_to_available
              const threshold = (
                assessment.policy_config as { threshold?: number } | undefined
              )?.threshold
              const value = assessment.model_score
              return (
                <Card key={payment.id}>
                  <CardHeader>
                    <CardDescription>
                      {pair.rows[index].name} · Архивная операция
                    </CardDescription>
                    <CardTitle>{money(payment.amount_minor)}</CardTitle>
                    <CardDescription>{payment.id}</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <dl className="details-list">
                      <div>
                        <dt>Получатель для отправителя</dt>
                        <dd>
                          {features.recipient_new === 1
                            ? "Новый"
                            : features.recipient_new === 0
                              ? "Уже встречался"
                              : "Нет данных"}
                        </dd>
                      </div>
                      <div>
                        <dt>Доля доступного остатка</dt>
                        <dd>
                          {typeof share === "number"
                            ? percent.format(share)
                            : "Нет данных"}
                        </dd>
                      </div>
                      <div>
                        <dt>
                          Сумма относительно медианы прошлых исполненных
                          переводов
                        </dt>
                        <dd>
                          {typeof ratio === "number"
                            ? score.format(ratio) + " ×"
                            : "Нет данных"}
                        </dd>
                      </div>
                    </dl>
                    {stage >= 1 && (
                      <>
                        <p>
                          Оценка модели:{" "}
                          {typeof value === "number"
                            ? score.format(value)
                            : "нет данных"}
                          . Порог проверки:{" "}
                          {typeof threshold === "number"
                            ? score.format(threshold)
                            : "нет данных"}
                          .
                        </p>
                        <strong>
                          {policyLabels[String(payment.policy?.action)] ??
                            "Действие не указано"}
                        </strong>
                      </>
                    )}
                    {stage >= 2 && (
                      <>
                        <p>{clientAssessmentPresentation(payment).detail}</p>
                        <a href={`#analyst/payment/${payment.id}`}>
                          Подробности операции {pair.rows[index].name}
                        </a>
                      </>
                    )}
                  </CardContent>
                </Card>
              )
            })}
          </div>
          {stage >= 1 && <p>{pair.comparison}</p>}
          {stage >= 1 && (
            <p>
              Модель XGBoost объединяет результаты деревьев по 179 входам
              операции и её истории. Порог переводит итоговую оценку в действие
              банка. В подробном разборе аналитик может открыть вклады признаков
              для каждой операции.
            </p>
          )}
        </>
      )}
    </>
  )
}

export default function ExampleLesson() {
  const [selected, setSelected] = useState(0)
  const [examples, setExamples] = useState<Examples | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    const controller = new AbortController()
    api<Examples>(
      "/api/analyst/teaching-examples/",
      undefined,
      controller.signal
    )
      .then((value) => {
        if (!controller.signal.aborted) setExamples(value)
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(errorMessage(cause))
      })
    return () => controller.abort()
  }, [])
  return (
    <section className="client-workspace lesson-workspace">
      <a href="#client">К учебному банку</a>
      <h1>Разобрать сохранённый пример</h1>
      {error && <p role="alert">{error}</p>}
      {!error && !examples && <p role="status">Загружаем список примеров…</p>}
      {examples?.status === "unavailable" && (
        <p role="status">{examples.message}</p>
      )}
      {examples?.status === "available" && (
        <>
          <div className="example-choices">
            {examples.pairs.map((pair, index) => (
              <Button
                key={pair.title}
                variant={index === selected ? "default" : "outline"}
                aria-pressed={index === selected}
                onClick={() => setSelected(index)}
              >
                {pair.rows.map((row) => row.name).join(" / ")}
                {index === 2 ? " · повтор" : ""}
              </Button>
            ))}
          </div>
          <Comparison
            key={selected}
            pair={examples.pairs[selected]}
            deployment={examples.deployment}
          />
        </>
      )}
    </section>
  )
}
