import { paymentRoute } from '../../design/phase1/components/src/api/payment-route.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import * as form from '../../design/phase1/components/src/api/auth-form.ts'
import { api, ApiError } from '../../design/phase1/components/src/api/http.ts'

test('a failed session read asks for another read and a failed payment preserves its uncertain result', async t => {
  const methods = []
  t.mock.method(globalThis, 'fetch', async (_path, options) => {
    methods.push(options.method)
    return new Response(null, {status: 503})
  })
  await assert.rejects(api('/api/session/'), error => {
    assert.equal(error.status, 503)
    assert.doesNotMatch(error.message, /статус операции/i)
    return true
  })
  await assert.rejects(api('/api/payments/', {amount_minor: '100'}), /Уточните статус операции/)
  assert.deepEqual(methods, ['GET', 'POST'])
})

test('auth form displays how long to wait and why registration is closed', async t => {
  for (const [status, error, detail] of [
    [429, 'too_many_attempts', 'Слишком много попыток. Попробуйте снова через 18 с.'],
    [403, 'registration_unavailable', 'Самостоятельная регистрация на этом стенде закрыта.'],
  ]) {
    const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({error, detail}, {status}))
    await assert.rejects(api('/api/register/', {}), cause => cause.code === error && cause.message === detail)
    fetch.mock.restore()
  }
})

test('registration requires matching passwords, while login preserves a password verbatim', () => {
  assert.deepEqual(form.authFieldErrors('login', { username: ' demo ', password: ' pass ', confirmation: '' }), {})
  assert.deepEqual(form.authFieldErrors('register', { username: 'new-client', password: 'ComplexPass42!', confirmation: 'different' }), { confirmation: 'Пароли не совпадают.' })
  assert.deepEqual(form.authFieldErrors('login', { username: '  ', password: '', confirmation: '' }), { username: 'Введите логин.', password: 'Введите пароль.' })
})

test('logout removes identity while retaining the advertised local registration and demo entry', () => {
  assert.deepEqual(form.loggedOutSession({authenticated:true,user:{id:'47',username:'demo',roles:['client']},registration_available:true,demo_access_path:'/demo-access.json'}), {
    authenticated:false,user:null,registration_available:true,demo_access_path:'/demo-access.json'
  })
})

test('a rejected login preserves invalid_credentials separately from a generic 403 permission error', async () => {
  const original = globalThis.fetch
  try {
    globalThis.fetch = async () => new Response(JSON.stringify({error:'invalid_credentials'}), {status:403})
    await assert.rejects(api('/api/login/', {username:'demo',password:'incorrect'}), error => {
      assert.ok(error instanceof ApiError)
      assert.equal(error.status,403)
      assert.equal(error.code,'invalid_credentials')
      return true
    })
  } finally { globalThis.fetch=original }
})

test('one-click entry selects the designated combined demo account only', () => {
  const client = { username: 'pre-client' }
  const demo = { username: 'pre-demo' }
  assert.equal(form.trainingAccount([client, demo]), demo)
  assert.equal(form.trainingAccount([client]), undefined)
})

test('payment links preserve the exact id and require the corresponding workspace role', () => {
  const id = '00000000-0000-4000-8000-000000000001'
  assert.deepEqual(paymentRoute('client/history/' + id, ['client']), { page: 'client/history', id })
  assert.deepEqual(paymentRoute('analyst/payment/' + id, ['analyst']), { page: 'analyst/payment', id })
  assert.equal(paymentRoute('analyst/payment/' + id, ['client']), null)
  assert.equal(paymentRoute('client/history/other', ['client']), null)
})

test('client action links reopen the same payment without granting analyst or client rights', () => {
  const id = '00000000-0000-4000-8000-000000000001'
  assert.deepEqual(paymentRoute('client/transfer/' + id, ['client']), {page:'client/transfer', id})
  assert.equal(paymentRoute('client/transfer/' + id, ['analyst']), null)
})
