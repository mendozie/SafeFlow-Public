import { useState } from "react"
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ShieldCheck,
  UserRound,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import HowItWorks from "./HowItWorks"
import recipient from "./assets/carousel-01-recipient.webp"
import check from "./assets/carousel-02-check.webp"
import control from "./assets/carousel-03-control.webp"
import "./transfer-story.css"

const steps = [
  {
    label: "Получатель",
    title: "Сначала - реквизиты",
    text: "Вы выбираете получателя и сумму. Проверьте имя и последние цифры счёта перед отправкой.",
    image: recipient,
    status: "Всё начинается с вас",
    icon: UserRound,
  },
  {
    label: "Проверка",
    title: "Контекст имеет значение",
    text: "Система проверяет операцию. Если нужны подтверждение или пауза, вы увидите это в статусе перевода.",
    image: check,
    status: "Проверяем контекст",
    icon: ShieldCheck,
  },
  {
    label: "Результат",
    title: "Понятно, что с деньгами",
    text: "После исполнения доступна квитанция. При отмене или отказе резерв освобождается; история сохраняет итог.",
    image: control,
    status: "Статус и квитанция",
    icon: Check,
  },
]

export default function TransferStory() {
  const [step, setStep] = useState(0)
  return (
    <Card className="transfer-story" aria-label="Как устроен перевод">
      <CardHeader>
        <div className="transfer-story-heading">
          <CardTitle>Вы управляете переводом</CardTitle>
          <span>Учебная схема</span>
        </div>
      </CardHeader>
      <CardContent>
        <div
          className="transfer-story-scene"
          aria-hidden="true"
          data-step={step}
        >
          <div className="transfer-story-art-stack">
            {steps.map((item, index) => (
              <div
                key={item.label}
                className="transfer-story-art transfer-story-layer decorative-art"
                data-active={index === step}
                data-side={index < step ? "before" : "after"}
                style={{ backgroundImage: `url(${item.image})` }}
              />
            ))}
          </div>
          <div className="transfer-story-status-stack">
            {steps.map((item, index) => (
              <div
                key={item.label}
                className="transfer-story-status"
                data-active={index === step}
              >
                <item.icon />
                <span>{item.status}</span>
              </div>
            ))}
          </div>
          <svg
            className="transfer-story-route"
            viewBox="0 0 320 72"
            fill="none"
          >
            <path className="story-route-track" d="M40 36 H280" />
            <path
              className="story-route-progress"
              d="M40 36 H160"
              pathLength="1"
              data-complete={step >= 1}
            />
            <path
              className="story-route-progress"
              d="M160 36 H280"
              pathLength="1"
              data-complete={step >= 2}
            />
            {[40, 160, 280].map((x, index) => (
              <g
                key={x}
                className="story-route-node"
                data-active={index === step}
                data-complete={index <= step}
              >
                <circle cx={x} cy="36" r="18" />
                <text x={x} y="41" textAnchor="middle">
                  {index + 1}
                </text>
              </g>
            ))}
            <g
              className="story-route-marker"
              style={{ transform: `translateX(${step * 120}px)` }}
            >
              <circle cx="40" cy="36" r="25" />
              <circle className="story-route-spark" cx="40" cy="11" r="3" />
            </g>
          </svg>
        </div>
        <div
          className="transfer-story-steps"
          role="group"
          aria-label="Этапы перевода"
        >
          {steps.map((item, index) => (
            <Button
              key={item.label}
              variant="ghost"
              aria-pressed={step === index}
              aria-label={`Шаг ${index + 1}: ${item.label}`}
              onClick={() => setStep(index)}
            >
              {item.label}
            </Button>
          ))}
        </div>
        <div
          className="transfer-story-copy"
          aria-live="polite"
          aria-atomic="true"
        >
          <h3>{steps[step].title}</h3>
          <p>{steps[step].text}</p>
        </div>
        <div className="transfer-story-controls">
          <HowItWorks />
          <div className="transfer-story-arrows">
            <Button
              variant="outline"
              size="icon"
              aria-label="Предыдущий этап схемы"
              disabled={step === 0}
              onClick={() => setStep(Math.max(0, step - 1))}
            >
              <ArrowLeft />
            </Button>
            <Button
              variant="outline"
              size="icon"
              aria-label={
                step === 2
                  ? "Вернуться к первому этапу"
                  : "Следующий этап схемы"
              }
              onClick={() => setStep((step + 1) % steps.length)}
            >
              <ArrowRight />
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
