import { useEffect, useState, useSyncExternalStore } from "react"
import {
  ArrowRight,
  Banknote,
  CreditCard,
  Eye,
  EyeOff,
  RefreshCw,
  ShoppingBag,
} from "lucide-react"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import mark from "../../../workspace/mark.svg"
import "./credit-workspace.css"
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Field, FieldLabel, FieldGroup } from "@/components/ui/field"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { api } from "../api/http"
import { accountWriteAllowed } from "../api/release-capabilities"
import type { Account, Recipient, User } from "../api/contracts"
import type {
  CreditCommand,
  CreditKind,
  CreditPending,
} from "../api/credit-contracts"
import { createCreditController } from "../api/credit-controller"
import { dateTime } from "../api/use-client-workspace"

const labels: Record<string, string> = {
  offered: "Предложение",
  offer: "Предложение",
  cooling: "Период охлаждения",
  active: "Активна",
  frozen: "Заморожена",
  closed: "Закрыта",
  purchase: "Покупка",
  transfer: "Перевод",
  cash: "Наличные",
  repay: "Погашение",
  repayment: "Погашение",
  refund: "Возврат",
  settled: "Исполнено",
  executed: "Исполнено",
  declined: "Отклонено",
  cancelled: "Отменено",
  expired: "Срок истёк",
  held: "Приостановлено",
  reserved: "Зарезервировано",
  released: "Резерв освобождён",
  awaiting_confirmation: "Нужно подтверждение",
  cooling_off: "Временная пауза",
  ready: "Готово к исполнению",
  failed: "Не исполнено",
  pending: "Ожидает решения",
  confirm: "Подтвердить",
  cancel: "Отменить",
  interest: "Проценты",
  fee: "Комиссия",
  principal: "Основной долг",
  accepted: "Условия приняты",
  limit_increased: "Увеличение лимита принято",
  limit_available: "Лимит стал доступен",
  interest_posted: "Проценты начислены к оплате",
  statement: "Выписка сформирована",
  grace_lost: "Льготный период завершён",
  overdue: "Платёж просрочен",
  repaid: "Платёж внесён",
  refunded: "Возврат проведён",
  confirmed: "Подтверждено",
}
const creditReasons: Record<string, string> = {
  new_device_unusual: "Новое устройство, новый получатель и нетипичная сумма.",
  credit_fast_depletion:
    "Быстрый перевод значительной части недавно полученных кредитных средств новому получателю.",
  released_credit_unusual:
    "Нетипичная операция новому получателю вскоре после доступности кредитного лимита.",
  repeated_declines_velocity: "Серия повторных попыток после отказов.",
  topup_fast_depletion:
    "Нетипичный расход недавно внесённых средств новому получателю.",
  new_recipient_velocity:
    "Нетипичная сумма новому получателю после серии операций.",
  model_risk: "Модель выделила сочетание нетипичных признаков.",
}
function assessmentText(assessment: Record<string, unknown>) {
  if (assessment.financial_eligible === false)
    return "Не исполнено: недостаточно доступного лимита с учётом комиссии. Можно уменьшить сумму или погасить долг."
  const reasons = Array.isArray(assessment.reason_codes)
    ? assessment.reason_codes.filter(
        (item): item is string => typeof item === "string"
      )
    : []
  return reasons.length
    ? reasons.map((reason) => creditReasons[reason] ?? reason).join(" ")
    : "Дополнительная проверка не потребовалась."
}
function minor(value: string) {
  const normalized = value.trim().replace(",", ".")
  if (!/^\d{1,9}(\.\d{1,2})?$/.test(normalized)) return null
  const [rub, kopecks = ""] = normalized.split(".")
  const result = BigInt(rub) * 100n + BigInt(kopecks.padEnd(2, "0"))
  return result > 0n ? result.toString() : null
}
function restore(key: string): CreditPending | null {
  try {
    const value = JSON.parse(
      sessionStorage.getItem(key) || "null"
    ) as CreditPending | null
    return value &&
      typeof value.path === "string" &&
      value.path.startsWith("/api/credit/") &&
      typeof value.body?.idempotency_key === "string"
      ? value
      : null
  } catch {
    return null
  }
}

export default function CreditWorkspace({
  user,
  account,
  hidden,
  onToggleHidden,
  onChanged,
}: {
  user: User
  account: Account
  hidden: boolean
  onToggleHidden: () => void
  onChanged: () => void
}) {
  const storageKey = `safeflow-credit:${user.id}:${account.id}`
  const [controller] = useState(() =>
    createCreditController(
      api,
      account.id,
      () => crypto.randomUUID(),
      restore(storageKey),
      (pending) => {
        try {
          if (pending)
            sessionStorage.setItem(storageKey, JSON.stringify(pending))
          else sessionStorage.removeItem(storageKey)
        } catch {
          throw new Error(
            "Не удалось сохранить ключ повтора. Разрешите хранилище вкладки перед денежной операцией."
          )
        }
      }
    )
  )
  const state = useSyncExternalStore(
    controller.subscribe,
    controller.getSnapshot
  )
  const card = state.card
  const [kind, setKind] = useState<CreditKind>("purchase")
  const [amount, setAmount] = useState("")
  const [target, setTarget] = useState("")
  const [repayment, setRepayment] = useState("")
  const [limit, setLimit] = useState("")
  const [recipients, setRecipients] = useState<Recipient[]>([])
  const [notice, setNotice] = useState("")
  const [clockBusy, setClockBusy] = useState(false)
  useEffect(() => {
    void controller.refresh()
    const abort = new AbortController()
    void api<Recipient[]>(
      `/api/recipients/?source=${account.id}`,
      undefined,
      abort.signal
    )
      .then(setRecipients)
      .catch((error) => {
        if (!abort.signal.aborted)
          setNotice(
            error instanceof Error
              ? error.message
              : "Не удалось загрузить получателей."
          )
      })
    return () => abort.abort()
  }, [controller, account.id])
  const money = (value: string) =>
    hidden
      ? "•••• ₽"
      : new Intl.NumberFormat("ru-RU", {
          style: "currency",
          currency: "RUB",
          minimumFractionDigits: BigInt(value) % 100n === 0n ? 0 : 2,
          maximumFractionDigits: 2,
        }).format(Number(value) / 100)
  const readOnly = !accountWriteAllowed(account)
  const actionPending = state.busy || !!state.pending || clockBusy
  const locked = actionPending || readOnly
  const spendable =
    card?.status === "active" && BigInt(card.overdue_minor) === 0n
  async function command(body: CreditCommand) {
    if (!card || readOnly) return
    await controller.command(card.id, body)
    onChanged()
  }
  function editAmount(value: string) {
    setAmount(value)
    controller.clearQuote()
  }
  async function advance(seconds: number) {
    if (!card || locked) return
    setClockBusy(true)
    setNotice("")
    try {
      await api(`/api/worlds/${card.world}/advance/`, { seconds })
      await controller.refresh()
      onChanged()
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Не удалось изменить время."
      )
    } finally {
      setClockBusy(false)
    }
  }
  const offered = !!card && ["offer", "offered"].includes(card.status)
  const managed = !!card && card.status !== "closed" && !offered
  const availableShare =
    card && Number(card.limit_minor) > 0
      ? Math.max(
          0,
          Math.min(
            100,
            (Number(card.available_minor) / Number(card.limit_minor)) * 100
          )
        )
      : 0
  return (
    <section className="credit-workspace" aria-label="Кредитная карта">
      <header className="credit-heading">
        <div>
          <div className="credit-heading-title">
            <h1>Кредитная карта</h1>
            {card && (
              <Badge variant="secondary" className="credit-status">
                {labels[card.status] ?? card.status}
              </Badge>
            )}
          </div>
          <p>Учебная карта SafeFlow · покупки, переводы и погашение</p>
        </div>
        <div className="credit-heading-actions">
          <Button
            variant="outline"
            aria-label={hidden ? "Показать суммы" : "Скрыть суммы"}
            aria-pressed={hidden}
            onClick={onToggleHidden}
          >
            {hidden ? (
              <EyeOff data-icon="inline-start" />
            ) : (
              <Eye data-icon="inline-start" />
            )}
            <span className="credit-hide-label">
              {hidden ? "Показать суммы" : "Скрыть суммы"}
            </span>
          </Button>
          <Button
            variant="outline"
            disabled={actionPending || state.loading}
            onClick={() => void controller.refresh()}
          >
            <RefreshCw data-icon="inline-start" />
            Обновить карту
          </Button>
        </div>
      </header>
      {(state.error || notice) && (
        <Alert variant="destructive">
          <AlertTitle>Не удалось завершить действие</AlertTitle>
          <AlertDescription>{state.error || notice}</AlertDescription>
        </Alert>
      )}
      {state.pending && (
        <Alert>
          <AlertTitle>Результат команды требует уточнения</AlertTitle>
          <AlertDescription>
            Новые команды временно недоступны. Повтор использует те же реквизиты
            и не создаёт новый расход.
            <Button
              disabled={state.busy || readOnly}
              variant="outline"
              onClick={() => void controller.retry().then(onChanged)}
            >
              Уточнить результат
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {state.loading && <p role="status">Загружаем карту…</p>}
      {!card && !state.loading && (
        <Card className="credit-offer-empty">
          <CardHeader>
            <CardTitle>
              <h2>Ваша учебная кредитная карта</h2>
            </CardTitle>
            <CardDescription>
              Начальный лимит 100 000 ₽. Ознакомьтесь с предложением до принятия
              условий.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button disabled={locked} onClick={() => void controller.open()}>
              <CreditCard data-icon="inline-start" />
              Открыть предложение
            </Button>
          </CardContent>
        </Card>
      )}
      {card && (
        <>
          {BigInt(card.overdue_minor) > 0n && (
            <Alert variant="destructive">
              <AlertTitle>Платёж просрочен</AlertTitle>
              <AlertDescription>
                К погашению: {money(card.overdue_minor)}. Новые расходы
                недоступны до погашения просрочки.
              </AlertDescription>
            </Alert>
          )}
          {BigInt(card.pending_limit_minor) > 0n && (
            <Alert>
              <AlertTitle>Лимит ещё недоступен</AlertTitle>
              <AlertDescription>
                Добавленная часть: {money(card.pending_limit_minor)}.
                Доступность:{" "}
                {card.available_at
                  ? dateTime(card.available_at)
                  : "после принятия предложения"}
                . Время демо: {dateTime(card.world_clock)}.
              </AlertDescription>
            </Alert>
          )}
          <div className="credit-grid" data-managed={managed}>
            <div className="credit-primary-column">
              <Card className="credit-hero">
                <CardHeader>
                  <CardTitle>Доступно сейчас</CardTitle>
                </CardHeader>
                <CardContent className="credit-hero-content">
                  <div className="credit-hero-main">
                    <strong
                      className="credit-available"
                      data-testid="credit-available"
                    >
                      {money(card.available_minor)}
                    </strong>
                    <div
                      className="credit-limit-track"
                      aria-hidden="true"
                      data-hidden={hidden}
                    >
                      <span
                        style={{ width: hidden ? "0%" : `${availableShare}%` }}
                      />
                    </div>
                    <dl className="credit-hero-facts">
                      <div>
                        <dt>Основной долг</dt>
                        <dd>{money(card.principal_minor)}</dd>
                      </div>
                      <div>
                        <dt>Кредитный лимит</dt>
                        <dd>{money(card.limit_minor)}</dd>
                      </div>
                    </dl>
                  </div>
                  <div className="credit-card-art" aria-hidden="true">
                    <div className="credit-card-brand">
                      <img src={mark} alt="" />
                      SafeFlow
                    </div>
                    <span className="credit-card-chip" />
                    <span className="credit-card-leaf" />
                    <span className="credit-card-caption">Учебная карта</span>
                  </div>
                </CardContent>
              </Card>
              {managed && (
                <Card className="credit-spending">
                  <CardHeader>
                    <CardTitle>
                      <h2>Оплатить кредитными средствами</h2>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="credit-stack">
                    <ToggleGroup
                      className="credit-kind-switch"
                      multiple={false}
                      value={[kind]}
                      disabled={locked}
                      aria-label="Операция по кредитной карте"
                      onValueChange={(values) => {
                        const next = values[0]
                        if (next && next !== kind) {
                          setKind(next as CreditKind)
                          controller.clearQuote()
                        }
                      }}
                    >
                      <ToggleGroupItem value="purchase">
                        <ShoppingBag data-icon="inline-start" />
                        Покупка
                      </ToggleGroupItem>
                      <ToggleGroupItem value="transfer">
                        <ArrowRight data-icon="inline-start" />
                        Перевод
                      </ToggleGroupItem>
                      <ToggleGroupItem value="cash">
                        <Banknote data-icon="inline-start" />
                        Наличные
                      </ToggleGroupItem>
                    </ToggleGroup>
                    <FieldGroup>
                      <Field>
                        <FieldLabel htmlFor="credit-amount">
                          Сумма, ₽
                        </FieldLabel>
                        <Input
                          id="credit-amount"
                          placeholder="0"
                          inputMode="decimal"
                          value={amount}
                          disabled={locked}
                          onChange={(event) => editAmount(event.target.value)}
                        />
                      </Field>
                      {kind === "transfer" && (
                        <Field>
                          <FieldLabel htmlFor="credit-target">
                            Получатель
                          </FieldLabel>
                          <NativeSelect
                            id="credit-target"
                            value={target}
                            disabled={locked}
                            onChange={(event) => {
                              setTarget(event.target.value)
                              controller.clearQuote()
                            }}
                          >
                            <NativeSelectOption value="">
                              Выберите получателя
                            </NativeSelectOption>
                            <NativeSelectOption value={account.id}>
                              Себе на «{account.name}»
                            </NativeSelectOption>
                            {recipients.map((recipient) => (
                              <NativeSelectOption
                                key={recipient.id}
                                value={recipient.id}
                              >
                                {recipient.name} · {recipient.owner_name}
                              </NativeSelectOption>
                            ))}
                          </NativeSelect>
                        </Field>
                      )}
                    </FieldGroup>
                    <p className="credit-operation-note">
                      {kind === "purchase"
                        ? "Покупка в демо-магазине"
                        : kind === "cash"
                          ? "Учебная выдача наличных. Комиссия и проценты - по тарифу."
                          : "Перевод кредитных средств на выбранный счёт."}
                    </p>
                    {!spendable && (
                      <p className="credit-operation-note">
                        {card.status === "frozen"
                          ? "Карта заморожена. Для расходов разморозьте её в управлении картой."
                          : BigInt(card.overdue_minor) > 0n
                            ? "Новые расходы недоступны при просрочке."
                            : "Расходы станут доступны после активации карты."}
                      </p>
                    )}
                    <Button
                      className="credit-primary-action"
                      disabled={
                        locked ||
                        !spendable ||
                        !minor(amount) ||
                        (kind === "transfer" && !target) ||
                        state.quoting
                      }
                      onClick={() =>
                        void controller.quote(card.id, {
                          operation_kind: kind,
                          amount_minor: minor(amount)!,
                          ...(kind === "transfer" ? { target } : {}),
                        })
                      }
                    >
                      {state.quoting ? "Рассчитываем…" : "Рассчитать комиссию"}
                    </Button>
                    {state.quote && (
                      <div className="credit-quote credit-stack" role="status">
                        <dl>
                          <div>
                            <dt>Сумма</dt>
                            <dd>{money(state.quote.amount_minor)}</dd>
                          </div>
                          <div>
                            <dt>Комиссия</dt>
                            <dd>{money(state.quote.fee_minor)}</dd>
                          </div>
                          <div className="credit-quote-total">
                            <dt>Всего из лимита</dt>
                            <dd>{money(state.quote.total_minor)}</dd>
                          </div>
                        </dl>
                        <p>
                          Ставка {state.quote.annual_rate}% годовых.{" "}
                          {state.quote.grace_eligible
                            ? "Льгота доступна при соблюдении условий."
                            : "Без льготного периода."}
                        </p>
                        <Button
                          disabled={locked || !spendable}
                          onClick={() =>
                            void command({
                              command: "spend",
                              operation_kind: kind,
                              amount_minor: state.quote!.amount_minor,
                              ...(kind === "transfer"
                                ? { target }
                                : kind === "purchase"
                                  ? { merchant: "demo-shop" }
                                  : {}),
                            })
                          }
                        >
                          Подтвердить расход
                        </Button>
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}
            </div>
            <div className="credit-side-column">
              <Card className="credit-repayment">
                <CardHeader>
                  <CardTitle>
                    <h2>
                      {offered
                        ? "Предложение карты"
                        : card.status === "closed"
                          ? "Карта закрыта"
                          : "Погашение"}
                    </h2>
                  </CardTitle>
                  <CardDescription>
                    {offered
                      ? "Принимайте условия после ознакомления с тарифом."
                      : `Со счёта «${account.name}»`}
                  </CardDescription>
                </CardHeader>
                <CardContent className="credit-stack">
                  {offered ? (
                    <>
                      <p>
                        Начальный лимит{" "}
                        <strong>{money(card.limit_minor)}</strong>. Покупки
                        могут попадать в льготный период; переводы и наличные -
                        с комиссией.
                      </p>
                      <Button
                        disabled={locked}
                        onClick={() => void command({ command: "accept" })}
                      >
                        Принять лимит и условия
                      </Button>
                      <Button
                        variant="outline"
                        disabled={locked}
                        onClick={() => void command({ command: "close" })}
                      >
                        Отказаться от предложения
                      </Button>
                    </>
                  ) : card.status === "closed" ? (
                    <p>
                      Новые операции по этой карте недоступны. История и выписки
                      сохранены ниже.
                    </p>
                  ) : (
                    <>
                      <div className="credit-payoff">
                        <span>Полное погашение</span>
                        <strong>{money(card.full_payoff_minor)}</strong>
                      </div>
                      <div className="credit-repay-shortcuts">
                        {[
                          ["Минимум", card.minimum_due_minor],
                          ["Для льготы", card.grace_payoff_minor],
                          ["Полностью", card.full_payoff_minor],
                        ].map(([label, value]) => (
                          <Button
                            key={label}
                            variant="outline"
                            disabled={locked || BigInt(value) === 0n}
                            onClick={() =>
                              setRepayment((Number(value) / 100).toFixed(2))
                            }
                          >
                            {label}
                          </Button>
                        ))}
                      </div>
                      <FieldGroup>
                        <Field>
                          <FieldLabel htmlFor="credit-repay">
                            Сумма погашения, ₽
                          </FieldLabel>
                          <Input
                            id="credit-repay"
                            placeholder="0"
                            value={repayment}
                            inputMode="decimal"
                            disabled={locked}
                            onChange={(event) =>
                              setRepayment(event.target.value)
                            }
                          />
                        </Field>
                      </FieldGroup>
                      <Button
                        className="credit-primary-action"
                        disabled={
                          locked ||
                          !minor(repayment) ||
                          BigInt(minor(repayment) ?? "0") >
                            BigInt(card.full_payoff_minor)
                        }
                        onClick={() =>
                          void command({
                            command: "repay",
                            amount_minor: minor(repayment)!,
                          })
                        }
                      >
                        Внести платёж
                      </Button>
                      {(card.due_at ||
                        BigInt(card.minimum_due_minor) > 0n ||
                        BigInt(card.grace_payoff_minor) > 0n) && (
                        <dl className="credit-payment-facts">
                          <div>
                            <dt>Минимальный платёж</dt>
                            <dd>{money(card.minimum_due_minor)}</dd>
                          </div>
                          <div>
                            <dt>Для сохранения льготы</dt>
                            <dd>{money(card.grace_payoff_minor)}</dd>
                          </div>
                        </dl>
                      )}
                      <p className="credit-due">
                        {card.due_at
                          ? `Внести до ${dateTime(card.due_at)} (Москва).`
                          : card.statements.length > 0
                            ? "Текущих обязательств по выписке нет."
                            : "Выписка ещё не сформирована."}
                      </p>
                    </>
                  )}
                </CardContent>
              </Card>
              <Card className="credit-financial-details">
                <CardHeader>
                  <CardTitle>
                    <h2>Детали карты</h2>
                  </CardTitle>
                </CardHeader>
                <CardContent className="credit-stack">
                  <dl className="credit-detail-list">
                    {[
                      ["В резерве", card.reserved_minor],
                      ["Начисленные проценты", card.interest_minor],
                      ["Комиссии", card.fees_minor],
                    ].map(([label, value]) => (
                      <div key={label}>
                        <dt>{label}</dt>
                        <dd>{money(value)}</dd>
                      </div>
                    ))}
                  </dl>
                  <details>
                    <summary>Платежи и дополнительные суммы</summary>
                    <dl className="credit-detail-list credit-details-extra">
                      {[
                        ["Условные проценты", card.conditional_interest_minor],
                        ["Минимальный платёж", card.minimum_due_minor],
                        ["Для сохранения льготы", card.grace_payoff_minor],
                        ["Просрочено", card.overdue_minor],
                        ["Лимит на охлаждении", card.pending_limit_minor],
                        ["Учебные наличные", card.cash_position_minor],
                      ].map(([label, value]) => (
                        <div key={label}>
                          <dt>{label}</dt>
                          <dd>{money(value)}</dd>
                        </div>
                      ))}
                    </dl>
                    <p className="credit-operation-note">
                      Условные проценты не входят в текущий долг до утраты
                      льготы.
                    </p>
                  </details>
                </CardContent>
              </Card>
            </div>
          </div>
        </>
      )}
      <Card className="credit-controls">
        <CardContent className="credit-controls-content">
          <details>
            <summary className="cursor-pointer text-sm font-medium">
              Условия карты
            </summary>
            <div className="credit-stack credit-terms-copy">
              <p>Версия условий: {card?.terms_version ?? "educational-credit-v1"}.</p>
              <p>
                Покупки: льготный период до срока платежа при полном погашении
                суммы для льготы. При утрате льготы - 36% годовых со дня
                покупки. Переводы и наличные: 48% годовых без льготы, комиссия
                3% + 300 ₽.
              </p>
              <p>
                Выписка - первого числа. Платёж нужно внести до 00:00 26-го
                числа по Москве. Минимум: 5% нового основного долга, не менее
                500 ₽ и не более остатка, плюс новые проценты и комиссии.
                Минимальный платёж не сохраняет льготу.
              </p>
              <p>
                Собственные деньги остаются на связанном счёте. Погашение - не
                больше полного долга. Возврат уменьшает долг по исходной
                операции; излишек поступает на счёт. Уже начисленные проценты и
                комиссии автоматически не возвращаются. При просрочке новые
                расходы недоступны, дополнительный штраф - 0 ₽.
              </p>
              <p>
                Новый лимит менее 50 000 ₽ доступен сразу, от 50 000 до 200 000
                ₽ - через 4 часа, свыше 200 000 ₽ - через 48 часов. При
                повышении задерживается только добавленная часть.
              </p>
            </div>
          </details>

          {managed && card && (
            <>
              {" "}
              <details>
                <summary className="cursor-pointer text-sm font-medium">
                  Управление картой
                </summary>
                <div className="credit-stack">
                  <Field>
                    <FieldLabel htmlFor="credit-limit">
                      Доступное предложение нового лимита
                    </FieldLabel>
                    <NativeSelect
                      id="credit-limit"
                      value={limit}
                      disabled={
                        locked || card.increase_offers_minor.length === 0
                      }
                      onChange={(event) => setLimit(event.target.value)}
                    >
                      <NativeSelectOption value="">
                        {card.increase_offers_minor.length
                          ? "Выберите предложение"
                          : "Новых предложений пока нет"}
                      </NativeSelectOption>
                      {card.increase_offers_minor.map((offer) => (
                        <NativeSelectOption key={offer} value={offer}>
                          {money(offer)}
                        </NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </Field>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      disabled={
                        locked || !card.increase_offers_minor.includes(limit)
                      }
                      onClick={() =>
                        void command({
                          command: "increase",
                          limit_minor: limit,
                        })
                      }
                    >
                      Повысить лимит
                    </Button>
                    <Button
                      variant="outline"
                      disabled={locked}
                      onClick={() =>
                        void command({
                          command:
                            card.status === "frozen" ? "unfreeze" : "freeze",
                        })
                      }
                    >
                      {card.status === "frozen" ? "Разморозить" : "Заморозить"}
                    </Button>
                    <Button
                      variant="destructive"
                      disabled={
                        locked ||
                        BigInt(card.full_payoff_minor) > 0n ||
                        BigInt(card.reserved_minor) > 0n
                      }
                      onClick={() => {
                        if (
                          window.confirm(
                            "Закрыть кредитную карту без долга и резервов?"
                          )
                        )
                          void command({ command: "close" })
                      }}
                    >
                      Закрыть карту
                    </Button>
                  </div>
                </div>
              </details>
            </>
          )}
        </CardContent>
      </Card>
      {card && (
        <Card className="credit-history">
          <CardContent className="credit-stack">
            {" "}
            <details>
              <summary className="cursor-pointer font-medium">
                Операции и квитанции ({card.operations.length})
              </summary>
              <div className="credit-stack">
                {card.operations.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    Операций пока нет.
                  </p>
                )}
                {card.operations.map((operation) => (
                  <div key={operation.id} className="credit-operation">
                    <div className="flex flex-wrap justify-between gap-2">
                      <span>
                        {labels[operation.kind] ?? operation.kind} ·{" "}
                        {money(operation.amount_minor)}
                      </span>
                      <Badge variant="outline">
                        {labels[operation.state] ?? operation.state}
                      </Badge>
                    </div>
                    <p className="text-xs break-all text-muted-foreground">
                      Квитанция {operation.id} ·{" "}
                      {dateTime(operation.created_at)} · комиссия{" "}
                      {money(operation.fee_minor)}
                      {operation.target
                        ? ` · получатель ${operation.target === account.id ? account.name : (recipients.find((item) => item.id === operation.target)?.owner_name ?? operation.target)}`
                        : operation.merchant
                          ? ` · ${operation.merchant}`
                          : ""}
                    </p>
                    {operation.not_before && (
                      <p className="text-sm">
                        Повторная проверка после{" "}
                        {dateTime(operation.not_before)}
                      </p>
                    )}
                    {operation.deadline && (
                      <p className="text-sm">
                        Решение до {dateTime(operation.deadline)}
                      </p>
                    )}
                    {operation.assessment && (
                      <p className="text-sm text-muted-foreground">
                        {assessmentText(operation.assessment)}
                        {operation.assessment.quality_status ===
                          "quality_target_not_met" &&
                          " Целевые показатели этой исследовательской проверки не достигнуты."}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-2">
                      {operation.allowed_actions
                        .filter((action) =>
                          ["confirm", "cancel"].includes(action)
                        )
                        .map((action) => (
                          <Button
                            key={action}
                            variant="outline"
                            disabled={locked}
                            onClick={() =>
                              void command({
                                command: action as "confirm" | "cancel",
                                operation_id: operation.id,
                              })
                            }
                          >
                            {labels[action]}
                          </Button>
                        ))}
                      {user.roles.includes("analyst") &&
                        ["settled", "executed"].includes(operation.state) && (
                          <Button
                            variant="outline"
                            disabled={
                              locked ||
                              BigInt(operation.amount_minor) <=
                                BigInt(operation.refunded_minor ?? "0")
                            }
                            onClick={() => {
                              const value = window.prompt(
                                "Учебный возврат: сумма в рублях"
                              )
                              if (value && minor(value))
                                void command({
                                  command: "refund",
                                  operation_id: operation.id,
                                  amount_minor: minor(value)!,
                                })
                            }}
                          >
                            Учебный возврат
                          </Button>
                        )}
                    </div>
                  </div>
                ))}
              </div>
            </details>
            <details>
              <summary className="cursor-pointer font-medium">
                Выписки ({card.statements.length})
              </summary>
              <div className="credit-stack">
                {card.statements.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    Первая выписка появится в начале следующего месяца.
                  </p>
                )}
                {card.statements.map((statement) => (
                  <div key={statement.id} className="credit-operation">
                    <p>
                      {dateTime(statement.period_start)} -{" "}
                      {dateTime(statement.period_end)}
                    </p>
                    <p>
                      Минимум {money(statement.minimum_due_minor)} · осталось{" "}
                      {money(statement.remaining_due_minor)} · для льготы{" "}
                      {money(statement.grace_payoff_minor)}
                    </p>
                    <p>
                      Проценты {money(statement.interest_minor)} · комиссии{" "}
                      {money(statement.fees_minor)}
                    </p>
                    <p>Внести до {dateTime(statement.due_at)} (Москва)</p>
                  </div>
                ))}
              </div>
            </details>
            <details>
              <summary className="cursor-pointer font-medium">
                Движения по кредиту ({card.entries.length})
              </summary>
              <div className="credit-stack">
                {card.entries.map((entry) => (
                  <p key={entry.id} className="text-sm break-all">
                    {dateTime(entry.created_at)} ·{" "}
                    {labels[entry.kind] ?? entry.kind}{" "}
                    {entry.component
                      ? `(${labels[entry.component] ?? entry.component})`
                      : ""}{" "}
                    · {money(entry.amount_minor)}
                    {entry.operation_id ? ` · ${entry.operation_id}` : ""}
                  </p>
                ))}
              </div>
            </details>
            {user.roles.includes("researcher") && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-muted-foreground">
                  Время демо: {dateTime(card.world_clock)}
                </span>
                <Button
                  variant="outline"
                  disabled={locked}
                  onClick={() => void advance(14400)}
                >
                  +4 часа
                </Button>
                <Button
                  variant="outline"
                  disabled={locked}
                  onClick={() => void advance(86400)}
                >
                  +1 день
                </Button>
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </section>
  )
}
