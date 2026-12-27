const { app, Menu, Notification, screen } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const file = path.join(app.getPath('userData'), 'desktop.json')
let settings
try { settings = JSON.parse(fs.readFileSync(file, 'utf8')) } catch {}
if (!settings || typeof settings !== 'object' || Array.isArray(settings)) settings = {}

function save(changes) {
  Object.assign(settings, changes)
  try {
    fs.writeFileSync(file + '.tmp', JSON.stringify(settings), { mode: 0o600 })
    fs.renameSync(file + '.tmp', file)
  } catch { console.warn('Could not save desktop preferences.') }
}

function windowBounds() {
  const b = settings.bounds
  if (!b || ![b.x, b.y, b.width, b.height].every(Number.isSafeInteger) || b.width < 720 || b.height < 560)
    return { width: 1240, height: 840 }
  const area = screen.getDisplayMatching(b).workArea
  const width = Math.min(b.width, area.width)
  const height = Math.min(b.height, area.height)
  return {
    width, height,
    x: Math.max(area.x, Math.min(b.x, area.x + area.width - width)),
    y: Math.max(area.y, Math.min(b.y, area.y + area.height - height)),
  }
}

function menu(window, navigate, check) {
  const mac = process.platform === 'darwin'
  const destinations = [
    ['Today', '/'], ['Review', '/apply'], ['Find jobs', '/finder?view=applications'],
    ['Tracker', '/tracker'], ['Profile', '/interview'], ['Costs', '/costs'],
  ]
  const shortcut = key => window.webContents.send('shortcut', key)
  const separator = { type: 'separator' }
  app.setAboutPanelOptions({ applicationName: 'Career Agent', applicationVersion: app.getVersion() })
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'Career Agent', submenu: [
      { role: 'about', label: 'About Career Agent' },
      { label: 'Check for Updates…', click: check }, separator,
      { label: 'Settings…', accelerator: 'CmdOrCtrl+,', click: () => navigate('/settings') },
      ...(mac || process.platform === 'win32' ? [{
        label: 'Open at Login', type: 'checkbox', checked: app.getLoginItemSettings().openAtLogin,
        click: item => app.setLoginItemSettings({ openAtLogin: item.checked }),
      }] : []),
      { label: 'Quit on Close', type: 'checkbox', checked: !!settings.quitOnClose,
        click: item => save({ quitOnClose: item.checked }) },
      separator,
      ...(mac ? [{ role: 'services' }, separator, { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, separator] : []),
      { role: 'quit' },
    ] },
    { role: 'editMenu' },
    { label: 'View', submenu: [
      { role: 'reload' }, separator, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' },
      separator, { role: 'togglefullscreen' },
    ] },
    { label: 'Go', submenu: [
      { label: 'Command Palette…', accelerator: 'CmdOrCtrl+K', click: () => shortcut('k') },
      separator,
      ...destinations.map(([label, url], i) => ({
        label, accelerator: 'CmdOrCtrl+' + (i + 1), click: () => navigate(url),
      })),
    ] },
    { role: 'windowMenu' },
    { role: 'help', submenu: [
      { label: 'Keyboard Shortcuts', accelerator: 'CmdOrCtrl+/', click: () => shortcut('?') },
    ] },
  ]))
}

function watchMatches(window, origin, navigate) {
  const session = window.webContents.session
  let revision = 0
  let stopped = false
  let notice
  function clear() {
    revision++
    notice?.close()
    notice = undefined
    app.setBadgeCount(0)
  }
  async function check() {
    const current = ++revision
    try {
      const get = (route, headers) => session.fetch(origin + '/api/' + route, {
        credentials: 'include', cache: 'no-store', headers, signal: AbortSignal.timeout(15000),
      })
      const account = await get('account')
      if (current !== revision) return
      if (account.status === 401) return clear()
      if (!account.ok) return
      const { binding, needs_profile } = await account.json()
      if (!binding || needs_profile || current !== revision) return
      const response = await get('apply-deck/attention', { 'X-Career-Account': binding })
      if (!response.ok) return
      const { waiting, runs } = await response.json()
      if (current !== revision) return
      app.setBadgeCount(waiting)
      const seen = new Set(settings.seen || [])
      const fresh = runs.filter(run => !seen.has(run.id))
      if (!fresh.length || !Notification.isSupported()) return
      const count = fresh.reduce((total, run) => total + run.matches, 0)
      notice = new Notification({
        title: count + (count === 1 ? ' new match' : ' new matches'),
        body: waiting ? waiting + (waiting === 1 ? ' card needs you' : ' cards need you') : 'Open Review to see your matches.',
      })
      notice.on('click', () => navigate('/apply?search_id=' + encodeURIComponent(fresh[0].search_id)))
      notice.show()
      save({ seen: [...seen, ...fresh.map(run => run.id)].slice(-100) })
    } catch { return }
  }
  session.webRequest.onCompleted({ urls: [origin + '/api/account/*'] }, ({ url, method, statusCode }) => {
    if (stopped || method !== 'POST' || !url.startsWith(origin + '/api/account/')) return
    if (url.endsWith('/logout')) clear()
    else if (statusCode === 200) void check()
  })
  void check()
  const timer = setInterval(check, 30000)
  return () => {
    stopped = true
    clear()
    clearInterval(timer)
  }
}

module.exports = { settings, save, windowBounds, menu, watchMatches }
