import { useState, type FormEvent } from "react"
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronRight,
  Clock3,
  Eye,
  EyeOff,
  History as HistoryIcon,
  Info,
  Send,
} from "lucide-react"
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import {
  Field,
  FieldError,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog"
import CashFlow from "../src/workspace/CashFlow"
import TransferStory from "../src/workspace/TransferStory"
import { ReceiptPaper, ReceiptDownload } from "../src/workspace/Receipt"
import { operationAmount } from "../src/workspace/client-presentation.mjs"
import {
  contacts,
  thresholdMinor,
  type BankRecord,
  type BankState,
} from "./demo-bank"
import { Avatar, LinkButton } from "./presentation"
import { analystLink, money, outcome, receiptLink, reference } from "./format"

export function Activity({ records }: { records: BankRecord[] }) {
  return (
    <div className="operation-list">
      {records.map((item) => {
        const op = item.operation
        return (
          <a
            className="client-operation pages-operation"
            key={item.key}
            href={receiptLink(item)}
          >
            <Avatar name={op.recipient} />
            <span className="operation-person">
              <strong>{op.recipient}</strong>
              <span>{op.date} МСК</span>
            </span>
            <span
              className="operation-money"
              data-direction={op.direction ?? "outgoing"}
            >
              <strong>{operationAmount(op.amountMinor, op.direction)}</strong>
              <span>{outcome(item)}</span>
            </span>
            <ChevronRight size={18} />
          </a>
        )
      })}
    </div>
  )
}

export function Overview({
  state,
  begin,
}: {
  state: BankState
  begin: (id?: string) => void
}) {
  const [hidden, setHidden] = useState(false)
  const amount = (minor: number) => (hidden ? "••••" : money(minor))
  const pending = state.active?.operation.stage === "confirmation"
  return (
    <>
      <div className="client-heading">
        <h1>Добрый день, demo</h1>
      </div>
      <div className="client-home-grid">
        <Card className="client-balance">
          <CardHeader>
            <div className="balance-label">
              <CardDescription>Доступно для переводов</CardDescription>
              <Button
                size="icon"
                variant="ghost"
                aria-label={hidden ? "Показать баланс" : "Скрыть баланс"}
                aria-pressed={hidden}
                onClick={() => setHidden(!hidden)}
              >
                {hidden ? <EyeOff /> : <Eye />}
              </Button>
            </div>
            <CardTitle className="balance-number">
              {amount(state.transfer.available)}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="balance-breakdown">
              <span>
                На счёте <strong>{amount(state.transfer.total)}</strong>
              </span>
              <span>
                В резерве <strong>{amount(state.transfer.reserved)}</strong>
              </span>
            </div>
          </CardContent>
          <CardFooter>
            <Button onClick={() => begin()}>
              <Send />
              {pending ? "Продолжить перевод" : "Провести перевод"}
              <ArrowRight />
            </Button>
            <LinkButton
              variant="outline"
              className="balance-secondary"
              href={analystLink(state.records[0])}
            >
              Разобрать пример
            </LinkButton>
            <Dialog>
              <DialogTrigger
                render={
                  <Button className="balance-secondary" variant="outline" />
                }
              >
                О счёте
                <ChevronRight />
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Основной счёт</DialogTitle>
                  <DialogDescription>
                    Демонстрационный банк · Рубли
                  </DialogDescription>
                </DialogHeader>
                <p>
                  Доступный остаток равен сумме на счёте за вычетом резерва. На
                  момент открытия демо в резерве было {money(1220000)}. Если
                  перевод ждёт подтверждения, его сумма тоже попадает в резерв.
                </p>
              </DialogContent>
            </Dialog>
            <a className="balance-history" href="#client/history">
              <HistoryIcon size={20} />
              История операций
            </a>
          </CardFooter>
        </Card>
        <section className="client-recipients">
          <div className="client-section-heading">
            <h2>Быстрые переводы</h2>
          </div>
          <div className="recipient-grid">
            {contacts.map((person) => (
              <Button
                variant="ghost"
                className="recipient-button"
                key={person.id}
                onClick={() => begin(person.id)}
              >
                <Avatar name={person.name} />
                <span>
                  <strong>{person.name}</strong>
                  <small>Основной · {person.account}</small>
                </span>
                <ArrowUpRight />
              </Button>
            ))}
          </div>
        </section>
      </div>
      {pending && (
        <Alert>
          <Clock3 />
          <AlertTitle>Перевод ждёт подтверждения</AlertTitle>
          <AlertDescription>
            <a href="#client/transfer">
              Открыть перевод на {money(state.active!.operation.amountMinor)}
            </a>
          </AlertDescription>
        </Alert>
      )}
      <div className="client-lower-grid">
        <Card className="client-recent">
          <CardHeader>
            <div className="client-section-heading">
              <CardTitle>Последние операции</CardTitle>
              <LinkButton href="#client/history" variant="link">
                Вся история
                <ArrowRight />
              </LinkButton>
            </div>
          </CardHeader>
          <CardContent>
            <Activity records={state.records.slice(0, 5)} />
          </CardContent>
        </Card>
        <CashFlow
          operations={state.records.map((item) => item.operation)}
          hidden={hidden}
        />
      </div>
    </>
  )
}

export function History({ state }: { state: BankState }) {
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState("all")
  const rows = state.records.filter((item) => {
    const op = item.operation
    return (
      (filter === "all" ||
        op.stage === filter ||
        (op.direction ?? "outgoing") === filter) &&
      (op.recipient + " " + reference(item) + " " + op.note)
        .toLocaleLowerCase("ru")
        .includes(query.trim().toLocaleLowerCase("ru"))
    )
  })
  return (
    <>
      <div className="client-heading">
        <h1>История операций</h1>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Операции по счёту</CardTitle>
          <CardDescription>
            Откройте запись, чтобы посмотреть реквизиты или перейти к разбору.
          </CardDescription>
        </CardHeader>
        <CardContent className="pages-stack">
          <div className="history-controls">
            <Field>
              <FieldLabel htmlFor="history-query">
                Получатель, отправитель или номер
              </FieldLabel>
              <Input
                id="history-query"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="history-filter">Показать</FieldLabel>
              <NativeSelect
                id="history-filter"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <NativeSelectOption value="all">
                  Все операции
                </NativeSelectOption>
                <NativeSelectOption value="outgoing">
                  Переводы
                </NativeSelectOption>
                <NativeSelectOption value="incoming">
                  Поступления
                </NativeSelectOption>
                <NativeSelectOption value="confirmation">
                  Ожидают подтверждения
                </NativeSelectOption>
                <NativeSelectOption value="cancelled">
                  Отменены
                </NativeSelectOption>
              </NativeSelect>
            </Field>
          </div>
          {rows.length ? (
            <Activity records={rows} />
          ) : (
            <p className="client-quiet-note">По этим условиям операций нет.</p>
          )}
        </CardContent>
      </Card>
    </>
  )
}

export function Transfer({
  state,
  update,
  send,
}: {
  state: BankState
  update: (changes: { recipientId?: string; amount?: string }) => void
  send: () => void
}) {
  const { draft, transfer } = state
  const recipient = contacts.find(
    (contact) => contact.id === draft.recipientId
  )!
  const [failedAmount, setFailedAmount] = useState<string>()
  const error = failedAmount === draft.amount ? transfer.error : ""
  function submit(e: FormEvent) {
    e.preventDefault()
    setFailedAmount(draft.amount)
    send()
  }
  return (
    <>
      <div className="client-heading">
        <h1>Переводы</h1>
      </div>
      <div className="client-transfer-grid">
        <Card className="client-transfer-card" data-stage="details">
          <CardHeader>
            <CardTitle>Новый перевод</CardTitle>
            <CardDescription>
              С основного счёта · Доступно {money(transfer.available)}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="pages-stack">
              <FieldGroup>
                <Field>
                  <FieldLabel htmlFor="recipient">Получатель</FieldLabel>
                  <div className="pages-recipient">
                    <Avatar name={recipient.name} />
                    <NativeSelect
                      id="recipient"
                      value={draft.recipientId}
                      onChange={(e) => update({ recipientId: e.target.value })}
                    >
                      {contacts.map((p) => (
                        <NativeSelectOption key={p.id} value={p.id}>
                          {p.name} · {p.account}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </div>
                </Field>
                <Field data-invalid={Boolean(error)}>
                  <FieldLabel htmlFor="amount">Сумма перевода, ₽</FieldLabel>
                  <Input
                    id="amount"
                    inputMode="decimal"
                    autoComplete="off"
                    maxLength={24}
                    value={draft.amount}
                    onChange={(e) => update({ amount: e.target.value })}
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? "amount-error" : undefined}
                  />
                  {error && (
                    <FieldError id="amount-error" role="alert">
                      {error}
                    </FieldError>
                  )}
                </Field>
                <Field>
                  <FieldLabel>Комиссия</FieldLabel>
                  <strong>{money(0)}</strong>
                </Field>
              </FieldGroup>
              <div className="pages-presets" aria-label="Готовые суммы">
                {["1 000", "5 000", "10 000"].map((value) => (
                  <Button
                    variant="secondary"
                    size="sm"
                    type="button"
                    key={value}
                    onClick={() => update({ amount: value })}
                  >
                    {value} ₽
                  </Button>
                ))}
              </div>
              <Button type="submit">
                <Send data-icon="inline-start" />
                Отправить перевод
                <ArrowRight data-icon="inline-end" />
              </Button>
            </form>
          </CardContent>
        </Card>
        <aside className="client-side-stack">
          <TransferStory />
        </aside>
      </div>
    </>
  )
}

export function PaymentPage({
  item,
  confirm,
  cancel,
  begin,
}: {
  item: BankRecord
  confirm: () => void
  cancel: () => void
  begin: () => void
}) {
  const { operation } = item
  const settled = operation.stage === "settled"
  const pending = operation.stage === "confirmation"
  return (
    <>
      <div className="client-heading">
        <h1>
          {settled
            ? "Квитанция"
            : pending
              ? "Подтвердите перевод"
              : "Перевод отменён"}
        </h1>
      </div>
      <div className="pages-receipt-grid">
        {settled ? (
          <ReceiptPaper operation={operation} live />
        ) : (
          <Card>
            <CardHeader>
              <CardDescription>{reference(item)}</CardDescription>
              <CardTitle>
                {operationAmount(operation.amountMinor, operation.direction)}
              </CardTitle>
            </CardHeader>
            <CardContent className="pages-stack">
              <dl className="details-list">
                <div>
                  <dt>Получатель</dt>
                  <dd>{operation.recipient}</dd>
                </div>
                <div>
                  <dt>Счёт</dt>
                  <dd>{operation.recipientAccount}</dd>
                </div>
                <div>
                  <dt>Исход</dt>
                  <dd>{outcome(item)}</dd>
                </div>
              </dl>
              <Alert>
                <Info />
                <AlertTitle>
                  {pending ? "Сумма в резерве" : "Резерв снят"}
                </AlertTitle>
                <AlertDescription>
                  {pending
                    ? "Это первый перевод получателю на сумму от " +
                      money(thresholdMinor) +
                      ". Проверьте сумму и реквизиты."
                    : "Деньги остались на основном счёте."}
                </AlertDescription>
              </Alert>
            </CardContent>
            {pending && (
              <CardFooter>
                <Button onClick={confirm}>
                  <Check />
                  Подтвердить перевод
                </Button>
                <Button variant="outline" onClick={cancel}>
                  Отменить перевод
                </Button>
              </CardFooter>
            )}
          </Card>
        )}
        <Card className="pages-actions">
          <CardHeader>
            <CardTitle>
              {pending ? "Проверка операции" : "Эта операция"}
            </CardTitle>
            <CardDescription>
              Аналитик видит те же реквизиты и основание решения банка.
            </CardDescription>
          </CardHeader>
          <CardContent className="pages-stack">
            <LinkButton href={analystLink(item)}>
              Открыть у аналитика
              <ArrowRight />
            </LinkButton>
            {settled && <ReceiptDownload operation={operation} live />}
            {!pending && (
              <Button variant="outline" onClick={() => begin()}>
                <Send />
                Новый перевод
              </Button>
            )}
            <LinkButton href="#client/history" variant="link">
              <ArrowLeft />К истории операций
            </LinkButton>
          </CardContent>
        </Card>
      </div>
    </>
  )
}
