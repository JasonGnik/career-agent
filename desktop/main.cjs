const { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, shell, Tray } = require('electron')
const path = require('node:path')

if (process.env.CAREER_DESKTOP_TEST === '1') {
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(process.env.CAREER_TEST_CLOUD)) throw new Error('Expected a local test server')
  app.setPath('userData', process.env.CAREER_TEST_DIR)
}
const runtime = require('./runtime.cjs')
const { googleSignIn } = require('./google.cjs')
let window, stopping, stopped, restart
let status = []

function show() {
  if (window?.isMinimized()) window.restore()
  window?.show()
  window?.focus()
}

function makeTray(feedback) {
  const tray = new Tray(path.join(__dirname, 'icons', 'tray.png'))
  app.careerTray = tray
  tray.setToolTip('Career Agent')
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open Career Agent', click: show },
    { label: 'Report a problem…', click: feedback },
    { label: 'Quit Career Agent', click: () => app.quit() },
  ]))
  tray.on('click', show)
}

function updates() {
  const { autoUpdater } = require('electron-updater')
  if (runtime.test) {
    autoUpdater.forceDevUpdateConfig = true
    autoUpdater.autoDownload = false
    autoUpdater.setFeedURL({ provider: 'generic', url: process.env.CAREER_TEST_CLOUD })
  }
  autoUpdater.on('error', () => console.warn('Update unavailable. Will retry tomorrow.'))
  autoUpdater.on('update-downloaded', async ({ version }) => {
    const { response } = await dialog.showMessageBox({
      message: 'Career Agent ' + version + ' is ready.',
      detail: 'Restart now or install the update when you quit Career Agent.',
      buttons: ['Restart now', 'When I quit'], cancelId: 1,
    })
    if (response === 0) {
      restart = () => autoUpdater.quitAndInstall()
      app.quit()
    }
  })
  const check = () => autoUpdater.checkForUpdates().catch(() => {})
  check()
  setInterval(check, 86400000).unref()
}

function failed() {
  if (stopping) return
  dialog.showErrorBox('Career Agent', 'The local engine stopped. Reopen Career Agent to try again.')
  app.quit()
}

async function launch() {
  let restarted = false
  let engine = await runtime.start(onEngineExit)
  if (stopping) return
  window = new BrowserWindow({
    icon: path.join(__dirname, 'icons', 'app-icon-1024.png'),
    width: 1240, height: 840, minWidth: 720, minHeight: 560, backgroundColor: '#111111',
    show: false, autoHideMenuBar: true,
    webPreferences: { partition: 'career', sandbox: true, contextIsolation: true,
      nodeIntegration: false, preload: path.join(__dirname, 'preload.cjs') },
  })
  const contents = window.webContents
  const trusted = event => event.senderFrame === contents.mainFrame && new URL(contents.getURL()).origin === engine?.origin
  const google = runtime.test
    ? {
        clientId: process.env.CAREER_TEST_GOOGLE_ID,
        clientSecret: process.env.CAREER_TEST_GOOGLE_SECRET,
        tokenEndpoint: runtime.cloud + '/google/token',
      }
    : require('./package.json').googleOAuth
  let pending
  ipcMain.handle('google-sign-in', async event => {
    if (!trusted(event) || pending) return { error: 'Cannot start Google sign-in.' }
    pending = googleSignIn(runtime.cloud, url => shell.openExternal(url), google)
    const result = await pending.result
    pending = null
    return result
  })
  ipcMain.on('google-cancel', event => { if (trusted(event)) pending?.cancel() })
  ipcMain.on('google-focus', event => { if (trusted(event)) show() })
  contents.on('did-start-navigation', details => {
    if (details.isMainFrame && !details.isSameDocument) pending?.cancel()
  })
  app.once('before-quit', () => pending?.cancel())

  contents.session.webRequest.onBeforeSendHeaders((details, done) => {
    if (new URL(details.url).origin === engine?.origin) details.requestHeaders['X-Career-Desktop'] = engine.key
    done({ requestHeaders: details.requestHeaders })
  })
  contents.session.setPermissionRequestHandler((_, permission, done) => done(permission === 'clipboard-sanitized-write'))
  contents.setWindowOpenHandler(({ url }) => {
    if (new URL(url).protocol === 'https:') shell.openExternal(url)
    return { action: 'deny' }
  })
  contents.on('will-navigate', (event, url) => {
    if (new URL(url).origin !== engine?.origin) event.preventDefault()
  })
  window.on('close', event => {
    if (!stopping) {
      event.preventDefault()
      window.hide()
    }
  })
  const report = () => contents.send('browser-progress', ...status)
  contents.on('did-finish-load', report)
  let reporting = false
  ipcMain.on('report-problem', event => { if (trusted(event)) void feedback() })
  await window.loadURL(engine.origin)
  makeTray(feedback)
  show()
  updates()
  function install() {
    runtime.install((...state) => {
      status = state
      if (!stopping) report()
    })
  }
  ipcMain.on('retry-browser', event => { if (trusted(event) && status[1]) install() })
  install()

  function screen() {
    const route = new URL(contents.getURL() || 'about:blank').pathname.replace(/\/$/, '')
    return new Map([
      ['', 'Home or account'], ['/apply', 'Application review'], ['/finder', 'Finder'],
      ['/tracker', 'Tracker'], ['/interview', 'Interview'], ['/settings', 'Settings'],
      ['/costs', 'Costs'], ['/preferences', 'Preferences'], ['/finder/label', 'Job labeling'],
    ]).get(route) ?? 'Other'
  }

  async function feedback() {
    if (stopping || !engine || reporting) return
    reporting = true
    try {
      show()
      await preview(screen(), 'Engine started')
    } finally {
      reporting = false
    }
  }

  async function preview(page, event) {
    const browser = status[1] ? 'setup failed' : !status.length || status[0] ? 'setup in progress' : 'setup completed'
    const detail = [
      'Career Agent ' + app.getVersion() + ' · ' + process.platform + ' ' + process.arch,
      'Screen · ' + page, event, 'Browser ' + browser,
    ].join('\n')
    const { response } = await dialog.showMessageBox(window, {
      message: 'Copy this report to share with support?',
      detail, buttons: ['Copy report', 'Cancel'], cancelId: 1, defaultId: 1,
    })
    if (response === 0 && !stopping) {
      clipboard.writeText(detail)
      await dialog.showMessageBox(window, {
        message: 'Report copied. Nothing was sent.',
        detail: 'Paste it into a message with what happened. Find the support address under Contact in the privacy policy on the download site. Leave out passwords and personal details.',
        buttons: ['Done'],
      })
    }
  }

  async function onEngineExit(code, signal) {
    if (stopping) return
    if (!window) return failed()
    engine = null
    if (restarted) return failed()
    restarted = true
    pending?.cancel()
    try {
      const page = screen()
      await window.loadURL('about:blank')
      if (stopping) return
      engine = await runtime.start(onEngineExit)
      if (stopping) return
      await window.loadURL(engine.origin)
      if (stopping) return
      const { response } = await dialog.showMessageBox(window, {
        message: 'The local engine stopped and restarted.',
        detail: 'Check your saved work before trying again. Unsaved edits may be lost. You can review a crash report before deciding whether to share it.',
        buttons: ['Continue', 'Review report'], cancelId: 0, defaultId: 0,
      })
      if (response === 1 && !stopping) await preview(page, 'Engine restarted after exit ' + (signal ?? code))
    } catch {
      failed()
    }
  }
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', show)
  app.on('activate', show)
  app.on('before-quit', event => {
    if (stopped) return
    event.preventDefault()
    if (stopping) return
    stopping = true
    runtime.stop().then(() => {
      stopped = true
      if (restart) restart()
      else app.quit()
    })
  })
  app.whenReady().then(launch).catch(error => {
    console.error(error)
    failed()
  })
}
