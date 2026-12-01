import {
  useEffect,
  useLayoutEffect,
  useCallback,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
} from "react"
import { FlaskConical, Landmark, ShieldCheck } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import PaymentLesson from "./workspace/PaymentLesson"
import ExampleLesson from "./workspace/ExampleLesson"
import { paymentRoute } from "./api/payment-route"
import Client from "./workspace/Client"
import Analyst from "./workspace/Analyst"
import Lab from "./workspace/LiveLab"
import MotionSettings from "./workspace/MotionSettings"
import { isMotionReduced } from "./workspace/motion-preference"
import { useSmoothScroll } from "./workspace/use-smooth-scroll"
import { mayLeaveWorkspace } from "./workspace/draft-guard"
import PasswordSettings from "./api/PasswordSettings"
import AuthPanel from "./api/AuthPanel"
import { loggedOutSession } from "./api/auth-form"
import { api, ApiError, errorMessage, setExpectedActor } from "./api/http"
import type { Session } from "./api/contracts"
import { Button } from "@/components/ui/button"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import mark from "../../workspace/mark.svg"

const subscribe = (fn: () => void) => {
  let accepted = getRoute()
  const handle = () => {
    const next = getRoute()
    if (next !== accepted && !mayLeaveWorkspace(next)) {
      history.replaceState(null, "", `#${accepted}`)
      return
    }
    accepted = next
    fn()
  }
  window.addEventListener("hashchange", handle)
  return () => window.removeEventListener("hashchange", handle)
}
const getRoute = () => window.location.hash.slice(1) || "client"
const startupRetryDelays = [1000, 2000, 4000]
const routes = [
  "client",
  "client/credit",
  "client/transfer",
  "client/history",
  "analyst",
  "analyst/examples",
  "lab",
]
export default function App() {
  useSmoothScroll()
  const [session, setSession] = useState<Session | null>(null)
  const sessionRef = useRef<Session | null>(null)
  const [startupMessage, setStartupMessage] = useState("")
  const [startupAttempt, setStartupAttempt] = useState(0)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const loadSession = useCallback(async () => {
    try {
      const next = await api<Session>("/api/session/")
      if (
        sessionRef.current?.user?.id &&
        next.user?.id !== sessionRef.current.user.id &&
        !mayLeaveWorkspace()
      ) {
        setError(
          "В другой вкладке сменился пользователь. Сохраните или оставьте черновик, затем обновите сессию."
        )
        return
      }
      sessionRef.current = next
      setExpectedActor(next.user?.id ?? null)
      setSession(next)
      setError("")
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }, [])
  useEffect(() => {
    let disposed = false
    let activeRequest: AbortController | undefined
    let requestTimeout: number | undefined
    let retryTimer: number | undefined
    async function readSession(attempt: number) {
      const request = new AbortController()
      activeRequest = request
      requestTimeout = window.setTimeout(() => request.abort(), 8000)
      try {
        const next = await api<Session>("/api/session/", undefined, request.signal)
        if (disposed) return
        sessionRef.current = next
        setExpectedActor(next.user?.id ?? null)
        setSession(next)
      } catch (cause) {
        if (disposed) return
        const temporary =
          request.signal.aborted || cause instanceof TypeError ||
          (cause instanceof ApiError && [408, 500, 502, 503, 504].includes(cause.status))
        if (!temporary) {
          setStartupMessage(errorMessage(cause))
          return
        }
        if (attempt === startupRetryDelays.length) {
          setStartupMessage("Проверьте, запущен ли API SafeFlow, и повторите подключение.")
          return
        }
        setStartupMessage("Сервер пока недоступен. Повторяем подключение автоматически.")
        retryTimer = window.setTimeout(() => void readSession(attempt + 1), startupRetryDelays[attempt])
      } finally {
        window.clearTimeout(requestTimeout)
        activeRequest = undefined
      }
    }
    void readSession(0)
    return () => {
      disposed = true
      window.clearTimeout(retryTimer)
      window.clearTimeout(requestTimeout)
      activeRequest?.abort()
    }
  }, [startupAttempt])
  useEffect(() => {
    const onFocus = () => {
      if (sessionRef.current) void loadSession()
    }
    window.addEventListener("focus", onFocus)
    return () => window.removeEventListener("focus", onFocus)
  }, [loadSession])
  async function logout() {
    if (busy) return
    if (!mayLeaveWorkspace()) return
    setBusy(true)
    setError("")
    try {
      await api("/api/logout/", {})
      sessionRef.current = loggedOutSession(sessionRef.current)
      setExpectedActor(null)
      setSession(sessionRef.current)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }
  const raw = useSyncExternalStore(subscribe, getRoute)
  const allowed = session?.user?.roles ?? []
  const fallback = allowed.includes("client")
    ? "client"
    : allowed.includes("analyst")
      ? "analyst"
      : "lab"
  const requestedRole = raw.split("/")[0]
  const permitted = allowed.includes(
    requestedRole === "lab"
      ? "researcher"
      : (requestedRole as "client" | "analyst")
  )
  const payment = paymentRoute(raw, allowed)
  const route = payment ? raw : routes.includes(raw) && permitted ? raw : fallback
  const role = route.split("/")[0]
  const previous = useRef(route)
  useLayoutEffect(() => {
    if (previous.current !== route) {
      document.getElementById("workspace-main")?.focus()
      window.scrollTo(0, 0)
    }
    const animation = isMotionReduced()
      ? undefined
      : document.getElementById("workspace-main")?.animate(
          [
            { opacity: 0, transform: "translateY(12px)" },
            { opacity: 1, transform: "translateY(0)" },
          ],
          { duration: 480, easing: "cubic-bezier(.4,0,.2,1)" }
        )
    previous.current = route
    document.title = `SafeFlow · ${!session?.authenticated ? "Вход" : role === "client" ? "Мой банк" : role === "analyst" ? "Аналитик" : "Лаборатория"}`
    return () => animation?.cancel()
  }, [route, role, session?.authenticated])
  return (
    <div className="safeflow-app" data-auth={!session?.authenticated}>
      <a
        className="skip-link"
        href="#workspace-main"
        onClick={(e) => {
          e.preventDefault()
          document.getElementById("workspace-main")?.focus()
        }}
      >
        К содержимому
      </a>
      <header className="sf-header">
        <a href="#client" className="brand" aria-label="SafeFlow - главная">
          <span
            aria-hidden="true"
            className="brand-mark"
            style={{ backgroundImage: `url(${JSON.stringify(mark)})` }}
          />
          SafeFlow
        </a>
        <nav
          aria-label="Рабочие пространства"
          className="sf-roles"
          style={
            {
              "--role-count": Math.max(
                1,
                ["client", "analyst", "researcher"].filter((role) =>
                  allowed.includes(role as "client" | "analyst" | "researcher")
                ).length
              ),
              ...(allowed.length ? {} : { display: "none" }),
            } as CSSProperties
          }
        >
          {allowed.includes("client") && (
            <a
              href="#client"
              data-role="client"
              aria-current={role === "client" ? "page" : undefined}
            >
              <Landmark size={20} />
              Мой банк
            </a>
          )}
          {allowed.includes("analyst") && (
            <a
              href="#analyst"
              data-role="analyst"
              aria-current={role === "analyst" ? "page" : undefined}
            >
              <ShieldCheck size={20} />
              Аналитик
            </a>
          )}
          {allowed.includes("researcher") && (
            <a
              href="#lab"
              data-role="lab"
              aria-current={role === "lab" ? "page" : undefined}
            >
              <FlaskConical size={20} />
              Лаборатория
            </a>
          )}
        </nav>
        <span className="sf-demo">
          <Badge variant="outline" className="hidden md:inline-flex">
            Стенд
          </Badge>
          {session?.user && (
            <>
              <span className="hidden md:inline">{session.user.username}</span>
              <PasswordSettings
                key={session.user.id}
                username={session.user.username}
              />
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => void logout()}
              >
                Выйти
              </Button>
            </>
          )}
        </span>
      </header>
      <main id="workspace-main" tabIndex={-1}>
        {error && (
          <Alert role="alert">
            <AlertTitle>Нет связи с банком</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
            <Button variant="outline" onClick={() => void loadSession()}>
              Повторить
            </Button>
          </Alert>
        )}
        {!session ? (
          startupMessage ? (
            <Alert role="alert">
              <AlertTitle>Подключение к банку</AlertTitle>
              <AlertDescription>{startupMessage}</AlertDescription>
              <Button variant="outline" onClick={() => {
                setStartupMessage("")
                setStartupAttempt(attempt => attempt + 1)
              }}>
                Повторить
              </Button>
            </Alert>
          ) : <p role="status">Подключаемся к банку…</p>
        ) : !session.authenticated || !session.user ? (
          <AuthPanel
            onAuthenticated={loadSession}
            registrationAvailable={session.registration_available}
            demoAccessPath={session.demo_access_path}
          />
        ) : !allowed.length ? (
          <Alert>
            <AlertTitle>Нет доступных рабочих пространств</AlertTitle>
          </Alert>
        ) : payment?.page === "client/transfer" ? (
          <Client key={session.user.id + route} page="client/transfer" user={session.user} paymentId={payment.id} />
        ) : payment ? (
          <PaymentLesson key={session.user.id + route} id={payment.id}
            detailed={payment.page === "analyst/payment"} canAnalyze={allowed.includes("analyst")} />
        ) : route === "analyst/examples" ? (
          <ExampleLesson key={session.user.id} />
        ) : role === "client" ? (
          <Client key={session.user.id} page={route} user={session.user} />
        ) : role === "analyst" ? (
          <Analyst key={session.user.id} />
        ) : (
          <Lab key={session.user.id} />
        )}
      </main>
      <footer className="sf-footer">
        <span>SafeFlow · Экспериментальный стенд</span>
        <MotionSettings />
        <span>Учебные деньги · данные сохраняются на сервере</span>
      </footer>
    </div>
  )
}
