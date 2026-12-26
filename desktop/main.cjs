const { app, BrowserWindow, dialog, ipcMain, Menu, shell, Tray } = require('electron')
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

function makeTray() {
  const tray = new Tray(path.join(__dirname, 'icons', 'tray.png'))
  app.careerTray = tray
  tray.setToolTip('Career Agent')
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open Career Agent', click: show },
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
  makeTray()
  const { origin, key } = await runtime.start(failed)
  if (stopping) return
  window = new BrowserWindow({
    icon: path.join(__dirname, 'icons', 'app-icon-1024.png'),
    width: 1240, height: 840, minWidth: 720, minHeight: 560, backgroundColor: '#111111',
    show: false, autoHideMenuBar: true,
    webPreferences: { partition: 'career', sandbox: true, contextIsolation: true,
      nodeIntegration: false, preload: path.join(__dirname, 'preload.cjs') },
  })
  const contents = window.webContents
  const trusted = event => event.senderFrame === contents.mainFrame && new URL(contents.getURL()).origin === origin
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
    if (new URL(details.url).origin === origin) details.requestHeaders['X-Career-Desktop'] = key
    done({ requestHeaders: details.requestHeaders })
  })
  contents.session.setPermissionRequestHandler((_, permission, done) => done(permission === 'clipboard-sanitized-write'))
  contents.setWindowOpenHandler(({ url }) => {
    if (new URL(url).protocol === 'https:') shell.openExternal(url)
    return { action: 'deny' }
  })
  contents.on('will-navigate', (event, url) => {
    if (new URL(url).origin !== origin) event.preventDefault()
  })
  window.on('close', event => {
    if (!stopping) {
      event.preventDefault()
      window.hide()
    }
  })
  const report = () => contents.send('browser-progress', ...status)
  contents.on('did-finish-load', report)
  await window.loadURL(origin)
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
