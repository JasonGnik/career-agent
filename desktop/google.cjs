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

function googleSignIn(cloud, openExternal, timeout = 120000) {
  const path = '/google/' + randomBytes(32).toString('base64url')
  const verifier = randomBytes(32).toString('base64url')
  const { promise, resolve } = Promise.withResolvers()
  const server = createServer((req, res) => {
    const [target, query] = req.url.split('?', 2)
    if (!server.listening || req.method !== 'GET' || target !== path ||
        req.headers.host !== '127.0.0.1:' + server.address().port) {
      return res.writeHead(404).end()
    }
    const params = new URLSearchParams(query)
    const codes = params.getAll('code')
    const error = params.get('error') || params.get('error_code')
    if (error) {
      const message = params.get('error_description') || error
      finish({ error: 'Google sign-in failed. ' + message.slice(0, 500) })
    } else if (codes.length === 1 && codes[0]) {
      finish({ auth_code: codes[0], code_verifier: verifier })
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
    server.close()
    resolve(result)
  }

  server.setTimeout(5000)
  server.on('error', () => finish({ error: 'Could not start Google sign-in. Try again.' }))
  server.listen(0, '127.0.0.1', async () => {
    const url = new URL('/auth/v1/authorize', cloud)
    url.search = new URLSearchParams({
      provider: 'google',
      redirect_to: 'http://127.0.0.1:' + server.address().port + path,
      code_challenge: createHash('sha256').update(verifier).digest('base64url'),
      code_challenge_method: 's256',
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
