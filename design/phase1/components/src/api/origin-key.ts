const storageKey = "safeflow.origin-key.v1"
let temporaryKey: string | undefined

function newKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")
}

async function originKey(): Promise<string> {
  const read = () => {
    const value = localStorage.getItem(storageKey)
    return value && /^[a-f0-9]{64}$/.test(value) ? value : null
  }
  try {
    const existing = read()
    if (existing) return existing
    const initialize = () => {
      const current = read()
      if (current) return current
      const value = newKey()
      localStorage.setItem(storageKey, value)
      return value
    }
    // Two tabs may open a fresh origin at the same time.
    return globalThis.navigator?.locks
      ? await navigator.locks.request(storageKey, initialize)
      : initialize()
  } catch {
    // When browser storage is disabled the proof lives only in this page.
    return (temporaryKey ??= newKey())
  }
}

export async function bankFetch(path: string, init: RequestInit = {}) {
  const origin = globalThis.location?.origin ?? "http://localhost"
  const url = new URL(path, origin)
  if (!path.startsWith("/api/") || url.origin !== origin || !url.pathname.startsWith("/api/")) {
    throw new Error("Недопустимый адрес банковского API.")
  }
  const headers = new Headers(init.headers)
  headers.set("X-SafeFlow-Origin-Key", await originKey())
  return fetch(path, { ...init, headers, credentials: "same-origin", redirect: "error" })
}
