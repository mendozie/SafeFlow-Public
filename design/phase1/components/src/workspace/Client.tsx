import { useEffect, useLayoutEffect, useRef, useState } from "react"
import {
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  Bell,
  Check,
  ChevronRight,
  CircleHelp,
  Clock3,
  Eye,
  EyeOff,
  History,
  Plus,
  Send,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
} from "@/components/ui/card"
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
  DialogClose,
} from "@/components/ui/dialog"
import {
  Field,
  FieldLabel,
  FieldDescription,
  FieldError,
  FieldGroup,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { Badge } from "@/components/ui/badge"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import { useClientWorkspace, dateTime } from "../api/use-client-workspace"
import { accountWriteAllowed } from "../api/release-capabilities"
import { api, ApiError, errorMessage } from "../api/http"
import { warningEvent, warningMessage } from "../api/transfer-warning"
import { mayLeaveWorkspace, setDraftGuard } from "./draft-guard"
import type { Payment, User } from "../api/contracts"
import type { LiveOperation as Operation } from "../api/use-client-workspace"
import { contactName, operationAmount } from "./client-presentation.mjs"
import annaAvatar from "./assets/avatar-anna.webp"
import ivanAvatar from "./assets/avatar-ivan.webp"
import elenaAvatar from "./assets/avatar-elena.webp"
import CashFlow from "./CashFlow"
import CreditWorkspace from "./CreditWorkspace"
import successIllustration from "./assets/transfer-success.webp"
import { ReceiptButton } from "./Receipt"
import {
  clientAssessmentPresentation,
  clientOperationPresentation,
  clientTransferActions,
  type ClientAssessmentContext,
} from "../api/assessment-presentation"
import "./client.css"

const displayContact = (name: string) =>
  name.includes("·") ? name : contactName(name)
const portraits: Record<string, string> = {
  anna: annaAvatar,
  ivan: ivanAvatar,
  elena: elenaAvatar,
  alice: annaAvatar,
  bob: ivanAvatar,
  demo: elenaAvatar,
}
function ContactAvatar({
  name,
  id,
  initials,
}: {
  name: string
  id?: string
  initials?: string
}) {
  const [loadedSource, setLoadedSource] = useState("")
  const knownName = /^(Алиса|Анна)/.test(name)
    ? "alice"
    : /^(Борис|Иван)/.test(name)
      ? "bob"
      : /^(Демо|Елена)/.test(name)
        ? "demo"
        : ""
  const source = portraits[id ?? ""] ?? portraits[knownName]
  useEffect(() => {
    if (!source) return
    let active = true
    const image = new Image()
    image.onload = () => {
      if (active) setLoadedSource(source)
    }
    image.src = source
    return () => {
      active = false
    }
  }, [source])
  const loaded = source && loadedSource === source
  return (
    <span
      className="recipient-avatar decorative-art"
      aria-hidden="true"
      style={loaded ? { backgroundImage: `url(${source})` } : undefined}
    >
      {!loaded &&
        (initials ||
          name
            .split(/\s+/)
            .map((part) => part[0])
            .slice(0, 2)
            .join(""))}
    </span>
  )
}

const money = (minor: number) =>
  new Intl.NumberFormat("ru-RU", {
    style: "currency",
    currency: "RUB",
    maximumFractionDigits: 2,
  }).format(minor / 100)
const labels: Record<string, string> = {
  details: "Черновик",
  review: "Проверка реквизитов",
  confirmation: "Нужно подтверждение",
  cooling: "Пауза перед переводом",
  settled: "Исполнен",
  cancelled: "Отменён",
  declined: "Отклонён",
  error: "Статус уточняется",
  processing: "В обработке",
}
const journalLabels: Record<string, string> = {
  screening: "Начата проверка",
  awaiting_confirmation: "Запрошено подтверждение",
  cooling_off: "Началась пауза",
  ready: "Готов к исполнению",
  processing: "Обрабатывается",
  settled: "Исполнен",
  declined: "Отклонён",
  cancelled: "Отменён",
  expired: "Истёк срок подтверждения",
  failed: "Обработка не завершена",
  confirmed: "Намерение подтверждено",
  created: "Распоряжение принято",
  reserved: "Сумма зарезервирована",
  warning_shown: "Показано предупреждение",
  warning_closed: "Экран предупреждения закрыт",
  warning_confirm_clicked: "Клиент выбрал подтверждение",
  warning_cancel_clicked: "Клиент выбрал отмену",
}
const journalLabel = (kind: string) =>
  journalLabels[kind] ?? "Состояние обновлено"

function TransferExplanation({
  payment,
  assessmentContext,
}: {
  payment: Payment
  assessmentContext: ClientAssessmentContext
}) {
  const shown = clientAssessmentPresentation(payment, assessmentContext)
  return (
    <section aria-label="Объяснение проверки перевода">
      <p>
        <strong>{shown.title}</strong>
      </p>
      <p className="client-muted">{shown.detail}</p>
      {shown.reasons.length > 0 && (
        <ul>
          {shown.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      <p>{shown.nextAction}</p>
    </section>
  )
}

function OperationDetails({
  operation,
  active,
  accountName,
  onOpen,
  payment,
  assessmentContext,
}: {
  operation: Operation
  active: boolean
  accountName: string
  onOpen: () => void
  payment?: Payment
  assessmentContext: ClientAssessmentContext
}) {
  const incoming = operation.direction === "incoming"
  const amount = operationAmount(operation.amountMinor, operation.direction)
  const shown = clientOperationPresentation(
    {
      ...operation,
      statusLabel: operation.statusLabel ?? labels[operation.stage],
    },
    assessmentContext
  )
  const status = shown.status
  return (
    <Dialog>
      <DialogTrigger
        render={<Button variant="ghost" className="client-operation" />}
        aria-label={`Операция ${operation.id}: ${displayContact(operation.recipient)}, ${incoming ? "Поступление" : "Перевод"}, ${amount}, ${status}, ${operation.date}`}
      >
        <ContactAvatar name={operation.recipient} />
        <span className="operation-person">
          <strong>{displayContact(operation.recipient)}</strong>
          <span>{operation.date} · время банка</span>
          {operation.requestDate && (
            <small>Запрос: {operation.requestDate} МСК</small>
          )}
        </span>
        <span
          className="operation-money"
          data-direction={operation.direction || "outgoing"}
        >
          <strong>{amount}</strong>
          <span data-status={shown.statusKey}>{status}</span>
        </span>
        <ChevronRight size={18} />
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{displayContact(operation.recipient)}</DialogTitle>
          <DialogDescription>
            {incoming ? "Поступление" : "Перевод"} · {operation.id}
          </DialogDescription>
        </DialogHeader>
        <div
          className="client-dialog-amount"
          data-direction={operation.direction || "outgoing"}
        >
          {amount}
        </div>
        <Badge variant="secondary">{status}</Badge>
        <dl className="details-list">
          <div>
            <dt>Время учебного банка (МСК)</dt>
            <dd>{operation.date}</dd>
          </div>
          {operation.requestDate && (
            <div>
              <dt>Запрос пользователя (реальное время, МСК)</dt>
              <dd>{operation.requestDate}</dd>
            </div>
          )}
          <div>
            <dt>{incoming ? "На счёт" : "Со счёта"}</dt>
            <dd>{accountName}</dd>
          </div>
          {operation.note && (
            <div>
              <dt>Сообщение</dt>
              <dd>{operation.note}</dd>
            </div>
          )}
        </dl>
        <p className="client-muted">{shown.moneyDetail}</p>
        {payment && (
          <TransferExplanation
            payment={payment}
            assessmentContext={assessmentContext}
          />
        )}
        <DialogFooter>
          <Button render={<a href={`#client/history/${operation.id}`} />} nativeButton={false}>
            Разобрать операцию
          </Button>
          {shown.statusKey === "settled" && (
            <ReceiptButton operation={operation} live />
          )}
          {active && (
            <DialogClose onClick={onOpen} render={<Button />}>
              Перейти к переводу
              <ArrowRight />
            </DialogClose>
          )}
          <DialogClose render={<Button variant="outline" />}>
            Закрыть
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export default function Client({ page, user, paymentId }: { page: string; user: User; paymentId?: string }) {
  const session = useClientWorkspace(user, paymentId)
  const assessmentContext: ClientAssessmentContext = {
    uncertain: session.uncertain,
    currentPaymentId: session.current?.id,
  }
  const { snapshot, recipients } = session
  const readOnly = !accountWriteAllowed(session.selectedAccount)
  const [hidden, setHidden] = useState(false)
  const [query, setQuery] = useState("")
  const [recipientQuery, setRecipientQuery] = useState("")
  const [filter, setFilter] = useState("all")
  const [recipientTouched, setRecipientTouched] = useState(false)
  const stageHeading = useRef<HTMLHeadingElement>(null)
  const amountInput = useRef<HTMLInputElement>(null)
  const previousStage = useRef(snapshot.transfer.stage)
  const s = snapshot.transfer
  const draft = snapshot.draft
  const warningId =
    page === "client/transfer" && paymentId === session.current?.id && !session.loading && !readOnly && !session.uncertain &&
    session.current?.allowed_actions.includes("cancel") ? session.current.id : null
  const [shownId, setShownId] = useState("")
  const [warningError, setWarningError] = useState("")
  const [warningRetry, setWarningRetry] = useState(0)
  const currentPayment = session.current
  const recoverWarning = useRef(session.recover)
  useEffect(() => { recoverWarning.current = session.recover }, [session.recover])
  useEffect(() => {
    if (!warningId) return
    let active = true
    const recordShow = warningEvent(warningId, "shown", api)
    recordShow.then(payment => {
      if (!active) return
      setWarningError("")
      if (payment.allowed_actions.includes("cancel")) setShownId(warningId)
      else void recoverWarning.current()
    }).catch(cause => {
      if (!active) return
      if (cause instanceof ApiError && cause.status === 409) void recoverWarning.current()
      else setWarningError(errorMessage(cause))
    })
    const startingHash = window.location.hash
    return () => {
      active = false
      if (window.location.hash !== startingHash) {
        void recordShow.then(() => warningEvent(warningId, "closed", api)).catch(() => {})
      }
    }
  }, [warningId, warningRetry])
  useEffect(() => {
    if (page === "client/transfer" && !paymentId && currentPayment?.allowed_actions.length) {
      window.location.replace(`#client/transfer/${currentPayment.id}`)
    }
  }, [page, paymentId, currentPayment])
  const warningPending = !!session.current?.allowed_actions.includes("cancel") &&
    (!warningId || warningId !== shownId)
  const draftAtRisk =
    !session.current && (!!draft.amount || !!draft.note || recipientTouched)
  useEffect(() => {
    if (!draftAtRisk) return
    const leave = (next?: string) =>
      (!!next && ["client", "client/credit", "client/transfer", "client/history"].includes(next) && !paymentId) ||
      window.confirm("Черновик перевода не сохранён. Покинуть его?")
    const beforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ""
    }
    setDraftGuard(leave)
    window.addEventListener("beforeunload", beforeUnload)
    return () => {
      setDraftGuard(null)
      window.removeEventListener("beforeunload", beforeUnload)
    }
  }, [draftAtRisk, paymentId])
  const recipient = recipients.find((r) => r.id === draft.recipientId) ?? {
    id: draft.recipientId,
    name: session.current?.target_name ?? "Выберите получателя",
    account: session.current?.target ?? "",
    initials: "",
    avatar: undefined,
  }
  const operations = snapshot.operations
  const currentOperation = operations.find((operation) => operation.id === session.current?.id)
  const pending = ["confirmation", "cooling", "error"].includes(s.stage)
  const requiresConfirmation =
    session.current?.policy?.requires_confirmation === true
  const actionablePayments = session.payments.filter(
    (payment) =>
      payment.source === session.source && payment.allowed_actions.length > 0
  )
  const actionRequired =
    s.stage === "confirmation" ||
    s.stage === "error" ||
    (s.stage === "cooling" && requiresConfirmation && !s.confirmed)
  const terminal =
    ["settled", "cancelled", "declined"].includes(s.stage) ||
    (session.current?.state === "failed" && !session.uncertain)
  const transferActions = clientTransferActions({
    stage: s.stage,
    uncertain: session.uncertain,
    allowedActions: session.current?.allowed_actions,
    requiresConfirmation,
    terminal,
  })
  const act = (action: () => void | Promise<void>) => {
    void action()
  }
  const begin = (recipientId?: string) => {
    if (readOnly) return
    if (!mayLeaveWorkspace()) return
    session.startNew(recipientId)
    setRecipientTouched(!!recipientId)
    window.location.hash = "client/transfer"
  }
  useLayoutEffect(() => {
    if (previousStage.current !== s.stage && page === "client/transfer") {
      if (s.stage === "details") amountInput.current?.focus()
      else stageHeading.current?.focus()
    }
    previousStage.current = s.stage
  }, [s.stage, page])
  const display = (minor: number) => (hidden ? "••••••" : money(minor))
  const accountName = session.selectedAccount?.name ?? "Счёт"
  const canOpen = (id: string) =>
    session.payments.some(
      (payment) =>
        payment.id === id &&
        payment.source === session.source &&
        payment.allowed_actions.length > 0
    )
  const openOperation = (id: string) => {
    if (!mayLeaveWorkspace()) return
    window.location.assign(`#client/transfer/${id}`)
  }
  if (session.loading)
    return (
      <div className="client-workspace">
        <Alert role="status">
          <AlertTitle>Загружаем счета</AlertTitle>
          <AlertDescription>Получаем состояние банка.</AlertDescription>
        </Alert>
      </div>
    )
  if (paymentId && session.current?.id !== paymentId)
    return <section className="client-workspace">
      <p role="alert">{session.error || "Эта операция недоступна."}</p>
      <a href="#client/transfer">К переводу</a>
    </section>
  if (!session.selectedAccount)
    return (
      <div className="client-workspace">
        <Alert>
          <AlertTitle>
            {session.error ? "Банк недоступен" : "Нет доступных счетов"}
          </AlertTitle>
          <AlertDescription>
            {session.error || "Для этого пользователя счета пока не созданы."}
          </AlertDescription>
        </Alert>
        <Button onClick={() => void session.refresh()}>Обновить</Button>
      </div>
    )
  const reserveDialog = (
    <Dialog>
      <DialogTrigger
        render={<Button variant="ghost" className="balance-detail" />}
      >
        В резерве <strong>{display(s.reserved)}</strong>
        <CircleHelp size={17} />
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Деньги в резерве</DialogTitle>
          <DialogDescription>
            Они входят в остаток на счёте, но пока недоступны для нового
            перевода.
          </DialogDescription>
        </DialogHeader>
        <div className="client-dialog-amount">{display(s.reserved)}</div>
        {session.payments
          .filter(
            (payment) =>
              payment.source === session.source &&
              [
                "screening",
                "awaiting_confirmation",
                "cooling_off",
                "ready",
                "processing",
              ].includes(payment.state)
          )
          .map((payment) => (
            <div className="reserve-item" key={payment.id}>
              <span>
                {payment.target_name}
                <small>{journalLabel(payment.state)}</small>
              </span>
              <strong>{display(Number(payment.amount_minor))}</strong>
            </div>
          ))}
        <DialogFooter>
          {pending && (
            <DialogClose
              nativeButton={false}
              render={
                <Button
                  render={<a href="#client/transfer" />}
                  nativeButton={false}
                />
              }
            >
              Открыть текущий перевод
            </DialogClose>
          )}
          <DialogClose render={<Button variant="outline" />}>
            Понятно
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
  return (
    <div className="client-workspace" data-page={page}>
      {readOnly && (
        <Alert>
          <AlertTitle>Счёт в режиме просмотра</AlertTitle>
          <AlertDescription>
            Здесь доступны состояние и история. Для знакомства с переводами
            используйте учебный вход на экране авторизации.
          </AlertDescription>
        </Alert>
      )}
      {session.accountNotice && <p role="status">{session.accountNotice}</p>}
      {session.error && (
        <Alert role="alert">
          <AlertTitle>Не удалось обновить данные</AlertTitle>
          <AlertDescription>{session.error}</AlertDescription>
          <Button
            variant="outline"
            disabled={session.busy}
            onClick={() => void session.refresh()}
          >
            Повторить
          </Button>
        </Alert>
      )}
      {session.busy && <p role="status">Запрос выполняется…</p>}

      <div className="client-topline">
        <nav className="client-nav" aria-label="Разделы банка">
          {[
            ["client", "Обзор"],
            ["client/credit", "Кредитная карта"],
            ["client/transfer", "Переводы"],
            ["client/history", "История"],
          ].map(([href, title]) => (
            <a
              key={href}
              href={`#${href}`}
              aria-current={page === href ? "page" : undefined}
            >
              {title}
            </a>
          ))}
        </nav>
        <Field className="client-account-picker" orientation="horizontal">
          <FieldLabel htmlFor="source-account">Счёт</FieldLabel>
          <NativeSelect
            id="source-account"
            value={session.source}
            disabled={session.busy || session.uncertain || !!paymentId}
            onChange={(event) => {
              if (!mayLeaveWorkspace()) {
                event.target.value = session.source
                return
              }
              setRecipientTouched(false)
              void session.selectAccount(event.target.value)
            }}
          >
            {session.accounts.map((account) => (
              <NativeSelectOption key={account.id} value={account.id}>
                {account.world_name} · {account.name}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Field>
        <Dialog>
          <DialogTrigger render={<Button variant="outline" />}>
            <Bell />
            События
            {(actionRequired || actionablePayments.length > 0) && (
              <span className="notice-dot" />
            )}
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>События по вашим деньгам</DialogTitle>
              <DialogDescription>
                Изменения статуса и действия по переводам.
              </DialogDescription>
            </DialogHeader>
            {actionRequired ? (
              <Alert>
                <Bell />
                <AlertTitle>{labels[s.stage]}</AlertTitle>
                <AlertDescription>
                  {recipient.name} · {money(s.minor || 0)}
                </AlertDescription>
              </Alert>
            ) : actionablePayments.length === 0 ? (
              <p>Сейчас нет действий, которые требуют вашего внимания.</p>
            ) : (
              <p>Есть переводы, которые ожидают вашего решения.</p>
            )}
            {actionablePayments.map((payment) => (
              <DialogClose
                key={payment.id}
                render={<Button variant="outline" />}
                onClick={() => openOperation(payment.id)}
              >
                {payment.target_name} · {money(Number(payment.amount_minor))} ·
                Открыть
              </DialogClose>
            ))}
            <p className="client-muted">
              Последние события сохранены в журнале банка.
            </p>
            <ol className="operation-list">
              {session.payments
                .flatMap((payment) =>
                  payment.journal.map((entry, index) => (
                    <li key={`${payment.id}-${index}`}>
                      <strong>{payment.target_name}</strong> ·{" "}
                      {journalLabel(entry.kind)}
                      <small> {dateTime(entry.at)}</small>
                    </li>
                  ))
                )
                .slice(0, 20)}
            </ol>
            <DialogFooter>
              {actionRequired && (
                <DialogClose
                  nativeButton={false}
                  render={
                    <Button
                      render={<a href="#client/transfer" />}
                      nativeButton={false}
                    />
                  }
                >
                  Открыть перевод
                  <ArrowRight />
                </DialogClose>
              )}
              <DialogClose render={<Button variant="outline" />}>
                Закрыть
              </DialogClose>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>

      {session.selectedAccount.world_clock && (
        <details className="client-clock-note">
          <summary>
            <Clock3 aria-hidden="true" />
            <span>
              Время учебного банка{" "}
              <strong>
                {dateTime(session.selectedAccount.world_clock)} МСК
              </strong>
            </span>
            <Badge variant="outline">Виртуальное</Badge>
          </summary>
          <p>
            Это часы выбранного синтетического мира. Время банковских событий в
            истории может отличаться от часов компьютера и меняется при
            продвижении времени в лаборатории. Если сохранено время
            пользовательского запроса, оно показано отдельно.
          </p>
        </details>
      )}
      {page === "client" && (
        <>
          <div className="client-heading">
            <div>
              <h1>Добрый день, {user.username}</h1>
            </div>
          </div>
          <div className="client-home-grid">
            <Card className="client-balance">
              <CardHeader>
                <div className="balance-label">
                  <CardDescription>Доступно для переводов</CardDescription>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={hidden ? "Показать баланс" : "Скрыть баланс"}
                    aria-pressed={hidden}
                    onClick={() => setHidden(!hidden)}
                  >
                    {hidden ? <EyeOff /> : <Eye />}
                  </Button>
                </div>
                <CardTitle
                  className="balance-number"
                  data-testid="available-balance"
                >
                  {display(s.available)}
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="balance-breakdown">
                  <span>
                    На счёте <strong>{display(s.total)}</strong>
                  </span>
                  {reserveDialog}
                </div>
              </CardContent>
              <CardFooter>
                <Button disabled={readOnly} onClick={() => begin()}>
                  <Send />{" "}
                  {pending || s.stage === "review"
                    ? "Продолжить перевод"
                    : "Провести перевод"}
                  <ArrowRight />
                </Button>
                {user.roles.includes("analyst") && (
                  <Button variant="outline" className="balance-secondary" render={<a href="#analyst/examples" />} nativeButton={false}>
                    Разобрать пример
                  </Button>
                )}
                <Dialog>
                  <DialogTrigger
                    render={
                      <Button
                        variant="outline"
                        className="balance-secondary"
                      />
                    }
                  >
                    О счёте
                    <ChevronRight />
                  </DialogTrigger>
                  <DialogContent>
                    <DialogHeader>
                      <DialogTitle>{accountName}</DialogTitle>
                      <DialogDescription>
                        Синтетический счёт в рублях · {session.source}
                      </DialogDescription>
                    </DialogHeader>
                    <dl className="details-list">
                      <div>
                        <dt>Остаток</dt>
                        <dd>{display(s.total)}</dd>
                      </div>
                      <div>
                        <dt>В резерве</dt>
                        <dd>{display(s.reserved)}</dd>
                      </div>
                      <div>
                        <dt>Доступно</dt>
                        <dd>{display(s.available)}</dd>
                      </div>
                    </dl>
                    <p className="client-muted">
                      Доступно = остаток − резерв. Данные сохранены в банке;
                      деньги учебные.
                    </p>
                    <DialogFooter>
                      <DialogClose render={<Button />}>Понятно</DialogClose>
                    </DialogFooter>
                  </DialogContent>
                </Dialog>
                <a href="#client/history" className="balance-history">
                  <History size={20} />
                  История операций
                </a>
              </CardFooter>
            </Card>
            <section
              className="client-recipients"
              aria-labelledby="recipients-title"
            >
              <div className="client-section-heading">
                <h2 id="recipients-title">Быстрые переводы</h2>
              </div>
              <div className="recipient-grid">
                {recipients.map((r) => (
                  <Button
                    key={r.id}
                    variant="ghost"
                    className="recipient-button"
                    disabled={readOnly}
                    title={`${displayContact(r.name)} · ${r.account}`}
                    onClick={() => begin(r.id)}
                  >
                    <ContactAvatar
                      name={r.name}
                      id={r.avatar}
                      initials={r.initials}
                    />
                    <span>
                      <strong>{displayContact(r.name)}</strong>
                      <small>
                        {pending || s.stage === "review"
                          ? "Открыть текущий перевод"
                          : r.account.split(" · ").at(-1)}
                      </small>
                    </span>
                    <ArrowUpRight />
                  </Button>
                ))}
              </div>
            </section>
          </div>
          {actionRequired && (
            <div className="client-action-banner" role="status">
              <span className="action-symbol">
                <Bell />
              </span>
              <div>
                <strong>
                  {s.stage === "error"
                    ? "Уточним статус перевода"
                    : s.stage === "cooling"
                      ? "Подтвердите намерение перевести деньги"
                      : "Подтвердите перевод"}
                </strong>
                <p>
                  {recipient.name} · {money(s.minor || 0)}.{" "}
                  {s.stage === "cooling"
                    ? "Деньги останутся в резерве до конца паузы."
                    : "Откройте операцию, чтобы продолжить."}
                </p>
              </div>
              <Button
                onClick={() => {
                  window.location.hash = "client/transfer"
                }}
              >
                Открыть
                <ArrowRight />
              </Button>
            </div>
          )}
          {!actionRequired && ["review", "cooling"].includes(s.stage) && (
            <div className="client-draft-banner">
              <Clock3 />
              <span>
                {s.stage === "review"
                  ? "Вы остановились на проверке перевода."
                  : "Перевод ожидает окончания паузы."}
              </span>
              <Button
                variant="link"
                onClick={() => {
                  window.location.hash = "client/transfer"
                }}
              >
                Продолжить
              </Button>
            </div>
          )}

          <div className="client-lower-grid">
            <Card className="client-recent">
              <CardHeader>
                <div className="client-section-heading">
                  <CardTitle>Последние операции</CardTitle>
                  <Button
                    variant="link"
                    render={<a href="#client/history" />}
                    nativeButton={false}
                  >
                    Вся история
                    <ArrowRight />
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="operation-list">
                {!operations.length && (
                  <p className="client-quiet-note">
                    Операций пока нет. Создайте перевод - здесь появятся его
                    статус и детали.
                  </p>
                )}
                {operations.slice(0, 5).map((op) => (
                  <OperationDetails
                    key={op.id}
                    operation={op}
                    active={canOpen(op.id)}
                    accountName={accountName}
                    assessmentContext={assessmentContext}
                    onOpen={() => openOperation(op.id)}
                    payment={session.payments.find(
                      (payment) =>
                        payment.id === op.id &&
                        payment.source === session.source
                    )}
                  />
                ))}
              </CardContent>
            </Card>
            <aside className="client-side-stack">
              <CashFlow operations={operations} hidden={hidden} />
              <div className="client-quiet-note">
                <ArrowDownLeft />
                <p>
                  Все движения по счёту - в истории. Откройте операцию, чтобы
                  увидеть её статус и детали.
                </p>
              </div>
            </aside>
          </div>
        </>
      )}

      {page === "client/credit" &&
        session.selectedAccount?.kind === "primary" && (
          <CreditWorkspace
            key={`${user.id}:${session.selectedAccount.id}`}
            user={user}
            account={session.selectedAccount}
            hidden={hidden}
            onToggleHidden={() => setHidden((value) => !value)}
            onChanged={() => void session.refresh()}
          />
        )}

      {page === "client/credit" &&
        session.selectedAccount?.kind !== "primary" && (
          <section className="credit-unavailable">
            <h1>Кредитная карта</h1>
            <Alert>
              <AlertTitle>Выберите основной счёт</AlertTitle>
              <AlertDescription>
                Кредитная карта связана с основным счётом. Выберите его в списке
                счетов сверху.
              </AlertDescription>
            </Alert>
          </section>
        )}

      {page === "client/history" && (
        <>
          <div className="client-heading">
            <div>
              <p className="eyebrow">Все движения по счёту</p>
              <h1>История операций</h1>
            </div>
            <Button disabled={readOnly} onClick={() => begin()}>
              <Plus />
              Перевести
            </Button>
          </div>
          <Card>
            <CardHeader>
              <CardTitle>{accountName}</CardTitle>
              <CardDescription>
                Доступно {display(s.available)} · в резерве{" "}
                {display(s.reserved)}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="history-controls">
                <Field>
                  <FieldLabel htmlFor="history-search">
                    Получатель или номер операции
                  </FieldLabel>
                  <Input
                    id="history-search"
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Найти в истории"
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="history-status">Статус</FieldLabel>
                  <NativeSelect
                    id="history-status"
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                  >
                    <NativeSelectOption value="all">
                      Все операции
                    </NativeSelectOption>
                    <NativeSelectOption value="active">
                      В процессе
                    </NativeSelectOption>
                    <NativeSelectOption value="settled">
                      Исполненные
                    </NativeSelectOption>
                    <NativeSelectOption value="cancelled">
                      Отменённые и отклонённые
                    </NativeSelectOption>
                  </NativeSelect>
                </Field>
              </div>
              <div className="operation-list">
                {operations
                  .filter(
                    (op) =>
                      `${op.recipient} ${op.id}`
                        .toLocaleLowerCase("ru")
                        .includes(query.trim().toLocaleLowerCase("ru")) &&
                      (filter === "all" ||
                        (filter === "active"
                          ? !["settled", "cancelled", "declined"].includes(
                              op.stage
                            )
                          : filter === "cancelled"
                            ? ["cancelled", "declined"].includes(op.stage)
                            : op.stage === filter))
                  )
                  .map((op) => (
                    <OperationDetails
                      key={op.id}
                      operation={op}
                      active={canOpen(op.id)}
                      accountName={accountName}
                      assessmentContext={assessmentContext}
                      onOpen={() => openOperation(op.id)}
                      payment={session.payments.find(
                        (payment) =>
                          payment.id === op.id &&
                          payment.source === session.source
                      )}
                    />
                  ))}
              </div>
              {operations.filter(
                (op) =>
                  `${op.recipient} ${op.id}`
                    .toLowerCase()
                    .includes(query.trim().toLowerCase()) &&
                  (filter === "all" ||
                    (filter === "active"
                      ? !["settled", "cancelled", "declined"].includes(op.stage)
                      : filter === "cancelled"
                        ? ["cancelled", "declined"].includes(op.stage)
                        : op.stage === filter))
              ).length === 0 && (
                <div className="client-empty">
                  <History />
                  <h2>Операции не найдены</h2>
                  <p>Попробуйте другое имя или уберите фильтр.</p>
                  <Button
                    variant="outline"
                    onClick={() => {
                      setQuery("")
                      setFilter("all")
                    }}
                  >
                    Сбросить поиск
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}

      {page === "client/transfer" && (
        <>
          <div className="client-heading">
            <div>
              <p className="eyebrow">Перевод со счёта · {accountName}</p>
              <h1>{session.current ? "Перевод" : "Новый перевод"}</h1>
            </div>
            <span className="transfer-available">
              Доступно{" "}
              <strong data-testid="transfer-available">
                {display(s.available)}
              </strong>
            </span>
          </div>
          <div className="client-transfer-grid">
            <Card className="client-transfer-card" data-stage={s.stage}>
              <CardHeader>
                {s.stage === "settled" && (
                  <div
                    className="success-art decorative-art"
                    aria-hidden="true"
                    style={{ backgroundImage: `url(${successIllustration})` }}
                  />
                )}
                <CardTitle>
                  <h2 ref={stageHeading} tabIndex={-1}>
                    {s.stage === "details"
                      ? "Кому и сколько?"
                      : s.stage === "review"
                        ? "Всё верно?"
                        : s.stage === "settled"
                          ? "Перевод исполнен"
                          : s.stage === "cancelled"
                            ? session.current?.state === "expired"
                              ? "Истёк срок подтверждения"
                              : "Перевод отменён"
                            : s.stage === "declined"
                              ? "Перевод отклонён"
                              : s.stage === "error"
                                ? session.current?.state === "failed"
                                  ? "Ошибка обработки"
                                  : "Уточняем статус"
                                : s.stage === "processing"
                                  ? "Перевод обрабатывается"
                                  : s.stage === "cooling"
                                    ? "Перевод на паузе"
                                    : "Подтвердите перевод"}
                  </h2>
                </CardTitle>
                <CardDescription>
                  {s.stage === "details"
                    ? "Выберите получателя и укажите сумму."
                    : s.stage === "review"
                      ? "Проверьте детали перед отправкой. Деньги ещё не в резерве."
                      : s.stage === "settled"
                        ? "Деньги списаны со счёта. Операция сохранена в истории."
                        : s.stage === "cancelled" || s.stage === "declined"
                          ? "Деньги не списаны. Резерв освобождён."
                          : s.stage === "error"
                            ? "Ответ пока не получен. Не создавайте повторный перевод."
                            : s.stage === "processing"
                              ? "Банк обрабатывает распоряжение. Статус обновится автоматически."
                              : s.stage === "cooling"
                                ? "Подтверждение не сокращает паузу. Сумма пока в резерве."
                                : "Прочитайте детали и подтвердите своё намерение."}
                </CardDescription>
              </CardHeader>
              <CardContent>
                {s.stage === "details" ? (
                  <form
                    id="transfer-form"
                    noValidate
                    onSubmit={(e) => {
                      e.preventDefault()
                      if (!readOnly) void session.submit()
                    }}
                  >
                    <FieldGroup>
                      <Field>
                        <FieldLabel htmlFor="recipient">Получатель</FieldLabel>
                        <Dialog
                          onOpenChange={(open) => {
                            if (open) setRecipientQuery("")
                          }}
                        >
                          <DialogTrigger
                            id="recipient"
                            title={`${displayContact(recipient.name)} · ${recipient.account}`}
                            render={
                              <Button
                                variant="outline"
                                className="recipient-picker"
                              />
                            }
                          >
                            <ContactAvatar
                              name={recipient.name}
                              id={recipient.avatar}
                            />
                            <span>
                              <strong>{displayContact(recipient.name)}</strong>
                              <small>{recipient.account}</small>
                            </span>
                            <ChevronRight />
                          </DialogTrigger>
                          <DialogContent>
                            <DialogHeader>
                              <DialogTitle>Выберите получателя</DialogTitle>
                              <DialogDescription>
                                Имя и название счёта помогут найти
                                нужного человека.
                              </DialogDescription>
                            </DialogHeader>
                            <Field>
                              <FieldLabel htmlFor="recipient-search">
                                Поиск получателя
                              </FieldLabel>
                              <Input
                                id="recipient-search"
                                value={recipientQuery}
                                onChange={(e) =>
                                  setRecipientQuery(e.target.value)
                                }
                                placeholder="Имя или название счёта"
                              />
                            </Field>
                            <div className="recipient-options">
                              {recipients
                                .filter((r) =>
                                  `${r.name} ${r.account}`
                                    .toLocaleLowerCase("ru")
                                    .includes(
                                      recipientQuery
                                        .trim()
                                        .toLocaleLowerCase("ru")
                                    )
                                )
                                .map((r) => (
                                  <DialogClose
                                    key={r.id}
                                    title={`${displayContact(r.name)} · ${r.account}`}
                                    render={
                                      <Button
                                        variant="ghost"
                                        className="recipient-picker"
                                      />
                                    }
                                    onClick={() => {
                                      setRecipientTouched(true)
                                      act(() =>
                                        session.updateDraft({
                                          recipientId: r.id,
                                        })
                                      )
                                    }}
                                  >
                                    <ContactAvatar
                                      name={r.name}
                                      id={r.avatar}
                                    />
                                    <span>
                                      <strong>{displayContact(r.name)}</strong>
                                      <small>Счёт {r.account}</small>
                                    </span>
                                    {recipient.id === r.id && <Check />}
                                  </DialogClose>
                                ))}
                              {!recipients.some((r) =>
                                `${r.name} ${r.account}`
                                  .toLocaleLowerCase("ru")
                                  .includes(
                                    recipientQuery
                                      .trim()
                                      .toLocaleLowerCase("ru")
                                  )
                              ) && (
                                <p role="status">
                                  Получатель не найден. Попробуйте имя или
                                  название счёта.
                                </p>
                              )}
                            </div>
                          </DialogContent>
                        </Dialog>
                      </Field>
                      <Field data-invalid={!!s.error}>
                        <FieldLabel htmlFor="transfer-amount">
                          Сумма, ₽
                        </FieldLabel>
                        <Input
                          ref={amountInput}
                          id="transfer-amount"
                          autoComplete="off"
                          inputMode="decimal"
                          className="amount-input"
                          value={draft.amount}
                          maxLength={24}
                          onBlur={session.validateAmount}
                          onChange={(e) =>
                            act(() =>
                              session.updateDraft({ amount: e.target.value })
                            )
                          }
                          aria-invalid={!!s.error}
                          aria-describedby={
                            s.error ? "transfer-error" : "amount-hint"
                          }
                        />
                        <FieldDescription id="amount-hint">
                          До {display(s.available)} · комиссия 0 ₽
                        </FieldDescription>
                        {s.error && (
                          <FieldError id="transfer-error" role="alert">
                            {s.error}
                          </FieldError>
                        )}
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="transfer-note">
                          Сообщение получателю
                        </FieldLabel>
                        <Textarea
                          id="transfer-note"
                          aria-describedby="transfer-note-hint"
                          maxLength={280}
                          rows={2}
                          value={draft.note}
                          onChange={(e) =>
                            act(() =>
                              session.updateDraft({ note: e.target.value })
                            )
                          }
                          placeholder="Например, за билеты"
                        />
                        <FieldDescription id="transfer-note-hint">
                          Необязательно · до 280 символов
                        </FieldDescription>
                      </Field>
                    </FieldGroup>
                  </form>
                ) : (
                  <div key={s.stage} className="client-transfer-state">
                    <div className="transfer-person">
                      <ContactAvatar
                        name={recipient.name}
                        id={recipient.avatar}
                      />
                      <div>
                        <strong>{displayContact(recipient.name)}</strong>
                        <p>{recipient.account}</p>
                      </div>
                      {s.stage === "settled" && (
                        <span className="transfer-success">
                          <Check />
                        </span>
                      )}
                    </div>
                    <div className="transfer-amount">
                      {s.stage === "settled" ? operationAmount(s.minor || 0) : money(s.minor || 0)}
                    </div>
                    {terminal && <p className="transfer-final-available">
                      Доступно на счёте <strong>{display(s.available)}</strong>
                    </p>}
                    {warningId && (
                      <Alert className="transfer-warning">
                        <Bell aria-hidden="true" />
                        <AlertTitle>Деньги в резерве. Получатель их ещё не получил</AlertTitle>
                        <AlertDescription>{warningMessage}.</AlertDescription>
                        {warningError && <div role="alert">{warningError} <Button variant="link"
                          onClick={() => setWarningRetry(value => value + 1)}>Повторить</Button></div>}
                      </Alert>
                    )}
                    <dl className="details-list">
                      <div>
                        <dt>Комиссия</dt>
                        <dd>0 ₽</dd>
                      </div>
                      <div>
                        <dt>Списание</dt>
                        <dd>
                          {s.stage === "settled"
                            ? "Выполнено"
                            : s.stage === "error"
                              ? "Уточняется"
                              : "Не выполнено"}
                        </dd>
                      </div>
                      <div>
                        <dt>Статус</dt>
                        <dd>
                          {session.current?.state === "expired"
                            ? "Истёк срок подтверждения"
                            : session.current?.state === "failed"
                              ? "Обработка завершилась ошибкой"
                              : labels[s.stage]}
                        </dd>
                      </div>
                      {draft.note && (
                        <div>
                          <dt>Сообщение</dt>
                          <dd>{draft.note}</dd>
                        </div>
                      )}
                      {warningId && session.current?.deadline && <div>
                        <dt>Срок подтверждения</dt><dd>{dateTime(session.current.deadline)} МСК</dd>
                      </div>}
                    </dl>
                    {s.stage === "cooling" && (
                      <Alert>
                        <Clock3 />
                        <AlertTitle>
                          {!requiresConfirmation
                            ? "Ожидается окончание паузы"
                            : s.confirmed
                              ? "Намерение подтверждено"
                              : "Ожидается ваше подтверждение"}
                        </AlertTitle>
                        <AlertDescription>
                          Окончание паузы:{" "}
                          {session.current?.not_before
                            ? dateTime(session.current.not_before)
                            : "срок уточняется"}
                          .
                        </AlertDescription>
                      </Alert>
                    )}
                  </div>
                )}
              </CardContent>
              <CardFooter className="transfer-actions">
                {transferActions.submit && (
                  <Button
                    type="submit"
                    form="transfer-form"
                    disabled={session.busy || !recipients.length || readOnly}
                  >
                    Перевести деньги
                    <ArrowRight />
                  </Button>
                )}
                {transferActions.confirm && (
                  <Button
                    disabled={session.busy || readOnly || warningPending}
                    onClick={() => act(() => session.confirm())}
                  >
                    Подтвердить перевод
                    <Check />
                  </Button>
                )}
                {transferActions.confirmIntent && (
                  <Button
                    disabled={
                      s.confirmed ||
                      warningPending ||
                      session.busy ||
                      readOnly ||
                      !session.current?.allowed_actions.includes("confirm")
                    }
                    onClick={() => act(() => session.confirm())}
                  >
                    {s.confirmed
                      ? "Намерение подтверждено"
                      : "Подтвердить намерение"}
                    <Check />
                  </Button>
                )}
                {transferActions.cancel && (
                  <Dialog>
                    <DialogTrigger
                      render={<Button variant="outline" disabled={readOnly || session.busy || warningPending} />}
                    >
                      Отменить перевод
                    </DialogTrigger>
                    <DialogContent finalFocus={stageHeading}>
                      <DialogHeader>
                        <DialogTitle>Отменить перевод?</DialogTitle>
                        <DialogDescription>
                          {money(s.minor || 0)} вернутся в доступный остаток.
                          Деньги ещё не списаны.
                        </DialogDescription>
                      </DialogHeader>
                      <DialogFooter>
                        <DialogClose
                          render={
                            <Button
                              variant="destructive"
                              disabled={session.busy || readOnly}
                            />
                          }
                          onClick={() => act(() => session.cancel())}
                        >
                          Да, отменить
                        </DialogClose>
                        <DialogClose render={<Button variant="outline" />}>
                          Продолжить перевод
                        </DialogClose>
                      </DialogFooter>
                    </DialogContent>
                  </Dialog>
                )}
                {transferActions.recover && (
                  <Button
                    disabled={session.busy || (readOnly && !session.current)}
                    onClick={() => act(() => session.recover())}
                  >
                    Проверить статус
                  </Button>
                )}
                {session.current && !session.uncertain && (
                  <Button render={<a href={`#client/history/${session.current.id}`}/>} nativeButton={false}>
                    Открыть эту операцию в истории <ArrowRight />
                  </Button>
                )}
                {transferActions.terminal && (
                  <>
                    {s.stage === "settled" && currentOperation && (
                      <ReceiptButton operation={currentOperation} live />
                    )}
                    <Button disabled={readOnly} onClick={() => begin()}>
                      Новый перевод
                      <Plus />
                    </Button>
                    <Button
                      variant="outline"
                      render={<a href="#client" />}
                      nativeButton={false}
                    >
                      На главную
                    </Button>
                  </>
                )}
              </CardFooter>
            </Card>
            <aside className="client-side-stack">
              {session.current && (
                <Card>
                  <CardHeader>
                    <CardTitle>Проверка перевода</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <TransferExplanation
                      payment={session.current}
                      assessmentContext={assessmentContext}
                    />
                  </CardContent>
                </Card>
              )}
              <Card>
                <CardHeader>
                  <CardTitle>Состояние перевода</CardTitle>
                  <CardDescription>
                    Этапы перевода и доступные действия сохраняются в истории.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {session.current && (
                    <>
                      <p style={{ overflowWrap: "anywhere" }}>
                        Номер: {session.current.id}
                      </p>
                      {session.current.deadline && (
                        <p>
                          Срок подтверждения:{" "}
                          {dateTime(session.current.deadline)}
                        </p>
                      )}
                      <ol>
                        {session.current.journal.map((entry, index) => (
                          <li key={index}>
                            {journalLabel(entry.kind)} · {dateTime(entry.at)}
                          </li>
                        ))}
                      </ol>
                    </>
                  )}
                  <Button
                    variant="outline"
                    disabled={session.busy}
                    onClick={() =>
                      void (session.current
                        ? session.recover()
                        : session.refresh())
                    }
                  >
                    Обновить состояние
                  </Button>
                </CardContent>
              </Card>
            </aside>
          </div>
        </>
      )}
    </div>
  )
}
