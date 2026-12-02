import assert from "node:assert/strict"
import test from "node:test"
import { apiResponse } from "../../design/phase1/components/src/api/http.ts"

test("bank requests reuse the origin's proof and do not follow redirects with credentials", async (t) => {
  const values = new Map()
  t.mock.method(globalThis, "fetch", async (_url, init) => {
    const key = new Headers(init.headers).get("X-SafeFlow-Origin-Key")
    assert.match(key ?? "", /^[0-9a-f]{64}$/)
    assert.equal(key, values.get("safeflow.origin-key.v1"))
    assert.equal(init.redirect, "error")
    return Response.json({ ok: true })
  })
  const before = Object.getOwnPropertyDescriptor(globalThis, "localStorage")
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: (name) => values.get(name) ?? null,
    setItem: (name, value) => values.set(name, value),
  } })
  t.after(() => {
    if (before) Object.defineProperty(globalThis, "localStorage", before)
    else delete globalThis.localStorage
  })
  await apiResponse("/api/session/")
  const first = values.get("safeflow.origin-key.v1")
  await apiResponse("/api/accounts/")
  assert.equal(first, values.get("safeflow.origin-key.v1"))
  values.clear()
  await apiResponse("/api/session/")
  assert.notEqual(first, values.get("safeflow.origin-key.v1"))
  await assert.rejects(apiResponse("https://example.invalid/api/session/"))
  assert.equal(fetch.mock.callCount(), 3)
})
