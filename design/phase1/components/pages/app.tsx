import {
  lazy,
  Suspense,
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react"
import {
  ArrowDownToLine,
  ArrowUpRight,
  Bell,
  Clock3,
  FlaskConical,
  Landmark,
  ShieldCheck,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card"
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog"
import { createDemoBank, type BankState } from "./demo-bank"
import { Activity, Overview, History, PaymentPage, Transfer } from "./client"
import { LinkButton } from "./presentation"
import { receiptLink } from "./format"
import Credit from "./credit"
import Analyst from "./analyst"
import mark from "../../workspace/mark.svg"
import "./theme.css"
import "../src/workspace/shell.css"
import "../src/workspace/client.css"
import "../src/workspace/motion.css"
import "./style.css"

const Lab = lazy(() => import("../src/workspace/Lab"))
const roles = [
  { href: "client", text: "Мой банк", icon: Landmark },
  { href: "analyst", text: "Аналитик", icon: ShieldCheck },
  { href: "lab", text: "Лаборатория", icon: FlaskConical },
]
const tabs = [
  ["client", "Обзор"],
  ["client/credit", "Кредитная карта"],
  ["client/transfer", "Переводы"],
  ["client/history", "История"],
]
const readRoute = () => window.location.hash.slice(1) || "client"

function ClientNavigation({
  route,
  state,
}: {
  route: string
  state: BankState
}) {
  const [events, setEvents] = useState(false)
  const pending = state.active?.operation.stage === "confirmation"
  return (
    <>
      <div className="client-topline">
        <nav className="client-nav" aria-label="Разделы банка">
          {tabs.map(([href, title]) => (
            <a
              key={href}
              href={"#" + href}
              aria-current={
                route === href ||
                (href !== "client" && route.startsWith(href + "/"))
                  ? "page"
                  : undefined
              }
            >
              {title}
            </a>
          ))}
        </nav>
        <span className="pages-account-name">
          <Landmark size={17} />
          Демонстрационный банк · Основной
        </span>
        <Dialog open={events} onOpenChange={setEvents}>
          <DialogTrigger render={<Button variant="outline" />}>
            <Bell />
            События{pending && <span className="notice-dot" />}
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>События по вашим деньгам</DialogTitle>
              <DialogDescription>
                {pending
                  ? "Один перевод ожидает вашего подтверждения."
                  : "Недавние операции по учебному счёту."}
              </DialogDescription>
            </DialogHeader>
            <div
              onClick={(e) => {
                if ((e.target as Element).closest("a")) setEvents(false)
              }}
            >
              <Activity records={state.records.slice(0, 3)} />
            </div>
          </DialogContent>
        </Dialog>
      </div>
      <details className="client-clock-note">
        <summary>
          <Clock3 />
          <span>
            Учебный банк <strong>Демонстрационный счёт</strong>
          </span>
          <Badge variant="outline">Демо</Badge>
        </summary>
        <p>
          Получатели, деньги и начальная история синтетические. Переводы и
          заключения сохраняются в памяти этой вкладки до перезагрузки.
        </p>
      </details>
    </>
  )
}

function Missing({ operation = false }: { operation?: boolean }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          {operation
            ? "Операция недоступна в этой вкладке"
            : "Страница не найдена"}
        </CardTitle>
        <CardDescription>
          {operation
            ? "Перевод доступен до перезагрузки страницы. Начальные примеры остаются в истории."
            : "Откройте один из разделов SafeFlow."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <LinkButton href={operation ? "#client/history" : "#client"}>
          {operation ? "К истории операций" : "В мой банк"}
        </LinkButton>
      </CardContent>
    </Card>
  )
}

export default function App() {
  const [bank] = useState(createDemoBank)
  const [state, setState] = useState(bank.snapshot)
  const subscribe = useCallback(
    (notify: () => void) => {
      const changed = () => {
        if (readRoute() === "client/transfer") {
          const active = bank.snapshot().active
          if (active && active.operation.stage !== "confirmation")
            setState(bank.begin())
        }
        notify()
      }
      window.addEventListener("hashchange", changed)
      return () => window.removeEventListener("hashchange", changed)
    },
    [bank]
  )
  const route = useSyncExternalStore(subscribe, readRoute)
  const [reviews, setReviews] = useState<Record<string, string>>({})
  const main = useRef<HTMLElement>(null)
  const previous = useRef(route)
  const role = route.split("/")[0]
  useLayoutEffect(() => {
    document.title =
      "SafeFlow · " +
      (tabs.find(([path]) => path === route)?.[1] ??
        roles.find((r) => r.href === role)?.text ??
        "Учебный банк")
    if (previous.current !== route) {
      main.current?.focus({ preventScroll: true })
      window.scrollTo(0, 0)
    }
    previous.current = route
  }, [route, role])
  function begin(id?: string) {
    setState(bank.begin(id))
    window.location.hash = "client/transfer"
  }
  function send() {
    const next = bank.send(state.draft.recipientId, state.draft.amount)
    setState(next)
    if (next.active) window.location.hash = receiptLink(next.active)
  }
  function payment(item: NonNullable<BankState["active"]>) {
    function finish(next: BankState) {
      setState(next)
      window.location.hash = receiptLink(item)
    }
    return (
      <PaymentPage
        item={item}
        begin={begin}
        confirm={() => finish(bank.confirm())}
        cancel={() => finish(bank.cancel())}
      />
    )
  }

  let content: ReactNode
  if (role === "client") {
    let page: ReactNode
    if (route === "client") page = <Overview state={state} begin={begin} />
    else if (route === "client/credit" || route === "client/credit/statement")
      page = <Credit details={route.endsWith("/statement")} />
    else if (route === "client/history") page = <History state={state} />
    else if (route === "client/transfer")
      page = state.active ? (
        payment(state.active)
      ) : (
        <Transfer
          state={state}
          update={(changes) => setState(bank.updateDraft(changes))}
          send={send}
        />
      )
    else if (route.startsWith("client/history/")) {
      const item = state.records.find(
        (r) => r.key === route.slice("client/history/".length)
      )
      page = item ? payment(item) : <Missing operation />
    } else page = <Missing />
    content = (
      <section className="client-workspace" data-page={route}>
        <ClientNavigation route={route} state={state} />
        {page}
      </section>
    )
  } else if (route === "analyst" || route.startsWith("analyst/payment/")) {
    content = (
      <Analyst
        records={state.records}
        selectedKey={
          route === "analyst"
            ? undefined
            : route.slice("analyst/payment/".length)
        }
        reviews={reviews}
        save={(id, value) => setReviews((prev) => ({ ...prev, [id]: value }))}
      />
    )
  } else if (route === "lab")
    content = (
      <Suspense fallback={<p role="status">Открываем лабораторию…</p>}>
        <Lab />
      </Suspense>
    )
  else content = <Missing />
  return (
    <div className="safeflow-app pages-app">
      <a
        className="skip-link"
        href="#workspace-main"
        onClick={(e) => {
          e.preventDefault()
          main.current?.focus()
        }}
      >
        К содержимому
      </a>
      <header className="sf-header">
        <a className="brand" href="#client">
          <img src={mark} alt="" width="36" height="36" />
          SafeFlow
        </a>
        <nav className="sf-roles" aria-label="Рабочие пространства">
          {roles.map(({ href, text, icon: Icon }) => (
            <a
              key={href}
              href={"#" + href}
              aria-current={role === href ? "page" : undefined}
            >
              <Icon size={20} />
              {text}
            </a>
          ))}
        </nav>
        <div className="sf-demo">
          <Badge variant="outline">Демостенд</Badge>
          <Button
            variant="outline"
            render={
              <a
                href="https://github.com/mendozie/SafeFlow-Public/releases"
                target="_blank"
                rel="noopener noreferrer"
              />
            }
            nativeButton={false}
          >
            <ArrowDownToLine />
            Скачать для Windows
          </Button>
        </div>
      </header>
      <main id="workspace-main" ref={main} tabIndex={-1}>
        {content}
      </main>
      <footer className="sf-footer">
        <span>SafeFlow · Учебный банк и антифрод-лаборатория</span>
        <a
          href="https://github.com/mendozie/SafeFlow-Public"
          target="_blank"
          rel="noopener noreferrer"
        >
          Код проекта <ArrowUpRight size={16} />
        </a>
      </footer>
    </div>
  )
}
