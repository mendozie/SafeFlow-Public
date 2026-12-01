import { useLayoutEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { ArrowRight, Check, CircleHelp, ShieldCheck, Undo2 } from "lucide-react"
import { createTransfer } from "../../refined/transfer-state.mjs"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Field,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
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
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import mark from "../../workspace/mark.svg"

const money = (minor: number) =>
  new Intl.NumberFormat("ru-RU", {
    style: "currency",
    currency: "RUB",
    maximumFractionDigits: 2,
  }).format(minor / 100)
const operations = [
  {
    id: "SF-1042",
    name: "Анна Морозова",
    date: "11-09-2026, 09:41",
    amount: 1250000,
    status: "Ожидает подтверждения",
    tone: "outline",
  },
  {
    id: "SF-1041",
    name: "Супермаркет",
    date: "11-09-2026, 09:12",
    amount: 348050,
    status: "Исполнен",
    tone: "secondary",
  },
  {
    id: "SF-1040",
    name: "Иван Кузнецов",
    date: "10-09-2026, 18:30",
    amount: 4800000,
    status: "Исполнен",
    tone: "secondary",
  },
  {
    id: "SF-1039",
    name: "Интернет",
    date: "10-09-2026, 12:00",
    amount: 89000,
    status: "Исполнен",
    tone: "secondary",
  },
  {
    id: "SF-1038",
    name: "Елена Соколова",
    date: "09-09-2026, 16:25",
    amount: 399000,
    status: "Отменён",
    tone: "outline",
  },
  {
    id: "SF-1037",
    name: "Мария Светлова",
    date: "09-09-2026, 10:18",
    amount: 1680000,
    status: "Исполнен",
    tone: "secondary",
  },
] as const
type Operation = (typeof operations)[number]

function OperationDialog({ operation }: { operation: Operation }) {
  return (
    <Dialog>
      <DialogTrigger
        render={<Button variant="outline" />}
        aria-label={`Подробнее: ${operation.name}`}
      >
        Подробнее <ArrowRight data-icon="inline-end" />
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{operation.name}</DialogTitle>
          <DialogDescription>
            Операция {operation.id} · пример из истории
          </DialogDescription>
        </DialogHeader>
        <p className="dialog-amount">{money(operation.amount)}</p>
        <dl className="details-list">
          <div>
            <dt>Дата</dt>
            <dd>{operation.date}</dd>
          </div>
          <div>
            <dt>Состояние платежа</dt>
            <dd>{operation.status}</dd>
          </div>
        </dl>
        <DialogFooter>
          <DialogClose render={<Button variant="outline" />}>
            Вернуться к истории
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
function History() {
  return (
    <Card className="history-panel">
      <CardHeader>
        <CardTitle>
          <h2>История операций</h2>
        </CardTitle>
        <CardDescription>
          Сумма, получатель и состояние - в одном месте.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="desktop-history">
          <Table>
            <TableCaption>
              Шесть заданных примеров. Новый перевод из формы в этот список не
              добавляется.
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Получатель</TableHead>
                <TableHead scope="col">Сумма</TableHead>
                <TableHead scope="col">Состояние</TableHead>
                <TableHead scope="col">
                  <span className="sr-only">Действие</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {operations.map((operation) => (
                <TableRow key={operation.id}>
                  <TableCell>
                    <strong>{operation.name}</strong>
                    <span className="operation-date">{operation.date}</span>
                  </TableCell>
                  <TableCell>
                    <span className="operation-amount">
                      {money(operation.amount)}
                    </span>
                  </TableCell>
                  <TableCell>
                    <Badge variant={operation.tone}>{operation.status}</Badge>
                  </TableCell>
                  <TableCell>
                    <OperationDialog operation={operation} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
        <ul className="mobile-history" aria-label="История операций">
          {operations.map((operation) => (
            <li key={operation.id}>
              <div className="operation-heading">
                <strong>{operation.name}</strong>
                <span className="operation-amount">
                  {money(operation.amount)}
                </span>
              </div>
              <span className="operation-date">{operation.date}</span>
              <div className="operation-actions">
                <Badge variant={operation.tone}>{operation.status}</Badge>
                <OperationDialog operation={operation} />
              </div>
            </li>
          ))}
        </ul>
      </CardContent>
      <CardFooter>
        <p className="secondary-copy">
          Заданные примеры для проверки таблицы и мобильного списка. Сведения и
          детали доступны в обоих представлениях.
        </p>
      </CardFooter>
    </Card>
  )
}
function TransferForm() {
  const [transfer, setTransfer] = useState(createTransfer)
  const [snapshot, setSnapshot] = useState(transfer.snapshot)
  const [amount, setAmount] = useState(snapshot.amount)
  const [note, setNote] = useState("")
  const [reviewOpen, setReviewOpen] = useState(false)
  const amountInput = useRef<HTMLInputElement>(null)
  const submitButton = useRef<HTMLButtonElement>(null)
  const statusHeading = useRef<HTMLHeadingElement>(null)
  const previousStage = useRef(snapshot.stage)
  useLayoutEffect(() => {
    if (previousStage.current === snapshot.stage) return
    previousStage.current = snapshot.stage
    if (snapshot.stage === "settled" || snapshot.stage === "cancelled")
      statusHeading.current?.focus()
    if (snapshot.stage === "details") amountInput.current?.focus()
  }, [snapshot.stage])
  const update = () => setSnapshot(transfer.snapshot)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    transfer.next(amount, note)
    update()
    if (transfer.snapshot.stage === "review") setReviewOpen(true)
    else amountInput.current?.focus()
  }
  function closeReview(open: boolean) {
    if (!open && transfer.snapshot.stage === "review") {
      transfer.edit()
      update()
    }
    setReviewOpen(open)
  }
  function reset() {
    const fresh = createTransfer()
    setTransfer(fresh)
    setSnapshot(fresh.snapshot)
    setAmount(fresh.snapshot.amount)
    setNote("")
  }
  const showForm = snapshot.stage === "details" || snapshot.stage === "review"
  return (
    <section className="transfer-column" aria-label="Перевод и счёт">
      <Card className="account-panel">
        <CardHeader>
          <CardDescription>Доступно для перевода</CardDescription>
          <CardTitle>
            <p className="balance" data-testid="available">
              {money(snapshot.available)}
            </p>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="account-caption">
            <span>Основной счёт · 4821</span>
            <ShieldCheck aria-hidden="true" />
          </div>
        </CardContent>
        <CardFooter>
          <div className="account-summary">
            <span>В резерве</span>
            <strong>{money(snapshot.reserved)}</strong>
          </div>
        </CardFooter>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>
            <h2>Перевод по карте</h2>
          </CardTitle>
          <CardDescription>
            Проверьте сумму и получателя перед отправкой.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {showForm ? (
            <form onSubmit={submit} noValidate>
              <FieldGroup>
                <Field>
                  <FieldLabel htmlFor="recipient">Получатель</FieldLabel>
                  <Input
                    id="recipient"
                    value="Анна Морозова · 9012"
                    readOnly
                    aria-describedby="recipient-help"
                  />
                  <FieldDescription id="recipient-help">
                    Для этой пробы получатель уже выбран.
                  </FieldDescription>
                </Field>
                <Field data-invalid={Boolean(snapshot.error)}>
                  <FieldLabel htmlFor="amount">Сумма, ₽</FieldLabel>
                  <Input
                    ref={amountInput}
                    id="amount"
                    name="amount"
                    inputMode="decimal"
                    autoComplete="off"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    aria-invalid={Boolean(snapshot.error)}
                    aria-describedby={
                      snapshot.error
                        ? "amount-help amount-error"
                        : "amount-help"
                    }
                  />
                  <FieldDescription id="amount-help">
                    Без комиссии · не больше доступной суммы
                  </FieldDescription>
                  {snapshot.error && (
                    <FieldError id="amount-error">{snapshot.error}</FieldError>
                  )}
                </Field>
                <Field>
                  <FieldLabel htmlFor="note">Сообщение получателю</FieldLabel>
                  <Textarea
                    id="note"
                    name="note"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="Например, на подарок"
                    maxLength={200}
                  />
                  <FieldDescription>
                    Необязательно · до 200 символов
                  </FieldDescription>
                </Field>
                <Button ref={submitButton} type="submit">
                  Проверить перевод <ArrowRight data-icon="inline-end" />
                </Button>
              </FieldGroup>
            </form>
          ) : (
            <div className="status-panel" key={snapshot.stage}>
              <Alert role="status">
                <Check aria-hidden="true" />
                <AlertTitle>
                  <h3 ref={statusHeading} tabIndex={-1}>
                    {snapshot.stage === "confirmation"
                      ? "Нужно ваше подтверждение"
                      : snapshot.stage === "settled"
                        ? "Перевод исполнен"
                        : "Перевод отменён"}
                  </h3>
                </AlertTitle>
                <AlertDescription>
                  {snapshot.stage === "confirmation"
                    ? "Сумма в резерве. Получатель ещё не получил деньги."
                    : snapshot.stage === "settled"
                      ? "Демонстрационный остаток обновлён один раз."
                      : "Резерв этого перевода освобождён."}
                </AlertDescription>
              </Alert>
              <p className="dialog-amount">{money(snapshot.minor ?? 0)}</p>
              {snapshot.stage === "confirmation" ? (
                <div className="state-actions">
                  <Button
                    onClick={() => {
                      transfer.confirm()
                      update()
                    }}
                  >
                    Подтвердить перевод
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => {
                      transfer.cancel()
                      update()
                    }}
                  >
                    Отменить перевод
                  </Button>
                </div>
              ) : (
                <Button variant="outline" onClick={reset}>
                  <Undo2 data-icon="inline-start" />
                  Сбросить демо
                </Button>
              )}
            </div>
          )}
        </CardContent>
        <CardFooter>
          <p className="secondary-copy">
            Учебный сценарий. Деньги и состояния вымышлены; банковский API не
            подключён.
          </p>
        </CardFooter>
      </Card>
      <Dialog open={reviewOpen} onOpenChange={closeReview}>
        <DialogContent
          finalFocus={() =>
            transfer.snapshot.stage === "review" ||
            transfer.snapshot.stage === "details"
              ? submitButton.current
              : statusHeading.current
          }
        >
          <DialogHeader>
            <DialogTitle>Проверьте перевод</DialogTitle>
            <DialogDescription>Анна Морозова · карта 9012</DialogDescription>
          </DialogHeader>
          <p className="dialog-amount">{money(snapshot.minor ?? 0)}</p>
          <dl className="details-list">
            <div>
              <dt>Комиссия</dt>
              <dd>0 ₽</dd>
            </div>
            {snapshot.note && (
              <div>
                <dt>Сообщение</dt>
                <dd>{snapshot.note}</dd>
              </div>
            )}
          </dl>
          <Alert role="note">
            <ShieldCheck aria-hidden="true" />
            <AlertTitle>Деньги ещё не отправлены</AlertTitle>
            <AlertDescription>
              Продолжение зарезервирует сумму в демо. Затем понадобится
              подтверждение.
            </AlertDescription>
          </Alert>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>
              Изменить
            </DialogClose>
            <Button
              onClick={() => {
                transfer.check()
                update()
                setReviewOpen(false)
              }}
            >
              Продолжить <ArrowRight data-icon="inline-end" />
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}
export default function Probe() {
  return (
    <>
      <a
        className="skip-link"
        href="#main"
        onClick={(event) => {
          event.preventDefault()
          document.getElementById("main")?.focus()
        }}
      >
        К основному содержимому
      </a>
      <header className="site-header">
        <div className="brand">
          <img src={mark} width="36" height="36" alt="" />
          SafeFlow
        </div>
        <span className="header-context">Компонентная проба · D-04</span>
        <Dialog>
          <DialogTrigger render={<Button variant="outline" />}>
            <CircleHelp data-icon="inline-start" />О пробе
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Проверяем компонентную основу</DialogTitle>
              <DialogDescription>
                React, shadcn/ui и принятый визуальный язык SafeFlow.
              </DialogDescription>
            </DialogHeader>
            <p>
              Здесь проверяются форма, диалоги, таблица, клавиатура и короткие
              переходы. Интерфейс использует вымышленные данные и сбрасывается
              при обновлении страницы.
            </p>
            <p>
              Это не новая главная клиента. Её содержание, полезные
              взаимодействия и движение будут дорабатываться отдельно.
            </p>
            <DialogFooter>
              <DialogClose render={<Button />}>Понятно</DialogClose>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </header>
      <main id="main" tabIndex={-1}>
        <div className="page-heading">
          <div>
            <p className="eyebrow">Переводы и история</p>
            <h1>Всё важное перед глазами.</h1>
            <p className="page-description">
              Принятое оформление в компонентах: крупные суммы, ясные действия,
              живая обратная связь.
            </p>
          </div>
          <Badge variant="secondary">Локальное демо</Badge>
        </div>
        <div className="workspace-grid">
          <TransferForm />
          <History />
        </div>
      </main>
    </>
  )
}
