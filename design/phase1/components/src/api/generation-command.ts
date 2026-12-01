import { ApiError } from "./http.ts"

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">
type Pending = {
  path: string
  input: Record<string, unknown>
  key: string
  uncertain: boolean
}
export function generationCommand(
  storage: Store,
  actor: string,
  send: (path: string, body: Record<string, unknown>) => Promise<unknown>,
  key: () => string = () => crypto.randomUUID()
) {
  const name = `safeflow.generation.pending:${actor}`
  let pending = JSON.parse(storage.getItem(name) ?? "null") as Pending | null
  if (pending) pending.uncertain = true
  let flight: Promise<unknown> | null = null
  function submit(
    path: string,
    input: Record<string, unknown>
  ): Promise<unknown> {
    if (flight) return flight
    if (
      pending &&
      (pending.path !== path ||
        JSON.stringify(pending.input) !== JSON.stringify(input))
    )
      return Promise.reject(
        new Error("Сначала уточните результат предыдущего запуска.")
      )
    pending ??= {
      path,
      input: structuredClone(input),
      key: key(),
      uncertain: false,
    }
    const request = pending
    storage.setItem(name, JSON.stringify({ ...request, uncertain: true }))
    flight = Promise.resolve()
      .then(() =>
        send(request.path, { ...request.input, idempotency_key: request.key })
      )
      .then((result) => {
        storage.removeItem(name)
        pending = null
        return result
      })
      .catch((error) => {
        if (
          !request.uncertain &&
          error instanceof ApiError &&
          error.status >= 400 &&
          error.status < 500
        ) {
          storage.removeItem(name)
          pending = null
        } else {
          request.uncertain = true
          pending = request
          storage.setItem(name, JSON.stringify(request))
        }
        throw error
      })
      .finally(() => {
        flight = null
      })
    return flight
  }
  return {
    get pending() {
      return pending
    },
    submit,
    retry() {
      return pending
        ? submit(pending.path, pending.input)
        : Promise.resolve(null)
    },
  }
}
