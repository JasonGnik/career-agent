const { createHash, randomBytes } = require('node:crypto')
const { createServer } = require('node:http')

const page = `<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Career Agent</title>
<style>
body { background: #111; color: white; text-align: center; margin: 30vh auto; font: 16px system-ui }
h1 { font-size: 24px }
</style>
<h1>Return to Career Agent</h1>
<p>You can close this tab.</p>
<script>
  const params = new URLSearchParams(location.hash.slice(1))
  const error = params.get('error') || params.get('error_code')
  if (!location.search && error) {
    const error_description = params.get('error_description') || ''
    location.replace('?' + new URLSearchParams({ error, error_description }))
  } else {
    history.replaceState(null, '', '/')
  }
</script>`

function googleSignIn(cloud, openExternal, {
  timeout = 120000, clientId = '', clientSecret, tokenEndpoint = 'https://oauth2.googleapis.com/token',
} = {}) {
  const state = randomBytes(32).toString('base64url')
  const path = clientId ? '/' : '/google/' + state
  const verifier = randomBytes(32).toString('base64url')
  const nonce = randomBytes(32).toString('base64url')
  const controller = new AbortController()
  const { promise, resolve } = Promise.withResolvers()
  let redirect
  const server = createServer((req, res) => {
    const [target, query] = req.url.split('?', 2)
    if (!server.listening || req.method !== 'GET' || target !== path ||
        req.headers.host !== '127.0.0.1:' + server.address().port) {
      return res.writeHead(404).end()
    }
    const params = new URLSearchParams(query)
    if (clientId && (params.getAll('state').length !== 1 || params.get('state') !== state)) {
      return res.writeHead(400).end()
    }
    const codes = params.getAll('code')
    const error = params.get('error') || params.get('error_code')
    if (error) {
      const message = params.get('error_description') || error
      finish({ error: 'Google sign-in failed. ' + message.slice(0, 500) })
    } else if (codes.length === 1 && codes[0]) {
      if (clientId) {
        server.close()
        exchange(codes[0])
      } else {
        finish({ auth_code: codes[0], code_verifier: verifier })
      }
    } else if (query) {
      return res.writeHead(400).end()
    }
    res.writeHead(200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Referrer-Policy': 'no-referrer',
      'Content-Security-Policy': "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'",
      Connection: 'close',
    }).end(page)
  })

  const timer = setTimeout(() => finish({ error: 'Google sign-in timed out. Try again.' }), timeout)
  function finish(result) {
    clearTimeout(timer)
    controller.abort()
    if (server.listening) server.close()
    resolve(result)
  }

  async function exchange(code) {
    try {
      const response = await fetch(tokenEndpoint, {
        method: 'POST', redirect: 'error', signal: controller.signal,
        body: new URLSearchParams({
          client_id: clientId, code, code_verifier: verifier,
          ...(clientSecret && { client_secret: clientSecret }),
          grant_type: 'authorization_code', redirect_uri: redirect,
        }),
      })
      const { id_token, error_description } = await response.json()
      if (!clientSecret && error_description === 'client_secret is missing.') {
        return finish({ error: 'Google requires a Desktop client secret. Contact the app owner.' })
      }
      if (response.ok && typeof id_token === 'string' && id_token) return finish({ id_token, nonce })
    } catch {}
    finish({ error: 'Could not complete Google sign-in. Try again.' })
  }

  server.setTimeout(5000)
  server.on('error', () => finish({ error: 'Could not start Google sign-in. Try again.' }))
  server.listen(0, '127.0.0.1', async () => {
    if (controller.signal.aborted) return server.close()
    redirect = 'http://127.0.0.1:' + server.address().port + path
    const challenge = createHash('sha256').update(verifier).digest('base64url')
    const url = clientId ? new URL('https://accounts.google.com/o/oauth2/v2/auth') : new URL('/auth/v1/authorize', cloud)
    url.search = new URLSearchParams(clientId ? {
      client_id: clientId, redirect_uri: redirect, response_type: 'code', scope: 'openid email profile',
      state, nonce: createHash('sha256').update(nonce).digest('hex'),
      code_challenge: challenge, code_challenge_method: 'S256',
    } : {
      provider: 'google', redirect_to: redirect, code_challenge: challenge, code_challenge_method: 's256',
    })
    try {
      await openExternal(url.href)
    } catch {
      finish({ error: 'Could not open your browser. Try again.' })
    }
  })
  return { result: promise, cancel: () => finish({ error: 'Google sign-in canceled.' }) }
}

module.exports = { googleSignIn }
