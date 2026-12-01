import type { Session } from "./contracts"

export type AuthMode = "login" | "register"
export type AuthFields = {
  username: string
  password: string
  confirmation: string
}

export function trainingAccount<T extends { username: string }>(accounts: T[]) {
  return accounts.find((account) => account.username === "pre-demo")
}

export function loggedOutSession(current: Session | null): Session {
  return { ...current, authenticated: false, user: null }
}

export function authFieldErrors(
  mode: AuthMode,
  fields: AuthFields
): Partial<AuthFields> {
  const errors: Partial<AuthFields> = {}
  if (!fields.username.trim()) errors.username = "Введите логин."
  if (!fields.password) errors.password = "Введите пароль."
  if (mode === "register" && fields.password !== fields.confirmation)
    errors.confirmation = "Пароли не совпадают."
  return errors
}
