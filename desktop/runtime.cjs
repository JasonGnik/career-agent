const { app } = require('electron')
const { spawn, execFile } = require('node:child_process')
const path = require('node:path')
const { once } = require('node:events')
const { createInterface } = require('node:readline')

const windows = process.platform === 'win32'
const root = process.resourcesPath
const python = path.join(root, 'python', windows ? 'python.exe' : 'bin/python3.12')
const children = new Set()
const test = process.env.CAREER_DESKTOP_TEST === '1'
const data = app.getPath('userData')
const cloud = test ? process.env.CAREER_TEST_CLOUD : 'https://hffmdrxxfwjfkbtdnrkx.supabase.co'

function run(module, ...args) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    !/^(CAREER_|PYTHON|SUPABASE_|PLAYWRIGHT_|ELECTRON_|NODE_|ANTHROPIC_|OPENAI_|GEMINI_|COMPOSIO_)/i.test(name)))
  Object.assign(env, {
    CAREER_DESKTOP: '1', CAREER_ISOLATED_PROFILE: '1',
    CAREER_ACCOUNTS_DIR: path.join(data, 'accounts'),
    PLAYWRIGHT_NODEJS_PATH: process.execPath, ELECTRON_RUN_AS_NODE: '1',
    PLAYWRIGHT_BROWSERS_PATH: path.join(data, 'browsers'),
    PYTHONDONTWRITEBYTECODE: '1', PYTHONUTF8: '1',
    SUPABASE_URL: cloud,
    SUPABASE_PUBLISHABLE_KEY: 'sb_publishable_nhfURwsQNFPWzEykROFv5A_mRF4IAe9',
  })
  if (!test && module === 'career_agent.desktop') {
    const { clientId, clientSecret } = require('./package.json').googleOAuth
    if (clientId && clientSecret) {
      env.CAREER_GOOGLE_DESKTOP_ID = clientId
      env.CAREER_GOOGLE_DESKTOP_SECRET = clientSecret
    }
  }
  if (test) Object.assign(env, {
    CAREER_DESKTOP_TEST: '1', CAREER_LEGACY_ACCOUNTS_DIR: path.join(data, 'legacy'),
    SUPABASE_PUBLISHABLE_KEY: 'offline',
  })
  const child = spawn(python, ['-I', '-B', '-X', 'utf8', '-m', module, ...args], {
    cwd: data, env, windowsHide: true, detached: !windows, stdio: ['pipe', 'pipe', 'inherit'],
  })
  children.add(child)
  child.once('close', () => children.delete(child))
  return child
}

async function start(onExit) {
  const engine = run('career_agent.desktop', path.join(root, 'web'))
  engine.once('exit', onExit)
  const lines = createInterface({ input: engine.stdout })
  const signal = AbortSignal.timeout(60000)
  const [ready] = await Promise.race([
    once(lines, 'line', { signal }),
    once(engine, 'exit', { signal }).then(() => { throw new Error('Engine stopped') }),
  ])
  lines.close()
  engine.stdout.resume()
  return JSON.parse(ready)
}

function install(progress) {
  const child = run('playwright', 'install', 'chromium', ...(test && !process.env.CAREER_TEST_DOWNLOAD ? ['--dry-run'] : []))
  progress('Preparing the browser for employer forms…')
  child.stdout.on('data', chunk => {
    const percent = String(chunk).match(/(\d+)%/)
    if (percent) progress('Downloading browser components · ' + percent[0])
  })
  child.on('error', () => progress('Browser unavailable', true))
  child.once('close', code => progress(code ? 'Browser download interrupted' : '', Boolean(code)))
}

function killTree(child) {
  if (!child.pid) return
  if (windows) {
    execFile(path.join(process.env.SystemRoot, 'System32', 'taskkill.exe'),
      ['/pid', String(child.pid), '/t', '/f'], { windowsHide: true, timeout: 2000 })
  } else {
    try { process.kill(-child.pid, 'SIGKILL') }
    catch (error) { if (error.code !== 'ESRCH') throw error }
  }
}

async function stop() {
  await Promise.all([...children].map(async child => {
    const closed = once(child, 'close', { signal: AbortSignal.timeout(10000) })
    const force = setTimeout(() => {
      try { killTree(child) }
      catch { console.warn('Unable to stop a child process.') }
    }, 8000)
    try {
      child.stdin.end()
      await closed
    } catch {
      console.warn('A child process failed during shutdown.')
    } finally {
      clearTimeout(force)
    }
  }))
}

module.exports = { start, install, stop, test, cloud }
