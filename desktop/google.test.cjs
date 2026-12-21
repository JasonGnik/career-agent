const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { test } = require('node:test')
const { googleSignIn } = require('./google.cjs')

async function start(t, timeout = 5000) {
  const opened = Promise.withResolvers()
  const attempt = googleSignIn('https://auth.example', opened.resolve, timeout)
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
