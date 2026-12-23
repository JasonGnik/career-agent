const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { test } = require('node:test')
const { googleSignIn } = require('./google.cjs')

async function start(t, timeout = 5000) {
  const opened = Promise.withResolvers()
  const attempt = googleSignIn('https://auth.example', opened.resolve, { timeout })
  t.after(attempt.cancel)
  const url = new URL(await opened.promise)
  assert.equal(url.origin + url.pathname, 'https://auth.example/auth/v1/authorize')
  assert.equal(url.searchParams.get('provider'), 'google')
  assert.equal(url.searchParams.get('code_challenge_method'), 's256')
  assert(!url.searchParams.has('scopes'))
  const callback = new URL(url.searchParams.get('redirect_to'))
  assert.equal(callback.hostname, '127.0.0.1')
  return { ...attempt, url, callback }
}

test('only the original redirect can complete sign-in, once, with a matching PKCE verifier', async t => {
  const { callback, result, url } = await start(t)
  const forged = new URL('/google/forged?code=fake', callback)
  assert.equal((await fetch(forged)).status, 404)
  assert.equal((await fetch(callback + '?code=ignored', { method: 'POST' })).status, 404)
  assert.equal((await fetch(callback + '?code=a&code=b')).status, 400)
  const response = await fetch(callback + '?code=original')
  assert.match(await response.text(), /Return to Career Agent/)
  const { auth_code, code_verifier } = await result
  assert.equal(auth_code, 'original')
  assert.match(code_verifier, /^[A-Za-z0-9_-]{43,128}$/)
  assert(!url.href.includes(code_verifier))
  assert.equal(url.searchParams.get('code_challenge'), createHash('sha256').update(code_verifier).digest('base64url'))
  await assert.rejects(fetch(callback + '?code=replay'))
  const next = await start(t)
  assert.notEqual(next.url.searchParams.get('code_challenge'), url.searchParams.get('code_challenge'))
  assert.equal((await fetch(next.callback.origin + callback.pathname + '?code=replay')).status, 404)
})

test('a denial surfaces the provider message and never returns credentials', async t => {
  const { callback, result } = await start(t)
  const response = await fetch(callback + '?error=access_denied&error_description=Testing+only')
  assert.doesNotMatch(await response.text(), /Testing only/)
  const denied = await result
  assert.match(denied.error, /Testing only/)
  assert(!denied.auth_code && !denied.code_verifier)
})

test('cancel and timeout both retire the listener', async t => {
  const first = await start(t)
  first.cancel()
  assert.match((await first.result).error, /cancel/)
  await assert.rejects(fetch(first.callback + '?code=late'))
  const second = await start(t, 100)
  assert.match((await second.result).error, /timed out/)
  await assert.rejects(fetch(second.callback + '?code=late'))
})

test('a browser that cannot open fails immediately', async () => {
  const attempt = googleSignIn('https://auth.example', async () => { throw new Error('Unavailable') })
  assert.match((await attempt.result).error, /browser/)
})

async function direct(t, exchange, clientSecret) {
  const request = fetch
  t.mock.method(globalThis, 'fetch', (url, options) => {
    assert.equal(url, 'https://oauth2.googleapis.com/token')
    return exchange(options)
  })
  const opened = Promise.withResolvers()
  const attempt = googleSignIn('https://auth.example', opened.resolve, { timeout: 5000, clientId: 'desktop-client', clientSecret })
  t.after(attempt.cancel)
  const url = new URL(await opened.promise)
  assert.equal(url.origin + url.pathname, 'https://accounts.google.com/o/oauth2/v2/auth')
  const params = url.searchParams
  assert.equal(params.get('client_id'), 'desktop-client')
  assert.equal(params.get('response_type'), 'code')
  assert.equal(params.get('scope'), 'openid email profile')
  assert.equal(params.get('code_challenge_method'), 'S256')
  assert.match(params.get('state'), /^[\w-]{43}$/)
  assert.match(params.get('nonce'), /^[a-f0-9]{64}$/)
  const redirect = params.get('redirect_uri')
  assert.match(redirect, /^http:\/\/127\.0\.0\.1:\d+\/$/)
  const callback = query => request(redirect + '?' + query)
  return { ...attempt, params, callback, state: 'state=' + params.get('state') }
}

test('Google only receives the PKCE challenge and hashed nonce before a valid callback', async t => {
  const requests = []
  const { params, callback, result, state } = await direct(t, options => {
    requests.push(options)
    return Response.json({ id_token: 'identity', access_token: 'unused', refresh_token: 'unused' })
  })
  for (const query of ['code=fake', 'state=wrong&error=denied', state + '&' + state + '&code=fake', state + '&code=a&code=b']) {
    assert.equal((await callback(query)).status, 400)
  }
  assert.equal(requests.length, 0)
  assert.match(await (await callback(state + '&code=one%2Buse')).text(), /Return to Career Agent/)
  const credentials = await result
  assert.match(credentials.nonce, /^[\w-]{43}$/)
  assert.deepEqual(credentials, { id_token: 'identity', nonce: credentials.nonce })
  assert.equal(createHash('sha256').update(credentials.nonce).digest('hex'), params.get('nonce'))
  assert.equal(requests.length, 1)
  const [{ method, body, redirect }] = requests
  assert.equal(method, 'POST')
  assert.equal(redirect, 'error')
  const verifier = body.get('code_verifier')
  assert.deepEqual(Object.fromEntries(body), {
    code: 'one+use', client_id: 'desktop-client', code_verifier: verifier,
    redirect_uri: params.get('redirect_uri'), grant_type: 'authorization_code',
  })
  assert.equal(createHash('sha256').update(verifier).digest('base64url'), params.get('code_challenge'))
  assert(!params.toString().includes(verifier) && !params.toString().includes(credentials.nonce))
  await assert.rejects(callback(state + '&code=replay'))
})

test('cancel aborts an in-flight Google exchange and retires the callback', async t => {
  const pending = Promise.withResolvers()
  const { callback, cancel, result, state } = await direct(t, ({ signal }) => {
    pending.resolve(signal)
    return new Promise((_, reject) => signal.addEventListener('abort', reject))
  })
  await callback(state + '&code=original')
  const signal = await pending.promise
  await assert.rejects(callback(state + '&code=replay'))
  cancel()
  assert(signal.aborted)
  assert.match((await result).error, /canceled/)
})

test('failed Google exchanges never expose provider responses', async t => {
  const { callback, result, state } = await direct(t, () => Response.json({ error: 'sensitive' }, { status: 400 }))
  await callback(state + '&code=expired')
  assert.deepEqual(await result, { error: 'Could not complete Google sign-in. Try again.' })
})

test('an optional Desktop credential goes only to the token endpoint', async t => {
  let form
  const { params, callback, state, result } = await direct(t, ({ body }) => {
    form = body
    return Response.json({ id_token: 'identity' })
  }, 'desktop-fixture')
  assert(!params.has('client_secret'))
  await callback(state + '&code=original')
  assert.equal((await result).id_token, 'identity')
  assert.equal(form.get('client_secret'), 'desktop-fixture')
})
