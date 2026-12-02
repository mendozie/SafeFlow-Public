import { labMessages } from "./lab-messages.ts"
import { bankFetch } from "./origin-key.ts"

export class ApiError extends Error {
  status: number
  code?: string
  constructor(status: number, message: string, code?: string) {
    super(message)
    this.status = status
    this.code = code
  }
}
let expectedActor: string | null = null
export function setExpectedActor(actor: string | null) {
  expectedActor = actor
}
const messages: Record<string, string> = {
  ...labMessages,
  session_actor_changed:
    "В другой вкладке сменился пользователь. Обновите сессию перед действием.",
  incorrect_password: "Текущий пароль указан неверно.",
  password_mismatch: "Новые пароли не совпадают.",
  invalid_password_request:
    "Заполните текущий пароль и два поля нового пароля.",
  external_savings_target:
    "Перевод другому человеку доступен только на основной счёт.",
  insufficient_funds: "Недостаточно доступных средств.",
  invalid_target: "Получатель недоступен для этого счёта.",
  source_not_owned: "Этот счёт недоступен.",
  idempotency_conflict:
    "Распоряжение с этим ключом уже имеет другие реквизиты.",
  invalid_credentials: "Проверьте имя пользователя и пароль.",
}
export async function apiResponse<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  method?: "PUT"
): Promise<{ data: T; headers: Headers }> {
  const requestMethod = method ?? (body === undefined ? "GET" : "POST")
  const csrf =
    typeof document === "undefined"
      ? ""
      : (document.cookie
          .split("; ")
          .find((row) => row.startsWith("csrftoken="))
          ?.split("=")
          .slice(1)
          .join("=") ?? "")
  const response = await bankFetch(path, {
    method: requestMethod,
    signal,
    headers: {
      Accept: "application/json",
      ...(expectedActor && path !== "/api/session/" && path !== "/api/login/"
        ? { "X-SafeFlow-Actor": expectedActor }
        : {}),
      ...(body === undefined
        ? {}
        : {
            "Content-Type": "application/json",
            "X-CSRFToken": decodeURIComponent(csrf),
          }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const serverFailure = requestMethod === "GET"
      ? "Не удалось получить данные с сервера. Повторите запрос позже."
      : "Сервер не подтвердил результат запроса. Уточните статус операции."
    const detail =
      typeof data?.detail === "string"
        ? data.detail
        : typeof data?.error === "string"
          ? data.error
          : typeof data?.[0] === "string"
            ? data[0]
            : ""
    if (typeof data?.detail === "string" && ["too_many_attempts", "registration_unavailable"].includes(data.error)) {
      throw new ApiError(response.status, data.detail, data.error)
    }
    throw new ApiError(
      response.status,
      messages[detail] ??
        (response.status === 401 || response.status === 403
          ? "Сессия завершена или действие недоступно. Войдите заново."
          : response.status >= 500
            ? serverFailure
            : `Сервер отклонил запрос (${response.status}). ${detail}`),
      typeof data?.error === "string" ? data.error : undefined
    )
  }
  if (data === null) throw new Error("Сервер вернул неожиданный ответ.")
  return { data: data as T, headers: response.headers }
}
export async function api<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal
): Promise<T> {
  return (await apiResponse<T>(path, body, signal)).data
}
export function errorMessage(error: unknown): string {
  return error instanceof TypeError
    ? "Нет связи с сервером. Проверьте соединение и повторите запрос."
    : error instanceof Error
      ? error.message
      : "Не удалось выполнить запрос."
}
