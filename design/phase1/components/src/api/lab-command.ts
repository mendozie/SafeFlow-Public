import { ApiError } from "./http.ts"

export type LabRunInput = {
  n: number
  seed: number
  fraud_ratio: string
  duration_days: number
  clients: number
  pace_per_second: number
  mode: string
  artifact_id: string | null
}
export type LabRunBody = LabRunInput & { idempotency_key: string }
export type PendingLabRun = { body: LabRunBody; uncertain: boolean }
export type LabCommandStorage = {
  get(): PendingLabRun | null
  set(value: PendingLabRun | null): void
}
export function createLabRunCommand<T>(
  send: (body: LabRunBody) => Promise<T>,
  storage: LabCommandStorage,
  key: () => string = () => crypto.randomUUID()
) {
  let pending = storage.get()
  if (pending) pending.uncertain = true
  let inFlight: Promise<T> | null = null
  return {
    get pending() {
      return pending
    },
    submit(input: LabRunInput): Promise<T> {
      if (inFlight) return inFlight
      if (
        pending &&
        Object.keys(input).some(
          (name) =>
            name !== "idempotency_key" &&
            input[name as keyof LabRunInput] !==
              pending!.body[name as keyof LabRunInput]
        )
      )
        return Promise.reject(
          new Error("Сначала уточните результат предыдущего запуска.")
        )
      pending ??= {
        body: { ...input, idempotency_key: key() },
        uncertain: false,
      }
      const request = pending
      // Persist conservatively before dispatch: a reload may happen before the
      // response arrives, after the server has already committed the run.
      try {
        storage.set({ ...request, uncertain: true })
      } catch (error) {
        return Promise.reject(error)
      }
      inFlight = Promise.resolve()
        .then(() => send({ ...request.body }))
        .then((result) => {
          pending = null
          storage.set(null)
          return result
        })
        .catch((error) => {
          if (
            !request.uncertain &&
            error instanceof ApiError &&
            error.status >= 400 &&
            error.status < 500
          ) {
            pending = null
            storage.set(null)
          } else {
            request.uncertain = true
            pending = request
            storage.set(request)
          }
          throw error
        })
        .finally(() => {
          inFlight = null
        })
      return inFlight
    },
  }
}

export function labCommandStorage(
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">,
  userId: string
): LabCommandStorage {
  const key = `safeflow.lab.pending:${userId}`
  return {
    get: () =>
      JSON.parse(storage.getItem(key) ?? "null") as PendingLabRun | null,
    set: (value) => {
      if (value) storage.setItem(key, JSON.stringify(value))
      else storage.removeItem(key)
    },
  }
}
