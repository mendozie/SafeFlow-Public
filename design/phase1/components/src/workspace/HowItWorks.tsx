import { useState } from "react"
import { ArrowLeft, ArrowRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog"
import recipient from "./assets/carousel-01-recipient.webp"
import check from "./assets/carousel-02-check.webp"
import control from "./assets/carousel-03-control.webp"

const steps = [
  {
    title: "Вы выбираете получателя",
    text: "Проверьте имя, последние цифры счёта и сумму. До отправки деньги остаются доступными.",
    image: recipient,
  },
  {
    title: "Операция проходит проверку",
    text: "Система проверяет контекст перевода. Иногда потребуется подтверждение или пауза; тогда сумма останется в резерве.",
    image: check,
  },
  {
    title: "Результат всегда перед вами",
    text: "Исполненный перевод появится в истории с квитанцией. При отмене или отказе резерв освобождается. Статус покажет, что произошло с деньгами.",
    image: control,
  },
]
export default function HowItWorks() {
  const [step, setStep] = useState(0)
  return (
    <Dialog
      onOpenChange={(open) => {
        if (open) setStep(0)
      }}
    >
      <DialogTrigger render={<Button variant="secondary" />}>
        Как это работает
        <ArrowRight />
      </DialogTrigger>
      <DialogContent className="how-dialog">
        <DialogHeader>
          <DialogTitle>Вы управляете переводом</DialogTitle>
          <DialogDescription>
            Три шага от реквизитов до результата.
          </DialogDescription>
        </DialogHeader>
        <div
          className="how-slide"
          aria-live="polite"
          aria-atomic="true"
        >
          <div className="how-art" aria-hidden="true">
            {steps.map((item, index) => <div key={item.title} className="how-art-layer decorative-art" data-active={index === step} style={{ backgroundImage: `url(${item.image})` }} />)}
          </div>
          <p className="how-step">
            Шаг {step + 1} из {steps.length}
          </p>
          <h3>{steps[step].title}</h3>
          <p>{steps[step].text}</p>
        </div>
        <div className="how-controls">
          <Button
            variant="outline"
            onClick={() => setStep(Math.max(0, step - 1))}
            disabled={step === 0}
          >
            <ArrowLeft />
            Назад
          </Button>
          <span aria-hidden="true" className="how-dots">
            {steps.map((_, i) => (
              <span key={i} data-active={i === step} />
            ))}
          </span>
          <Button
            variant="outline"
            onClick={() => setStep((step + 1) % steps.length)}
          >
            {step === steps.length - 1 ? "Сначала" : "Далее"}
            <ArrowRight />
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
