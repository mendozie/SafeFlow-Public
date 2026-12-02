import { useState } from "react"
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ClipboardCheck,
  ListChecks,
  ReceiptText,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { operationAmount } from "../src/workspace/client-presentation.mjs"
import { type BankRecord, thresholdMinor } from "./demo-bank"
import { LinkButton } from "./presentation"
import {
  analystLink,
  analystVerdicts,
  money,
  outcome,
  receiptLink,
  reference,
} from "./format"
import "../src/workspace/analyst.css"
import "../src/workspace/analyst-ux.css"
import "../src/workspace/assessment-help.css"

type Reviews = Record<string, string>
function Review({
  saved,
  save,
}: {
  saved?: string
  save: (value: string) => void
}) {
  const [draft, setDraft] = useState(saved ?? "")
  return (
    <Card>
      <CardHeader>
        <CardTitle>Заключение аналитика</CardTitle>
        <CardDescription>
          Сохраняется в этой вкладке отдельно от решения банка.
        </CardDescription>
      </CardHeader>
      <CardContent className="pages-stack">
        <Field>
          <FieldLabel id="conclusion-label">Выберите заключение</FieldLabel>
          <ToggleGroup
            className="analyst-verdict"
            aria-labelledby="conclusion-label"
            orientation="vertical"
            variant="outline"
            value={draft ? [draft] : []}
            onValueChange={(values) => setDraft(values[0] ?? "")}
          >
            {analystVerdicts.map((value) => (
              <ToggleGroupItem
                key={value}
                value={value}
                data-conclusion={value}
              >
                <span className="analyst-verdict-mark" aria-hidden="true">
                  {value === draft && <Check />}
                </span>
                <span>{value}</span>
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </Field>
        <Button
          disabled={!draft || draft === saved}
          onClick={() => save(draft)}
        >
          <ClipboardCheck />
          Сохранить заключение
        </Button>
        {saved && <p role="status">Сохранено: {saved}.</p>}
      </CardContent>
    </Card>
  )
}

function Detail({
  item,
  saved,
  save,
}: {
  item: BankRecord
  saved?: string
  save: (verdict: string) => void
}) {
  const { operation: op, assessment } = item
  const incoming = op.direction === "incoming"
  const title = assessment?.needsConfirmation
    ? "Банк запросил подтверждение"
    : assessment
      ? "Банк разрешил перевод"
      : "Поступление на счёт"
  return (
    <div className="analyst-detail-card">
      <header className="analyst-detail-head">
        <div>
          <p className="analyst-eyebrow">{reference(item)}</p>
          <h2>{incoming ? "Входящее поступление" : "Внутренний перевод"}</h2>
        </div>
        <div className="analyst-operation-meta">
          <Badge variant="outline">{saved ?? "Без заключения"}</Badge>
          <small>{op.date} МСК</small>
        </div>
      </header>
      <Card className="analyst-overview">
        <div className="analyst-transfer-detail">
          <CardHeader>
            <CardDescription>Сумма перевода</CardDescription>
            <CardTitle className="analyst-amount">
              {operationAmount(op.amountMinor, op.direction)}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="analyst-parties">
              <div className="analyst-party">
                <span className="analyst-mini-label">Отправитель</span>
                <strong>{incoming ? op.recipient : "Демо · Основной"}</strong>
                {incoming && <span>Счёт {op.recipientAccount}</span>}
              </div>
              <ArrowRight className="analyst-party-arrow" />
              <div className="analyst-party">
                <span className="analyst-mini-label">Получатель</span>
                <strong>{incoming ? "Демо · Основной" : op.recipient}</strong>
                {!incoming && <span>Счёт {op.recipientAccount}</span>}
              </div>
            </div>
          </CardContent>
        </div>
        <div className="analyst-assessment">
          <section className="analyst-score">
            <span className="analyst-mini-label">Исход платежа</span>
            <strong className="pages-outcome">{outcome(item)}</strong>
          </section>
          <section className="analyst-policy">
            <span className="analyst-mini-label">Способ проверки</span>
            <strong>
              {assessment ? "Правило банка" : "Запись начальной истории"}
            </strong>
          </section>
        </div>
      </Card>
      <div className="pages-analysis-grid">
        <Card className="analyst-reason-panel">
          <CardHeader>
            <CardDescription className="analyst-step-label">
              <ListChecks size={18} />
              Основание проверки
            </CardDescription>
            <CardTitle>{title}</CardTitle>
          </CardHeader>
          <CardContent className="pages-stack">
            {assessment ? (
              <>
                <p>
                  При первом переводе получателю на сумму от{" "}
                  {money(thresholdMinor)} банк запрашивает подтверждение.
                </p>
                <dl className="analyst-reason-values">
                  <div>
                    <dt>Предыдущих переводов получателю</dt>
                    <dd>{assessment.priorTransfers}</dd>
                  </div>
                  <div>
                    <dt>Сравнение с порогом</dt>
                    <dd>
                      {money(op.amountMinor)}{" "}
                      {op.amountMinor >= thresholdMinor ? "≥" : "<"}{" "}
                      {money(thresholdMinor)}
                    </dd>
                  </div>
                </dl>
                <p>
                  {assessment.needsConfirmation
                    ? op.stage === "confirmation"
                      ? "Сумма в резерве до решения клиента."
                      : op.stage === "cancelled"
                        ? "Клиент отменил перевод. Банк снял резерв."
                        : "Клиент подтвердил перевод. Банк зачислил деньги получателю."
                    : assessment.priorTransfers
                      ? "Клиент уже переводил деньги этому получателю. Перевод исполнен сразу."
                      : "Сумма ниже порога. Дополнительное подтверждение не потребовалось."}
                </p>
              </>
            ) : (
              <p>
                Учебная бухгалтерия пополнила основной счёт. Правило
                подтверждения применяется к исходящим переводам.
              </p>
            )}
          </CardContent>
        </Card>
        <Review key={item.key} saved={saved} save={save} />
      </div>
      <LinkButton href={receiptLink(item)} variant="outline">
        <ReceiptText />
        {op.stage === "settled" ? "К квитанции" : "Открыть у клиента"}
      </LinkButton>
    </div>
  )
}

export default function Analyst({
  records,
  selectedKey,
  reviews,
  save,
}: {
  records: BankRecord[]
  selectedKey?: string
  reviews: Reviews
  save: (id: string, value: string) => void
}) {
  const [query, setQuery] = useState("")
  const [risk, setRisk] = useState("all")
  const rows = records.filter((item) => {
    const term = query.trim().toLocaleLowerCase("ru")
    return (
      (reference(item) + " " + item.operation.recipient)
        .toLocaleLowerCase("ru")
        .includes(term) &&
      (risk === "all" ||
        (risk === "signal"
          ? item.assessment?.needsConfirmation
          : !item.assessment?.needsConfirmation))
    )
  })
  const item = selectedKey
    ? records.find((r) => r.key === selectedKey)
    : rows[0]
  return (
    <section
      className="analyst-workspace"
      data-view={selectedKey ? "detail" : "queue"}
      aria-label="Рабочее место аналитика"
    >
      <header className="analyst-page-head">
        <h1>Проверка операций</h1>
        <div className="analyst-page-meta">
          <Badge variant="outline">Синтетический банк</Badge>
        </div>
      </header>
      <details className="pages-help">
        <summary>Как разобрать перевод</summary>
        <p>
          Найдите операцию в очереди, сверьте реквизиты и откройте основание
          проверки. Заключение аналитика можно сохранить после просмотра.
        </p>
      </details>
      <div className="analyst-layout">
        <Card className="analyst-queue" aria-label="Очередь операций">
          <CardHeader className="analyst-queue-head">
            <CardTitle>Очередь операций</CardTitle>
            <FieldGroup className="analyst-queue-controls">
              <Field>
                <FieldLabel htmlFor="case-search">Найти имя или ID</FieldLabel>
                <Input
                  id="case-search"
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="case-signal">
                  Срабатывание правил
                </FieldLabel>
                <NativeSelect
                  id="case-signal"
                  value={risk}
                  onChange={(e) => setRisk(e.target.value)}
                >
                  <NativeSelectOption value="all">
                    Все операции
                  </NativeSelectOption>
                  <NativeSelectOption value="signal">
                    Есть сигнал правила
                  </NativeSelectOption>
                  <NativeSelectOption value="clear">
                    Без сигнала
                  </NativeSelectOption>
                </NativeSelect>
              </Field>
            </FieldGroup>
          </CardHeader>
          <CardContent className="analyst-queue-results">
            {rows.map((row) => (
              <a
                key={row.key}
                className="analyst-case"
                aria-current={row.key === item?.key ? "page" : undefined}
                href={analystLink(row)}
              >
                <span className="analyst-avatar" aria-hidden="true">
                  {Array.from(row.operation.recipient)[0]}
                </span>
                <span className="analyst-case-line">
                  <span className="analyst-case-person">
                    <strong>{row.operation.recipient}</strong>
                    <small>{row.operation.date}</small>
                  </span>
                  <span className="analyst-case-money">
                    <strong>{money(row.operation.amountMinor)}</strong>
                    {row.assessment && (
                      <Badge
                        variant="outline"
                        data-tone={
                          row.assessment.needsConfirmation
                            ? "danger"
                            : undefined
                        }
                      >
                        {row.assessment.needsConfirmation
                          ? "Есть сигнал правила"
                          : "Нет сигнала правил"}
                      </Badge>
                    )}
                  </span>
                </span>
                <Badge variant="outline" className="analyst-case-conclusion">
                  {reviews[row.key] ?? "Без заключения"}
                </Badge>
                <span className="analyst-case-status">{outcome(row)}</span>
              </a>
            ))}
            {!rows.length && (
              <p role="status">По этим условиям операций нет.</p>
            )}
          </CardContent>
        </Card>
        <div className="analyst-detail">
          <div className="analyst-back">
            <LinkButton href="#analyst" variant="outline">
              <ArrowLeft />К очереди
            </LinkButton>
          </div>
          {item ? (
            <Detail
              item={item}
              saved={reviews[item.key]}
              save={(v) => save(item.key, v)}
            />
          ) : (
            <Card>
              <CardHeader>
                <CardTitle>
                  {selectedKey
                    ? "Операция недоступна в этой вкладке"
                    : "Выберите операцию"}
                </CardTitle>
                <CardDescription>
                  В очереди показаны операции текущего сеанса и начальная
                  учебная история.
                </CardDescription>
              </CardHeader>
            </Card>
          )}
        </div>
      </div>
    </section>
  )
}
