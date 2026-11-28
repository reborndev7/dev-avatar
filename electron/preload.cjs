const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('dev', {
  interactive: (on) => ipcRenderer.send('interactive', on),
  dragStart: () => ipcRenderer.send('drag-start'),
  drag: () => ipcRenderer.send('drag'),
  dragEnd: () => ipcRenderer.send('drag-end'),
  menu: () => ipcRenderer.send('menu'),
  quit: () => ipcRenderer.send('quit'),
  onAudio: (fn) => ipcRenderer.on('audio', (_, wav, idx) => fn(wav, idx)),
  onSentence: (fn) => ipcRenderer.on('sentence', (_, i, text) => fn(i, text)),
  onPrompt: (fn) => ipcRenderer.on('prompt', (_, text) => fn(text)),
  sendPhase: (p) => ipcRenderer.send('phase', p),
  openChat: () => ipcRenderer.send('open-chat'),
  // chat window
  chatPrompt: (text) => ipcRenderer.send('chat-prompt', text),
  chatMic: () => ipcRenderer.send('chat-mic'),
  onHistory: (fn) => ipcRenderer.on('history', (_, h) => fn(h)),
  onPhase: (fn) => ipcRenderer.on('phase', (_, p) => fn(p)),
  onUsage: (fn) => ipcRenderer.on('usage', (_, u) => fn(u)),
  transcribe: (wav) => ipcRenderer.invoke('transcribe', wav),
  ask: (prompt) => ipcRenderer.invoke('ask', prompt),
  cancel: () => ipcRenderer.send('cancel'),
  onHotkey: (fn) => ipcRenderer.on('hotkey', () => fn()),
  onCursor: (fn) => ipcRenderer.on('cursor', (_, x, y) => fn(x, y)),
  onStatus: (fn) => ipcRenderer.on('status', (_, s) => fn(s)),
  setAnimations: (names) => ipcRenderer.send('animations', names),
  onPlayAnimation: (fn) => ipcRenderer.on('play-animation', (_, name) => fn(name)),
})
