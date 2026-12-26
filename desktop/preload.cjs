const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('reportProblem', () => ipcRenderer.send('report-problem'))

contextBridge.exposeInMainWorld('careerGoogle', {
  signIn: () => ipcRenderer.invoke('google-sign-in'),
  cancel: () => ipcRenderer.send('google-cancel'),
  focus: () => ipcRenderer.send('google-focus'),
})

ipcRenderer.on('shortcut', (_, key) => {
  const mac = process.platform === 'darwin'
  window.dispatchEvent(new KeyboardEvent('keydown', { key, metaKey: mac && key === 'k', ctrlKey: !mac && key === 'k' }))
})

window.addEventListener('DOMContentLoaded', () => {
  const panel = document.createElement('div')
  panel.setAttribute('role', 'status')
  panel.style.cssText = 'position:fixed;bottom:12px;right:12px;z-index:10000;background:#171717;color:white;border:1px solid #555;border-radius:8px;padding:10px;font:13px system-ui'
  const retry = document.createElement('button')
  retry.textContent = 'Retry'
  retry.style.marginLeft = '12px'
  retry.onclick = () => ipcRenderer.send('retry-browser')
  ipcRenderer.on('browser-progress', (_, text, failed) => {
    panel.textContent = text
    if (failed) panel.append(retry)
    if (text) document.body.append(panel)
    else panel.remove()
  })
})
