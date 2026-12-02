import { useRef, useState } from "react"
import { Check, Download, ReceiptText } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import type { Operation } from "./client-session.mjs"
import { receiptData } from "./receipt-data"
import "./receipt.css"

type ReceiptProps = { operation: Operation; live?: boolean }

export function ReceiptPaper({ operation, live = false }: ReceiptProps) {
  const data = receiptData(operation, live)
  return (
    <article className="receipt-paper" aria-label={`Квитанция ${data.number}`}>
      <div className="receipt-brand">SafeFlow</div>
      <p className="receipt-caption">
        {live ? "Квитанция синтетического банка" : "Демонстрационная квитанция"}
      </p>
      <strong className="receipt-amount">{data.amount}</strong>
      <p className="receipt-success">
        <Check aria-hidden="true" />
        Перевод исполнен
      </p>
      <dl className="receipt-fields">
        <div>
          <dt>Операция</dt>
          <dd>
            {data.direction === "incoming"
              ? "Входящий перевод"
              : "Исходящий перевод"}
          </dd>
        </div>
        <div>
          <dt>Дата и время</dt>
          <dd>{data.date}</dd>
        </div>
        <div>
          <dt>
            {data.direction === "incoming" ? "Отправитель" : "Получатель"}
          </dt>
          <dd>{data.contact}</dd>
        </div>
        <div>
          <dt>Счёт</dt>
          <dd>{data.account}</dd>
        </div>
        <div>
          <dt>Комиссия</dt>
          <dd>{data.fee}</dd>
        </div>
        {data.note && (
          <div>
            <dt>Сообщение</dt>
            <dd>{data.note}</dd>
          </div>
        )}
      </dl>
      <div className="receipt-decoration">
        <div className="receipt-stamp" aria-label="SafeFlow DEMO, синтетика">
          <span>SafeFlow</span>
          <strong>DEMO</strong>
          <small>СИНТЕТИКА</small>
        </div>
        <div
          className="receipt-handwriting"
          role="img"
          aria-label="Больше безопасных возможностей"
        />
      </div>
      <p className="receipt-number">
        <span>Квитанция №</span>
        {data.number}
      </p>
      <p className="receipt-caption">
        Учебная операция. Не подтверждает перевод реальных денег.
      </p>
    </article>
  )
}

export function ReceiptDownload({ operation, live = false }: ReceiptProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const active = useRef(false)
  if (operation.stage !== "settled") return null
  const data = receiptData(operation, live)
  async function download() {
    if (active.current) return
    active.current = true
    setBusy(true)
    setError("")
    try {
      const { generateReceiptPdf } = await import("./receipt-pdf")
      const bytes = await generateReceiptPdf(operation, undefined, live)
      const url = URL.createObjectURL(
        new Blob([new Uint8Array(bytes)], { type: "application/pdf" })
      )
      const link = document.createElement("a")
      link.href = url
      link.download = `${data.number.replace(/[^a-zA-Z0-9-]/g, "_")}.pdf`
      document.body.append(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
    } catch {
      setError("Не удалось подготовить PDF. Попробуйте скачать ещё раз.")
    } finally {
      active.current = false
      setBusy(false)
    }
  }
  return (
    <>
      <Button onClick={download} disabled={busy}>
        <Download data-icon="inline-start" />
        {busy ? "Подготовка PDF…" : "Скачать PDF"}
      </Button>
      {error && <p role="alert">{error}</p>}
    </>
  )
}

export function ReceiptButton({ operation, live = false }: ReceiptProps) {
  if (operation.stage !== "settled") return null
  return (
    <Dialog>
      <DialogTrigger render={<Button variant="outline" />}>
        <ReceiptText data-icon="inline-start" />
        Квитанция
      </DialogTrigger>
      <DialogContent className="receipt-dialog">
        <DialogHeader>
          <DialogTitle>Квитанция</DialogTitle>
          <DialogDescription>
            {live
              ? "Сохранённая операция синтетического банка"
              : "Демонстрационная операция SafeFlow"}
          </DialogDescription>
        </DialogHeader>
        <ReceiptPaper operation={operation} live={live} />
        <ReceiptDownload operation={operation} live={live} />
      </DialogContent>
    </Dialog>
  )
}
