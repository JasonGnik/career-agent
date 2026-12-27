const { _electron } = require('playwright')
const { FuseV1Options, getCurrentFuseWire } = require('@electron/fuses')
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const http = require('node:http')
const os = require('node:os')
const path = require('node:path')
const { once } = require('node:events')
const { setTimeout: delay } = require('node:timers/promises')

const executablePath = path.resolve(process.argv[2])
const user = { id: '12345678-1234-1234-1234-123456789abc', email: 'demo@example.invalid' }
const password = 'local test password'
const phrase = require('node:crypto').randomBytes(24).toString('hex')
let manifest, backup, challenge, hashedNonce, provider, updateChecks = 0

const cloud = http.createServer(async (req, res) => {
  const url = req.url.split('?')[0]
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  const data = Buffer.concat(chunks)
  const json = value => res.end(JSON.stringify(value))
  if (url.endsWith('.yml')) {
    updateChecks++
    return res.end('version: 0.0.1\npath: unused.zip\nsha512: unused\n')
  }
  if (url === '/auth/v1/authorize') {
    const params = new URL(req.url, 'http://localhost').searchParams
    assert.equal(params.get('provider'), 'google')
    assert.equal(params.get('code_challenge_method'), 's256')
    assert(!params.has('scopes') && !params.has('scope'))
    challenge = params.get('code_challenge')
    const redirect = new URL(params.get('redirect_to'))
    assert.equal(redirect.hostname, '127.0.0.1')
    redirect.searchParams.set('code', 'one-use')
    return res.writeHead(302, { Location: redirect.href }).end()
  }
  if (url === '/google/token') {
    const form = new URLSearchParams(data.toString())
    assert.equal(form.get('client_id'), 'offline-desktop')
    assert(form.get('client_secret') === 'offline-fixture')
    assert.equal(form.get('code'), 'google-code')
    assert.equal(createHash('sha256').update(form.get('code_verifier')).digest('base64url'), challenge)
    return json({ id_token: 'offline-identity' })
  }
  assert.equal(req.headers.apikey, 'offline')
  if (req.url === '/auth/v1/token?grant_type=id_token') {
    const { provider: issuer, id_token, nonce } = JSON.parse(data)
    assert.equal(issuer, 'google')
    assert.equal(id_token, 'offline-identity')
    assert.equal(createHash('sha256').update(nonce).digest('hex'), hashedNonce)
    provider = 'google'
    return json({ access_token: 'offline', refresh_token: 'offline', expires_in: 3600 })
  }
  if (url === '/auth/v1/logout') return json({})
  if (url === '/auth/v1/signup' || req.url === '/auth/v1/token?grant_type=password') {
    provider = 'email'
    assert.deepEqual(JSON.parse(data), { email: user.email, password })
    return json({ access_token: 'offline', refresh_token: 'offline', expires_in: 3600 })
  }
  if (req.url === '/auth/v1/token?grant_type=pkce') {
    const { auth_code, code_verifier } = JSON.parse(data)
    assert.equal(auth_code, 'one-use')
    assert.equal(createHash('sha256').update(code_verifier).digest('base64url'), challenge)
    challenge = undefined
    provider = 'google'
    return json({ access_token: 'offline', refresh_token: 'offline', expires_in: 3600 })
  }
  assert.equal(req.headers.authorization, 'Bearer offline')
  if (url === '/auth/v1/user') return json({ ...user, app_metadata: { provider }, identities: [{ provider }] })
  if (url === '/rest/v1/profile_snapshots') {
    if (req.method === 'POST' || req.method === 'PATCH') manifest = JSON.parse(data)
    return json(manifest ? [manifest] : [])
  }
  if (url.startsWith('/storage/v1/object/')) {
    if (req.method === 'POST') backup = data
    return req.method === 'GET' ? res.end(backup) : json({})
  }
  res.writeHead(404).end()
})

function processes(pid) {
  const [command, args] = process.platform === 'win32'
    ? ['powershell.exe', ['-NoProfile', '-Command',
      'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId) $($_.ParentProcessId) $([int64]($_.WorkingSetSize/1KB))" }']]
    : ['ps', ['-A', '-o', 'pid=,ppid=,rss=']]
  const rows = execFileSync(command, args, { encoding: 'utf8', timeout: 15000 })
    .trim().split('\n').map(line => line.trim().split(/\s+/).map(Number))
  const ids = new Set([pid])
  let before
  do {
    before = ids.size
    for (const [id, parent] of rows) if (ids.has(parent)) ids.add(id)
  } while (ids.size > before)
  return rows.filter(([id]) => ids.has(id))
}

async function launch(mode) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'Career Agent test '))
  const legacy = path.join(dir, 'legacy', 'example')
  const env = { ...process.env, CAREER_DESKTOP_TEST: '1', CAREER_TEST_DIR: dir,
    CAREER_TEST_GOOGLE_ID: 'offline-desktop',
    CAREER_TEST_GOOGLE_SECRET: mode === 'restore' ? 'offline-fixture' : '',
    CAREER_TEST_CLOUD: 'http://127.0.0.1:' + cloud.address().port,
    PATH: process.platform === 'win32' ? path.join(process.env.SystemRoot, 'System32') : dir }
  delete env.CAREER_ALLOW_SUBMIT
  if (mode === 'migrate') {
    const python = path.join(path.dirname(executablePath), process.platform === 'darwin' ? '../Resources' : 'resources',
      'python', process.platform === 'win32' ? 'python.exe' : 'bin/python3.12')
    execFileSync(python, ['-I', '-B', '-c', `
import sys
from pathlib import Path
from career_agent.accounts import verify
from career_agent.store import Store
root = Path(sys.argv[1])
verify(root, sys.argv[2], True)
store = Store(root / 'data')
if len(sys.argv) > 3:
    from career_agent.profile_facts import import_document
    from career_agent.finder.options import Selections
    from career_agent.finder.queue import stored_settings
    scope = 'local-candidate'
    import_document(store, scope, b'Taylor Example\\nQA Engineer\\nExperience\\nQA Engineer at Example Company\\nJanuary 2020 - Present\\n- Used Python and SQL to test software.\\nSkills\\nPython, SQL', 'fixture.txt', 'resume')
    criteria = Selections(custom_roles=['QA Engineer'], cities=['Chicago, IL'], target_count=5)
    store.put(scope, 'settings', 'finder_criteria', stored_settings(criteria))
(root / 'data/letter-template.md').write_text('Synthetic letter')
(root / 'data/provider.json').write_text('{}')
`, legacy, password, ...(process.argv.includes('--search') ? ['search'] : [])],
      { env: { ...env, CAREER_ISOLATED_PROFILE: '1', CAREER_DATA_DIR: path.join(legacy, 'data') }, timeout: 30000 })
  }
  const before = updateChecks
  const started = performance.now()
  const electron = await _electron.launch({ executablePath, env, timeout: 45000 })
  const pid = electron.process().pid
  let descendants = []
  let page
  try {
    page = await electron.firstWindow({ timeout: 45000 })
    page.setDefaultTimeout(20000)
    const field = name => page.getByLabel(name, { exact: true })
    const button = name => page.getByRole('button', { name, exact: true })
    await page.waitForSelector('.account-form button.primary-button:enabled')
    assert.equal(await page.locator('h1').innerText(), 'Create account')
    const usableMs = Math.round(performance.now() - started)
    const origin = new URL(page.url()).origin
    assert.equal((await fetch(origin + '/api/health')).status, 403)
    const health = () => page.evaluate(async () => (await (await fetch('/api/health')).json()).status)
    assert.equal(await health(), 'ok')
    await delay(4000)
    assert.equal(await page.getByText(/Browser download interrupted|Browser unavailable/).count(), 0)
    const idle = processes(pid)
    console.log(JSON.stringify({ mode, usableMs, idleTreeKiB: idle.length ? idle.reduce((s, row) => s + row[2], 0) : null, updateChecks }))
    assert(updateChecks > before)
    if (mode === 'smoke' || mode === 'email') {
      await page.evaluate(() => history.replaceState({}, '', '/?private=exclude-this#exclude-this'))
      await electron.evaluate(({ dialog }) => {
        const original = dialog.showMessageBox
        global.preview = new Promise(resolve => {
          dialog.showMessageBox = async (_, options) => {
            dialog.showMessageBox = original
            resolve(options)
            return { response: options.cancelId }
          }
        })
      })
      await button('Report a problem').click()
      const preview = await electron.evaluate(() => global.preview)
      assert.equal(preview.buttons[preview.cancelId], 'Cancel')
      assert.match(preview.detail, /Screen · Home or account/)
      assert.doesNotMatch(preview.detail, /exclude-this|127\.0\.0\.1/)
    }
    if (mode === 'email') {
      const settings = page.getByRole('link', { name: 'Settings' })
      for (const action of ['Create account', 'Sign in']) {
        await field('Email').fill(user.email)
        await field('Password').fill(password)
        await button(action).click()
        await settings.waitFor()
        await button(user.email + ' · Sign out').click()
        await page.getByRole('heading', { name: 'Sign in' }).waitFor()
      }
      console.log('New account opened immediately. Signed out, signed in by password and signed out again.')
    } else if (mode !== 'smoke') {
      if (mode === 'restore') await button('Sign in').click()
      async function startGoogle() {
        await electron.evaluate(({ shell }) => {
          const { promise, resolve } = Promise.withResolvers()
          global.opened = promise
          shell.openExternal = async url => resolve(url)
        })
        await button('Continue with Google').click()
        return electron.evaluate(() => global.opened)
      }
      await startGoogle()
      await button('Cancel').click()
      await page.getByText(/Google sign-in canceled/).waitFor()
      const url = await startGoogle()
      await electron.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].hide())
      let target = new URL(url)
      if (mode === 'restore') {
        assert.equal(target.origin + target.pathname, 'https://accounts.google.com/o/oauth2/v2/auth')
        const params = target.searchParams
        assert.equal(params.get('client_id'), env.CAREER_TEST_GOOGLE_ID)
        challenge = params.get('code_challenge')
        hashedNonce = params.get('nonce')
        target = new URL(params.get('redirect_uri'))
        assert.equal(target.hostname, '127.0.0.1')
        target.search = new URLSearchParams({ code: 'google-code', state: params.get('state') })
      } else {
        assert.equal(target.origin, env.CAREER_TEST_CLOUD)
      }
      const callback = await fetch(target)
      assert.match(await callback.text(), /Return to Career Agent/)
      await button(user.email + ' · Sign out').waitFor()
      await page.waitForFunction(() => document.visibilityState === 'visible' && document.hasFocus())
      assert(await electron.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isFocused()))
      console.log('Google canceled, retried, exchanged PKCE and focused the app.')
      if (mode === 'migrate') {
        await field('Local password').fill(password)
        await button('Copy account').click()
      }
      if (mode === 'restore') {
        await field('Backup passphrase').fill(phrase)
        await button('Restore profile').click()
      }
      await page.getByRole('link', { name: 'Settings' }).click()
      const local = path.join(dir, 'accounts', user.id, 'data')
      assert.equal(fs.readFileSync(path.join(local, 'letter-template.md'), 'utf8'), 'Synthetic letter')
      assert.equal(fs.existsSync(path.join(local, 'provider.json')), mode === 'migrate')
      if (mode === 'migrate') {
        assert.equal(fs.readFileSync(path.join(legacy, 'data/letter-template.md'), 'utf8'), 'Synthetic letter')
        await page.getByRole('link', { name: 'Advanced', exact: true }).click()
        await button('Report a problem').waitFor()
        await field('Backup passphrase').fill(phrase)
        await field('Repeat passphrase').fill(phrase)
        page.once('dialog', dialog => dialog.accept())
        await button('Back up now').click()
        await page.getByText('Profile backed up.').waitFor()
        assert(backup.length > 0 && manifest.user_id === user.id && manifest.counts.encrypted)
        if (process.argv.includes('--search')) {
          await page.getByRole('link', { name: 'Find jobs', exact: true }).click()
          const accepted = page.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/api/finder/runs'))
          const clicked = performance.now()
          await button('Find jobs').click()
          const response = await accepted
          assert.equal(response.status(), 202)
          console.log('Finder accepted', (await response.json()).status, 'from click ms', Math.round(performance.now() - clicked), 'from launch ms', Math.round(performance.now() - started))
        }
        console.log('Original intact, migrated locally, backed up', backup.length, 'bytes')
      } else console.log('Restored on a new install without private settings')
    }
    const items = await electron.evaluate(({ Menu }) =>
      Menu.getApplicationMenu().items.flatMap(group => group.submenu?.items.map(item => item.label) || []))
    for (const label of ['Review', 'Settings…', 'Quit on Close', 'Check for Updates…']) assert(items.includes(label))
    if (process.platform !== 'linux') assert(items.includes('Open at Login'))
    const notices = await electron.evaluate(({ BrowserWindow, dialog }) => {
      const messages = []
      const original = dialog.showMessageBox
      dialog.showMessageBox = async options => { messages.push(options.message); return { response: 0 } }
      const window = BrowserWindow.getAllWindows()[0]
      window.close()
      window.show()
      window.close()
      dialog.showMessageBox = original
      return messages
    })
    assert.deepEqual(notices, ['Career Agent is still running'])
    assert(await electron.evaluate(({ app, BrowserWindow }) =>
      !app.careerTray.isDestroyed() && !BrowserWindow.getAllWindows()[0].isVisible()))
    assert.equal(await health(), 'ok')
    await electron.evaluate(({ app }) => { app.careerTray.emit('click') })
    assert(await electron.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isVisible()))
    descendants = processes(pid)
  } catch (error) {
    console.error(await page?.locator('body').innerText({ timeout: 2000 }).catch(() => 'Page unavailable'))
    throw error
  } finally {
    await electron.close()
  }
  await delay(500)
  for (const [id] of descendants) assert.throws(() => process.kill(id, 0), { code: 'ESRCH' })
  console.log('Tray reopened window. Quit stopped app and', descendants.length - 1, 'tracked child processes.')
}

async function main() {
  const wire = await getCurrentFuseWire(executablePath)
  const fuse = name => String.fromCharCode(wire[FuseV1Options[name]])
  assert.equal(fuse('RunAsNode'), '1')
  assert.equal(fuse('EnableNodeCliInspectArguments'), '1')
  assert.equal(fuse('OnlyLoadAppFromAsar'), '1')
  assert.equal(fuse('EnableCookieEncryption'), '1')
  assert.equal(fuse('EnableNodeOptionsEnvironmentVariable'), '0')
  assert.equal(fuse('GrantFileProtocolExtraPrivileges'), '0')
  if (['win32', 'darwin'].includes(process.platform)) assert.equal(fuse('EnableEmbeddedAsarIntegrityValidation'), '1')

  cloud.listen(0, '127.0.0.1')
  await once(cloud, 'listening')
  try {
    if (!process.argv.includes('--quick')) {
      execFileSync(process.execPath, ['--test', path.join(__dirname, 'google.test.cjs')], { stdio: 'inherit', timeout: 15000 })
      await launch('email')
      manifest = backup = undefined
      await launch('migrate')
      await launch('restore')
    } else await launch('smoke')
  } finally { cloud.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
