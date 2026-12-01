import { useEffect, useRef, useState, type FormEvent } from "react"
import {
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Check,
  CircleCheck,
  CircleHelp,
  CircleX,
  Clock3,
  Landmark,
  ReceiptText,
  RotateCcw,
  Send,
  ShieldCheck,
  Wallet,
} from "lucide-react"
import type { Operation } from "../src/workspace/client-session.mjs"
import mark from "../../workspace/mark.svg"
import anna from "../src/workspace/assets/avatar-anna.webp"
import ivan from "../src/workspace/assets/avatar-ivan.webp"
import elena from "../src/workspace/assets/avatar-elena.webp"
import { contacts, createDemoBank, thresholdMinor } from "./demo-bank.ts"
import "./style.css"

const releaseUrl = "https://github.com/mendozie/SafeFlow-Public/releases"
const portraits: Record<string, string> = { anna, ivan, elena }
const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
})
const money = (minor: number) => rubles.format(minor / 100)
const statusNames: Record<string, string> = {
  confirmation: "Ожидает подтверждения",
  settled: "Исполнен",
  cancelled: "Отменён",
}
type BankState = ReturnType<ReturnType<typeof createDemoBank>["snapshot"]>

function Balance({ state }: { state: BankState }) {
  const { available, total, reserved } = state.transfer
  return (
    <section className="balance" aria-label="Учебный счёт">
      <div className="account-name">
        <Wallet size={19} /> Основной счёт
      </div>
      <div className="balance-label">Доступно для перевода</div>
      <strong className="balance-number">{money(available)}</strong>
      <dl className="balance-details">
        <div>
          <dt>На счёте</dt>
          <dd>{money(total)}</dd>
        </div>
        <div>
          <dt>В резерве</dt>
          <dd>{money(reserved)}</dd>
        </div>
      </dl>
    </section>
  )
}

function Progress({ step, cancelled }: { step: number; cancelled: boolean }) {
  const steps = [
    ["Перевод", "Выберите сумму и получателя."],
    [
      cancelled ? "Исход операции" : "Квитанция",
      "Сверьте реквизиты и исход операции.",
    ],
    ["Разбор у аналитика", "Посмотрите, как банк принял решение."],
  ]
  return (
    <aside className="progress" aria-labelledby="progress-title">
      <h2 id="progress-title">Путь перевода</h2>
      <ol>
        {steps.map(([title, detail], i) => (
          <li
            key={i}
            className={i < step ? "done" : ""}
            aria-current={i === step ? "step" : undefined}
          >
            <span className="step-number">
              {i < step ? <Check size={14} /> : i + 1}
            </span>
            <div>
              <strong>{title}</strong>
              <p>{detail}</p>
            </div>
          </li>
        ))}
      </ol>
    </aside>
  )
}

function TransferForm({
  onSend,
  error,
}: {
  onSend: (id: string, amount: string) => BankState
  error: string
}) {
  const [recipient, setRecipient] = useState(contacts[0].id)
  const [amount, setAmount] = useState("2 500")
  const [failedAmount, setFailedAmount] = useState<string>()
  const amountField = useRef<HTMLInputElement>(null)
  const message = failedAmount === amount ? error : ""
  function submit(event: FormEvent) {
    event.preventDefault()
    if (onSend(recipient, amount).transfer.error) {
      setFailedAmount(amount)
      amountField.current?.focus()
    }
  }
  return (
    <form onSubmit={submit}>
      <div className="panel-title">
        <span className="icon-tile">
          <Send />
        </span>
        <h2>Новый перевод</h2>
      </div>
      <fieldset>
        <legend>Получатель</legend>
        <div className="contacts">
          {contacts.map((contact) => (
            <label className="contact" key={contact.id}>
              <input
                type="radio"
                name="recipient"
                value={contact.id}
                checked={recipient === contact.id}
                onChange={() => setRecipient(contact.id)}
              />
              <span className="avatar-line">
                <img
                  src={portraits[contact.id]}
                  alt=""
                  width="44"
                  height="44"
                />
                <span className="choice-mark">
                  <Check size={12} />
                </span>
              </span>
              <strong>{contact.name}</strong>
              <small>
                {contact.priorTransfers ? "Уже переводили" : "Первый перевод"}
              </small>
            </label>
          ))}
        </div>
      </fieldset>
      <label className="field-label" htmlFor="amount">
        Сумма перевода
      </label>
      <div className="amount-field">
        <input
          id="amount"
          ref={amountField}
          inputMode="decimal"
          autoComplete="off"
          maxLength={24}
          value={amount}
          onChange={(event) => setAmount(event.target.value)}
          aria-invalid={Boolean(message)}
          aria-describedby={message ? "amount-error" : undefined}
        />
        <span aria-hidden="true">₽</span>
      </div>
      {message && (
        <p className="error" role="alert" id="amount-error">
          {message}
        </p>
      )}
      <div className="presets" role="group" aria-label="Готовые суммы">
        {["1 000", "5 000", "10 000"].map((value) => (
          <button type="button" key={value} onClick={() => setAmount(value)}>
            {value} ₽
          </button>
        ))}
      </div>
      <div className="fee">
        <span>Комиссия</span>
        <strong>0 ₽</strong>
      </div>
      <button className="primary" type="submit">
        Отправить перевод <ArrowRight />
      </button>
    </form>
  )
}

function OperationFacts({ operation }: { operation: Operation }) {
  const fields = [
    [
      "Идентификатор",
      operation.id + " / " + operation.receiptId!.slice(0, 8).toUpperCase(),
    ],
    ["Получатель", operation.recipient],
    ["Счёт получателя", operation.recipientAccount],
    ["Время операции", operation.date + " МСК"],
  ]
  return (
    <div className="facts">
      <dl className="payment-summary">
        <div>
          <dt>Сумма перевода</dt>
          <dd className="payment-amount">{money(operation.amountMinor)}</dd>
        </div>
        <div>
          <dt>Исход</dt>
          <dd className={"status " + operation.stage}>
            {operation.stage === "settled" ? (
              <CircleCheck />
            ) : operation.stage === "cancelled" ? (
              <CircleX />
            ) : (
              <Clock3 />
            )}
            {statusNames[operation.stage]}
          </dd>
        </div>
      </dl>
      <dl className="fact-rows">
        {fields.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

function Decision({
  state,
  operation,
}: {
  state: BankState
  operation: Operation
}) {
  const assessment = state.assessment!
  const threshold = money(thresholdMinor)
  const outcome =
    operation.stage === "settled"
      ? "Клиент подтвердил перевод. Банк зачислил деньги получателю."
      : "Клиент отменил перевод. Банк снял резерв, деньги остались на счёте."
  return (
    <section className="decision" aria-labelledby="decision-title">
      <div className="decision-label">
        <ShieldCheck size={17} /> Решение по правилу
      </div>
      <h3 id="decision-title">
        {assessment.needsConfirmation
          ? "Банк запросил подтверждение"
          : "Банк разрешил перевод"}
      </h3>
      <p>
        Подтверждение нужно при первом переводе получателю на сумму от{" "}
        {threshold}.
      </p>
      <dl className="signals">
        <div>
          <dt>Предыдущих переводов получателю</dt>
          <dd>{assessment.priorTransfers}</dd>
        </div>
        <div>
          <dt>Сравнение с порогом</dt>
          <dd>
            {money(operation.amountMinor)}{" "}
            {operation.amountMinor >= thresholdMinor ? "≥" : "<"} {threshold}
          </dd>
        </div>
      </dl>
      <p className="decision-result">
        {assessment.needsConfirmation
          ? outcome
          : assessment.priorTransfers
            ? "Клиент уже переводил деньги этому получателю. Банк исполнил перевод сразу."
            : "Сумма ниже порога. Банк исполнил первый перевод без подтверждения."}
      </p>
    </section>
  )
}

function Demo({ restart }: { restart: () => void }) {
  const [bank] = useState(createDemoBank)
  const [state, setState] = useState(bank.snapshot)
  const [analyst, setAnalyst] = useState(false)
  const operation = state.operations[0]
  const pending = operation?.stage === "confirmation"
  const cancelled = operation?.stage === "cancelled"
  const finished = Boolean(operation && !pending)
  const screen = analyst ? "analyst" : state.transfer.stage
  const panel = useRef<HTMLElement>(null)
  const previous = useRef(screen)
  useEffect(() => {
    if (screen !== previous.current) {
      panel.current?.focus({ preventScroll: true })
      panel.current?.querySelector("h2")?.scrollIntoView({ block: "nearest" })
    }
    previous.current = screen
  }, [screen])
  const title = analyst
    ? "Разбор перевода"
    : pending
      ? "Подтвердите перевод"
      : cancelled
        ? "Перевод отменён"
        : "Квитанция"
  return (
    <>
      <header className="site-header">
        <div className="header-inner">
          <div className="brand">
            <img src={mark} width="31" height="31" alt="" />
            SafeFlow
          </div>
          <nav className="role-switch" aria-label="Кабинет">
            <button
              type="button"
              aria-pressed={!analyst}
              onClick={() => setAnalyst(false)}
            >
              <Landmark />
              Мой банк
            </button>
            <button
              type="button"
              aria-pressed={analyst}
              disabled={!finished}
              title={
                !finished
                  ? "Разбор откроется после завершения перевода"
                  : undefined
              }
              onClick={() => setAnalyst(true)}
            >
              <ShieldCheck />
              Аналитик
            </button>
          </nav>
          <a
            className="download"
            href={releaseUrl}
            target="_blank"
            rel="noopener noreferrer"
            title="Открыть страницу релизов GitHub в новой вкладке"
          >
            <ArrowDownToLine />
            Скачать для Windows
          </a>
        </div>
      </header>
      <main className="page">
        <div className="intro">
          <h1>{analyst ? "Кабинет аналитика" : "Мой банк"}</h1>
          <p>
            {analyst
              ? "Реквизиты перевода и условия, которые проверил банк."
              : "Отправьте учебный перевод и проследите за ним до решения банка."}
          </p>
        </div>
        <div className="workspace">
          <Balance state={state} />
          <section
            className="panel"
            ref={panel}
            tabIndex={-1}
            aria-label={operation ? title : "Новый перевод"}
          >
            {!operation ? (
              <TransferForm
                error={state.transfer.error}
                onSend={(recipient, amount) => {
                  const next = bank.send(recipient, amount)
                  setState(next)
                  return next
                }}
              />
            ) : (
              <>
                <div className="panel-title">
                  <span className="icon-tile">
                    {analyst ? (
                      <ShieldCheck />
                    ) : pending ? (
                      <CircleHelp />
                    ) : (
                      <ReceiptText />
                    )}
                  </span>
                  <h2>{title}</h2>
                </div>
                <OperationFacts operation={operation} />
                {pending ? (
                  <>
                    <p className="confirmation-note">
                      Это первый перевод этому получателю на сумму от{" "}
                      {money(thresholdMinor)}. Деньги в резерве. Проверьте сумму
                      и получателя перед подтверждением.
                    </p>
                    <button
                      className="primary"
                      onClick={() => setState(bank.confirm())}
                    >
                      Подтвердить перевод <Check />
                    </button>
                    <button
                      className="secondary"
                      onClick={() => setState(bank.cancel())}
                    >
                      Отменить перевод
                    </button>
                  </>
                ) : analyst ? (
                  <>
                    <Decision state={state} operation={operation} />
                    <div className="return-links">
                      <button onClick={() => setAnalyst(false)}>
                        <ArrowLeft />
                        {cancelled ? "К исходу операции" : "К квитанции"}
                      </button>
                      <button onClick={restart}>
                        <RotateCcw />
                        Начать заново
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    {cancelled && (
                      <p className="confirmation-note">
                        Банк снял резерв и оставил деньги на счёте отправителя.
                      </p>
                    )}
                    <button
                      className="primary"
                      onClick={() => setAnalyst(true)}
                    >
                      Открыть у аналитика <ArrowRight />
                    </button>
                  </>
                )}
              </>
            )}
          </section>
          <Progress
            step={analyst ? 2 : finished ? 1 : 0}
            cancelled={cancelled}
          />
        </div>
      </main>
      <footer className="footer">
        <p>
          <ShieldCheck size={16} />
          Счета и деньги учебные. Перевод хранится только в этой вкладке.
        </p>
        <a href="https://github.com/mendozie/SafeFlow-Public">
          Код проекта <ArrowUpRight size={16} />
        </a>
      </footer>
    </>
  )
}

export default function App() {
  const [run, setRun] = useState(0)
  return (
    <Demo
      key={run}
      restart={() => {
        setRun(run + 1)
        window.scrollTo(0, 0)
      }}
    />
  )
}
