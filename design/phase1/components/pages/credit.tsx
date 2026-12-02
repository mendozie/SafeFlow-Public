import { ArrowLeft, ArrowRight, FileText } from "lucide-react"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { LinkButton } from "./presentation"
import { money } from "./format"
import mark from "../../workspace/mark.svg"
import "../src/workspace/credit-workspace.css"

const statement = [
  { date: "04.11.2026", name: "Книжный магазин", amount: -260000 },
  { date: "12.11.2026", name: "Железнодорожный билет", amount: -840000 },
  { date: "20.11.2026", name: "Супермаркет", amount: -130000 },
  { date: "26.11.2026", name: "Погашение с основного счёта", amount: 230000 },
]
const limit = 10_000_000
const spent = -statement.reduce(
  (sum, entry) => sum + Math.min(entry.amount, 0),
  0
)
const paid = statement.reduce(
  (sum, entry) => sum + Math.max(entry.amount, 0),
  0
)
const debt = spent - paid
export default function Credit({ details }: { details: boolean }) {
  return (
    <section className="credit-workspace">
      <div className="credit-heading">
        <div>
          <h1>{details ? "Выписка по карте" : "Кредитная карта"}</h1>
          <p>
            {details
              ? "Учебная карта •• 8064 · 01.11.2026 - 30.11.2026"
              : "Учебная карта •• 8064 · Состояние на 30.11.2026"}
          </p>
        </div>
        <Badge variant="outline">Для просмотра</Badge>
      </div>
      {details ? (
        <>
          <Card>
            <CardHeader>
              <CardTitle>Операции за ноябрь</CardTitle>
              <CardDescription>
                Долг на начало периода: {money(0)}.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <table className="statement-table">
                <caption className="sr-only">
                  Движения по учебной кредитной карте за ноябрь
                </caption>
                <thead>
                  <tr>
                    <th>Дата</th>
                    <th>Операция</th>
                    <th>Сумма</th>
                  </tr>
                </thead>
                <tbody>
                  {statement.map((entry) => (
                    <tr key={entry.date}>
                      <td>{entry.date}</td>
                      <td>{entry.name}</td>
                      <td>
                        {entry.amount > 0 ? "+" : "−"}
                        {money(Math.abs(entry.amount))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <dl className="details-list statement-totals">
                <div>
                  <dt>Покупки</dt>
                  <dd>{money(spent)}</dd>
                </div>
                <div>
                  <dt>Погашено</dt>
                  <dd>{money(paid)}</dd>
                </div>
                <div>
                  <dt>Долг на конец периода</dt>
                  <dd>{money(debt)}</dd>
                </div>
              </dl>
            </CardContent>
          </Card>
          <LinkButton href="#client/credit" variant="outline">
            <ArrowLeft />К карте
          </LinkButton>
        </>
      ) : (
        <div className="credit-grid">
          <Card className="credit-hero">
            <CardHeader>
              <CardTitle>Доступно сейчас</CardTitle>
            </CardHeader>
            <CardContent className="credit-hero-content">
              <div className="credit-hero-main">
                <strong className="credit-available">
                  {money(limit - debt)}
                </strong>
                <div className="credit-limit-track" aria-hidden="true">
                  <span
                    style={{ width: ((limit - debt) / limit) * 100 + "%" }}
                  />
                </div>
                <dl className="credit-hero-facts">
                  <div>
                    <dt>Основной долг</dt>
                    <dd>{money(debt)}</dd>
                  </div>
                  <div>
                    <dt>Кредитный лимит</dt>
                    <dd>{money(limit)}</dd>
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
                <span className="credit-card-caption">
                  Учебная карта · 8064
                </span>
              </div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Последняя выписка</CardTitle>
              <CardDescription>Ноябрь 2026 года</CardDescription>
            </CardHeader>
            <CardContent className="pages-stack">
              <dl className="details-list">
                <div>
                  <dt>Покупки</dt>
                  <dd>{money(spent)}</dd>
                </div>
                <div>
                  <dt>Погашено</dt>
                  <dd>{money(paid)}</dd>
                </div>
              </dl>
              <LinkButton href="#client/credit/statement">
                <FileText />
                Открыть выписку
                <ArrowRight />
              </LinkButton>
            </CardContent>
          </Card>
        </div>
      )}
    </section>
  )
}
