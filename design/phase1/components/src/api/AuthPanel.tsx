import { useEffect, useRef, useState, type FormEvent } from "react"
import {
  ArrowRight,
  Check,
  ChevronDown,
  Eye,
  EyeOff,
  FlaskConical,
  KeyRound,
  Landmark,
  LoaderCircle,
  LockKeyhole,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Badge } from "@/components/ui/badge"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import {
  Field,
  FieldGroup,
  FieldLabel,
  FieldDescription,
  FieldError,
} from "@/components/ui/field"
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert"
import { api, ApiError, errorMessage } from "./http"
import { authFieldErrors, trainingAccount, type AuthFields, type AuthMode } from "./auth-form"
import "../workspace/auth.css"

type DemoAccount = { username: string; password: string; label: string }
export default function AuthPanel({
  onAuthenticated,
  registrationAvailable = false,
  demoAccessPath,
}: {
  onAuthenticated: () => Promise<void>
  registrationAvailable?: boolean
  demoAccessPath?: string
}) {
  const [mode, setMode] = useState<AuthMode>("login")
  const [fields, setFields] = useState<AuthFields>({
    username: "",
    password: "",
    confirmation: "",
  })
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const [error, setError] = useState("")
  const [invalidCredentials, setInvalidCredentials] = useState(false)
  const [errors, setErrors] = useState<Partial<AuthFields>>({})
  const [accounts, setAccounts] = useState<DemoAccount[]>([])
  const [filled, setFilled] = useState("")
  const firstInput = useRef<HTMLInputElement>(null)
  const passwordInput = useRef<HTMLInputElement>(null)
  const confirmationInput = useRef<HTMLInputElement>(null)
  const alertRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (demoAccessPath !== "/demo-access.json") return
    const abort = new AbortController()
    fetch(demoAccessPath, {
      signal: abort.signal,
      credentials: "same-origin",
      cache: "no-store",
    })
      .then(async (response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (abort.signal.aborted || !Array.isArray(data?.accounts)) return
        setAccounts(
          data.accounts.filter(
            (item: DemoAccount) =>
              typeof item.username === "string" &&
              typeof item.password === "string" &&
              typeof item.label === "string"
          )
        )
      })
      .catch(() => {
        /* Ordinary login remains usable when local demo hints are unavailable. */
      })
    return () => abort.abort()
  }, [demoAccessPath])
  function change(name: keyof AuthFields, value: string) {
    setFields((previous) => ({ ...previous, [name]: value }))
    setErrors((previous) => ({ ...previous, [name]: undefined }))
    setError("")
    setInvalidCredentials(false)
    setFilled("")
  }
  const demo = trainingAccount(accounts)
  async function authenticate(method: AuthMode, values: AuthFields, openBank = false) {
    if (pending.current) return
    const nextErrors = authFieldErrors(method, values)
    setErrors(nextErrors)
    if (Object.keys(nextErrors).length) {
      if (nextErrors.username) firstInput.current?.focus()
      else if (nextErrors.password) passwordInput.current?.focus()
      else confirmationInput.current?.focus()
      return
    }
    pending.current = true
    setBusy(true)
    setError("")
    try {
      await api(method === "login" ? "/api/login/" : "/api/register/", {
        username: values.username.trim(),
        password: values.password,
        ...(method === "register"
          ? { password_confirm: values.confirmation }
          : {}),
      })
      if (openBank) window.location.hash = "client"
      await onAuthenticated()
    } catch (cause) {
      setInvalidCredentials(
        cause instanceof ApiError && cause.code === "invalid_credentials"
      )
      setError(errorMessage(cause))
      requestAnimationFrame(() => alertRef.current?.focus())
    } finally {
      pending.current = false
      setBusy(false)
    }
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    void authenticate(mode, fields)
  }
  return (
    <section className="auth-layout" aria-label="Доступ к SafeFlow">
      <div className="auth-intro">
        <Badge variant="outline">
          <span className="auth-live-dot" /> Локальный учебный стенд
        </Badge>
        <h2>
          Всё начинается
          <br />с понятного решения.
        </h2>
        <p>
          Переводите учебные деньги, разбирайте сигналы риска и проверяйте
          правила в одном пространстве.
        </p>
        <div className="auth-illustration" aria-hidden="true">
          <div className="auth-orbit" />
          <div className="auth-orbit auth-orbit-two" />
          <div className="auth-shield">
            <ShieldCheck strokeWidth={1.25} />
          </div>
          <div className="auth-flow">
            <span>
              <Landmark /> Операция
            </span>
            <ArrowRight />
            <span>
              <ShieldCheck /> Проверка
            </span>
            <ArrowRight />
            <span>
              <Check /> Решение
            </span>
          </div>
        </div>
        <div className="auth-spaces">
          <span>
            <Landmark /> Мой банк
          </span>
          <span>
            <ShieldCheck /> Аналитик
          </span>
          <span>
            <FlaskConical /> Лаборатория
          </span>
        </div>
        <p className="auth-footnote">
          Рабочие пространства зависят от роли аккаунта. Все деньги и сценарии в
          стенде учебные.
        </p>
      </div>
      <div className="auth-form-panel">
        <div className="auth-form-content">
          <div className="auth-lock">
            <LockKeyhole aria-hidden="true" />
          </div>
          <h1>
            {mode === "login" ? (demo ? "Учебный банк" : "С возвращением") : "Создайте свой аккаунт"}
          </h1>
          <p className="auth-description">
            {mode === "login"
              ? (demo ? "Учебный аккаунт готов к переводу. Новый личный счёт при регистрации пуст." : "Войдите, чтобы продолжить работу в SafeFlow.")
              : "Личный доступ к учебному банку. Начальный баланс - 0 ₽."}
          </p>
          {demo && mode === "login" && (
            <Button disabled={busy} onClick={() => {
              void authenticate("login", { ...demo, confirmation: "" }, true)
            }}>
              Войти в учебный банк <ArrowRight />
            </Button>
          )}
          <Tabs
            value={mode}
            onValueChange={(value) => {
              if (busy || (value !== "login" && value !== "register")) return
              setMode(value)
              setError("")
              setErrors({})
              setInvalidCredentials(false)
              setFilled("")
            }}
          >
            {registrationAvailable && (
              <TabsList className="auth-tabs" aria-label="Способ доступа">
                <TabsTrigger value="login" disabled={busy}>
                  Вход
                </TabsTrigger>
                <TabsTrigger value="register" disabled={busy}>
                  Регистрация
                </TabsTrigger>
              </TabsList>
            )}
            <TabsContent
              value={mode}
              aria-label={
                mode === "login" ? "Форма входа" : "Форма регистрации"
              }
            >
              <form
                id="bank-login"
                onSubmit={submit}
                noValidate
                aria-busy={busy}
              >
                <FieldGroup>
                  <Field data-invalid={!!errors.username || invalidCredentials}>
                    <FieldLabel htmlFor="login-username">Логин</FieldLabel>
                    <Input
                      ref={firstInput}
                      id="login-username"
                      name="username"
                      autoComplete="username"
                      autoCapitalize="none"
                      spellCheck={false}
                      value={fields.username}
                      onChange={(event) =>
                        change("username", event.target.value)
                      }
                      aria-invalid={!!errors.username || invalidCredentials}
                      aria-describedby={
                        errors.username
                          ? "auth-username-error"
                          : invalidCredentials
                            ? "auth-error"
                            : undefined
                      }
                      disabled={busy}
                      required
                    />
                    {errors.username && (
                      <FieldError id="auth-username-error">
                        {errors.username}
                      </FieldError>
                    )}
                  </Field>
                  <Field data-invalid={!!errors.password || invalidCredentials}>
                    <div className="auth-label-row">
                      <FieldLabel htmlFor="login-password">Пароль</FieldLabel>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setVisible(!visible)}
                        aria-pressed={visible}
                        disabled={busy}
                        aria-controls="login-password"
                      >
                        {visible ? <EyeOff /> : <Eye />}
                        {visible ? "Скрыть" : "Показать"}
                      </Button>
                    </div>
                    <Input
                      ref={passwordInput}
                      id="login-password"
                      name="password"
                      type={visible ? "text" : "password"}
                      autoComplete={
                        mode === "login" ? "current-password" : "new-password"
                      }
                      value={fields.password}
                      onChange={(event) =>
                        change("password", event.target.value)
                      }
                      aria-invalid={!!errors.password || invalidCredentials}
                      aria-describedby={
                        errors.password
                          ? "auth-password-error"
                          : invalidCredentials
                            ? "auth-error"
                            : mode === "register"
                              ? "auth-password-hint"
                              : undefined
                      }
                      disabled={busy}
                      required
                    />
                    {mode === "register" && (
                      <FieldDescription id="auth-password-hint">
                        Не короче 8 символов. Используйте буквы и цифры; логин
                        не должен быть частью пароля.
                      </FieldDescription>
                    )}
                    {errors.password && (
                      <FieldError id="auth-password-error">
                        {errors.password}
                      </FieldError>
                    )}
                  </Field>
                  {mode === "register" && (
                    <Field data-invalid={!!errors.confirmation}>
                      <FieldLabel htmlFor="register-confirmation">
                        Повторите пароль
                      </FieldLabel>
                      <Input
                        ref={confirmationInput}
                        id="register-confirmation"
                        name="password_confirm"
                        type={visible ? "text" : "password"}
                        autoComplete="new-password"
                        value={fields.confirmation}
                        onChange={(event) =>
                          change("confirmation", event.target.value)
                        }
                        aria-invalid={!!errors.confirmation}
                        aria-describedby={
                          errors.confirmation
                            ? "auth-confirmation-error"
                            : undefined
                        }
                        disabled={busy}
                        required
                      />
                      {errors.confirmation && (
                        <FieldError id="auth-confirmation-error">
                          {errors.confirmation}
                        </FieldError>
                      )}
                    </Field>
                  )}
                  {error && (
                    <Alert
                      ref={alertRef}
                      variant="destructive"
                      className="auth-error"
                      id="auth-error"
                      role="alert"
                      tabIndex={-1}
                    >
                      <TriangleAlert aria-hidden="true" />
                      <AlertTitle>
                        {invalidCredentials
                          ? "Логин или пароль не подошли"
                          : mode === "register"
                            ? "Не удалось создать аккаунт"
                            : "Не удалось войти"}
                      </AlertTitle>
                      <AlertDescription>
                        {invalidCredentials
                          ? "Проверьте раскладку и Caps Lock. Можно заполнить учебные данные ниже."
                          : error}
                      </AlertDescription>
                    </Alert>
                  )}
                  <Button type="submit" className="auth-submit" disabled={busy}>
                    {busy ? <LoaderCircle className="auth-spinner" /> : null}
                    {busy
                      ? mode === "login"
                        ? "Входим…"
                        : "Создаём аккаунт…"
                      : mode === "login"
                        ? "Войти в SafeFlow"
                        : "Создать аккаунт"}
                    {!busy && <ArrowRight data-icon="inline-end" />}
                  </Button>
                </FieldGroup>
              </form>
            </TabsContent>
          </Tabs>
          {mode === "register" && (
            <p className="auth-registration-note">
              Новый аккаунт получает только клиентский доступ и отдельный пустой
              счёт. Аналитика и лаборатория доступны в учебных аккаунтах.
            </p>
          )}
          {accounts.length > 0 && (
            <details className="auth-demo-access">
              <summary>
                <KeyRound aria-hidden="true" />
                <span>
                  Учебный вход<small>Готовые аккаунты и данные для входа</small>
                </span>
                <ChevronDown aria-hidden="true" />
              </summary>
              <div className="auth-demo-list">
                {accounts.map((account) => (
                  <div className="auth-demo-account" key={account.username}>
                    <strong>{account.label}</strong>
                    <dl>
                      <div>
                        <dt>Логин</dt>
                        <dd>
                          <code>{account.username}</code>
                        </dd>
                      </div>
                      <div>
                        <dt>Пароль</dt>
                        <dd>
                          <code>{account.password}</code>
                        </dd>
                      </div>
                    </dl>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={busy}
                      onClick={() => {
                        setMode("login")
                        setFields({
                          username: account.username,
                          password: account.password,
                          confirmation: "",
                        })
                        setError("")
                        setErrors({})
                        setInvalidCredentials(false)
                        setFilled(account.username)
                        firstInput.current?.focus()
                      }}
                    >
                      {filled === account.username ? <Check /> : <ArrowRight />}
                      {filled === account.username
                        ? "Данные заполнены"
                        : "Заполнить вход"}
                    </Button>
                  </div>
                ))}
              </div>
            </details>
          )}
          <p className="auth-privacy">
            <LockKeyhole aria-hidden="true" /> Операции и результаты сохраняются
            на сервере стенда.
          </p>
        </div>
      </div>
    </section>
  )
}
