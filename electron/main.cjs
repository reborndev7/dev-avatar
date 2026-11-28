const { app, BrowserWindow, ipcMain, screen, globalShortcut, Menu, systemPreferences } = require('electron')
const { spawn, execFile, execFileSync } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const ROOT = path.join(__dirname, '..')
const WHISPER_MODEL = path.join(ROOT, 'whisper', 'ggml-base.en.bin')
const HOTKEY = 'Alt+Space'
const SCALE = 0.85 // whole widget size
// Finder-launched apps get a bare PATH; make brew binaries (claude, whisper-cli) findable.
const ENV = { ...process.env, PATH: `/opt/homebrew/bin:/usr/local/bin:${process.env.PATH}` }
// Don't let a parent Claude Code session's env (e.g. launched from its terminal) hijack the child's auth.
for (const k of Object.keys(ENV)) if (k === 'CLAUDECODE' || k.startsWith('CLAUDE_CODE_')) delete ENV[k]

// Tools Claude may use without asking. Anything else is denied in headless mode.
const ALLOWED_TOOLS = [
  'mcp__claude-in-chrome', // read + edit webpages in your Chrome
  'Bash(osascript:*)', // drive macOS apps via AppleScript / JXA
  'Bash(open:*)',
  'Bash(shortcuts:*)',
  'WebSearch',
  'WebFetch',
  'Read',
  'Glob',
  'Grep',
  'Edit',
  'Write',
]

const SYSTEM_PROMPT = `You are Dev, a voice desktop assistant floating on the user's macOS screen.
Your reply is spoken aloud by text-to-speech: answer in 1-3 short plain sentences, no markdown, lists, code or URLs.
To read or change webpages, use the Claude in Chrome browser tools. To control Mac apps, use osascript (AppleScript or JXA) or open.
Act first, then briefly say what you did. If a tool is denied, say you are not allowed to do that.`

let win
// Every main -> renderer message goes through here: timers and late Claude/TTS output can outlive the window on quit.
const alive = () => win && !win.isDestroyed()
const send = (channel, ...args) => alive() && win.webContents.send(channel, ...args)
let sessionId = null // keeps one conversation going across prompts
let child = null

function createWindow() {
  const { workArea } = screen.getPrimaryDisplay()
  // Layout is 320x560 CSS px (100 for the speech cloud, 460 for the avatar), drawn at SCALE.
  const W = Math.round(320 * SCALE), H = Math.round(560 * SCALE)
  win = new BrowserWindow({
    width: W,
    height: H,
    x: workArea.x + workArea.width - W,
    y: workArea.y + workArea.height - H,
    transparent: true,
    frame: false,
    resizable: false,
    hasShadow: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs') },
  })
  win.setAlwaysOnTop(true, 'floating')
  win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
  if (prefs.pos) moveTo(...prefs.pos) // last place you dragged it to
  win.setIgnoreMouseEvents(true, { forward: true })
  win.webContents.on('did-finish-load', () => win.webContents.setZoomFactor(SCALE))
  win.loadFile(path.join(ROOT, 'dist', 'index.html'))
}

app.dock?.hide()

app.whenReady().then(async () => {
  await systemPreferences.askForMediaAccess('microphone')
  createWindow()
  globalShortcut.register(HOTKEY, () => send('hotkey'))
  // Cursor position relative to the window, ~30 Hz, only when it moves (drives head tracking).
  let last = ''
  setInterval(() => {
    if (!alive()) return
    const c = screen.getCursorScreenPoint()
    const [x, y] = win.getPosition()
    const key = `${c.x - x},${c.y - y}`
    if (key !== last) send('cursor', (c.x - x) / SCALE, (c.y - y) / SCALE), (last = key) // screen px -> CSS px
  }, 33)
  screen.on('display-metrics-changed', keepOnScreen)
  screen.on('display-removed', keepOnScreen)
})

app.on('will-quit', () => {
  globalShortcut.unregisterAll()
  child?.kill()
})

// Click-through everywhere except over the avatar / bubble.
ipcMain.on('interactive', (_, on) => win.setIgnoreMouseEvents(!on, { forward: true }))

// Free placement, kept fully on whichever screen it's mostly on.
function moveTo(x, y) {
  const [w, h] = win.getSize()
  const { workArea: a } = screen.getDisplayNearestPoint({ x: Math.round(x + w / 2), y: Math.round(y + h / 2) })
  win.setPosition(
    Math.round(Math.min(Math.max(x, a.x), a.x + a.width - w)),
    Math.round(Math.min(Math.max(y, a.y), a.y + a.height - h))
  )
}
const keepOnScreen = () => alive() && moveTo(...win.getPosition())

// Drag uses the real cursor position (no zoom/scale math): grab offset at press, follow while moving.
let grab = { x: 0, y: 0 }
ipcMain.on('drag-start', () => {
  const c = screen.getCursorScreenPoint(), [x, y] = win.getPosition()
  grab = { x: c.x - x, y: c.y - y }
})
ipcMain.on('drag', () => {
  const c = screen.getCursorScreenPoint()
  moveTo(c.x - grab.x, c.y - grab.y)
})
ipcMain.on('drag-end', () => {
  prefs.pos = win.getPosition()
  fs.writeFileSync(PREFS, JSON.stringify(prefs))
})

// --- Text to speech ---
// native/devsay (AVSpeechSynthesizer) sees Premium/Enhanced voices; `say` gives the macOS default voice
// (Siri voices are off-limits to apps: neither API can use them). Both render WAV, which the renderer plays for lip sync.
const PREFS = path.join(app.getPath('userData'), 'prefs.json')
const prefs = (() => { try { return JSON.parse(fs.readFileSync(PREFS, 'utf8')) } catch { return {} } })()
const DEVSAY = path.join(ROOT, 'native', 'devsay')
function listVoices() {
  try {
    return execFileSync(DEVSAY, ['--list'], { encoding: 'utf8', timeout: 10000 })
      .trim().split('\n').filter(Boolean).map((l) => { const [quality, name, id] = l.split('\t'); return { quality, name, id } })
  } catch { return [] }
}

let turn = 0 // bumped on cancel / new prompt so stale audio is dropped
let ttsChain = Promise.resolve()

function synth(text) {
  const out = path.join(os.tmpdir(), `dev-tts-${Date.now()}-${Math.random().toString(36).slice(2)}.wav`)
  const voice = prefs.voice ?? 'system'
  const proc = voice === 'system'
    ? spawn('say', ['-o', out, '--file-format=WAVE', '--data-format=LEI16@22050'])
    : spawn(DEVSAY, [voice, out])
  proc.stdin.end(text) // stdin, so text starting with "-" isn't read as a flag
  return new Promise((resolve) =>
    proc.on('close', () => {
      try { resolve(fs.readFileSync(out)) } catch { resolve(null) }
      fs.rmSync(out, { force: true })
    })
  )
}

// Starts synthesizing each sentence immediately (in parallel) but ships WAVs to the renderer in order.
// idx = which sentence of the current reply this is (the cloud highlights/scrolls to it while it plays).
function say(text, idx = -1) {
  const t = turn
  if (!text.trim()) return ttsChain
  const wav = synth(text)
  return (ttsChain = ttsChain.then(async () => {
    const buf = await wav
    if (buf && t === turn) send('audio', buf, idx)
  }))
}

// --- Conversation history (shown in the chat window) ---
let history = [] // { role: 'user' | 'dev' | 'tool', text }
let phase = 'idle'
let chatWin = null
// Token usage for the chat's indicator. context = size of the latest API call (prompt + cache + output).
const freshUsage = () => ({ context: 0, window: 0, lastOut: 0, turnCost: 0, sessionCost: 0, sessionTokens: 0 })
let usage = freshUsage()
const sendChat = (ch, ...a) => chatWin && !chatWin.isDestroyed() && chatWin.webContents.send(ch, ...a)
const syncHistory = () => sendChat('history', history)
const syncUsage = () => sendChat('usage', usage)
function addHistory(role, text) {
  const last = history.at(-1)
  if (role === 'dev' && last?.role === 'dev') last.text += ' ' + text // sentences of one reply join up
  else history.push({ role, text })
  syncHistory()
}

function openChat() {
  if (chatWin && !chatWin.isDestroyed()) return chatWin.show(), chatWin.focus()
  chatWin = new BrowserWindow({
    width: 400,
    height: 620,
    minWidth: 320,
    minHeight: 400,
    title: 'Dev',
    titleBarStyle: 'hiddenInset',
    backgroundColor: '#f3f6fd',
    webPreferences: { preload: path.join(__dirname, 'preload.cjs') },
  })
  chatWin.webContents.on('did-finish-load', () => (syncHistory(), syncUsage(), sendChat('phase', phase)))
  chatWin.loadFile(path.join(ROOT, 'dist', 'index.html'), { hash: 'chat' })
}

ipcMain.on('open-chat', openChat)
ipcMain.on('quit', () => app.quit()) // "die" / "pew pew" after the Dead clip
ipcMain.on('chat-prompt', (_, text) => send('prompt', text)) // typed in chat -> avatar runs it like speech
ipcMain.on('chat-mic', () => send('hotkey'))
ipcMain.on('phase', (_, p) => sendChat('phase', (phase = p)))

let animations = [] // clip names reported by the avatar once its model loads
ipcMain.on('animations', (_, names) => (animations = names))

function setVoice(voice) {
  prefs.voice = voice
  fs.writeFileSync(PREFS, JSON.stringify(prefs))
  turn++
  say("Hi, I'm Dev.")
}

ipcMain.on('menu', () => {
  Menu.buildFromTemplate([
    { label: 'Open chat', click: openChat },
    { label: 'New conversation', click: () => ((sessionId = null), (history = []), (usage = freshUsage()), syncHistory(), syncUsage()) },
    {
      label: 'Voice',
      submenu: [
        { label: 'macOS default voice (not Siri)', type: 'radio', checked: (prefs.voice ?? 'system') === 'system', click: () => setVoice('system') },
        { type: 'separator' },
        // Re-listed on every open so newly downloaded voices show up without a restart.
        ...listVoices().map((v) => ({
          label: v.quality === 'Default' ? v.name : `${v.name} · ${v.quality}`,
          type: 'radio',
          checked: v.id === prefs.voice,
          click: () => setVoice(v.id),
        })),
      ],
    },
    {
      label: 'Animations',
      enabled: animations.length > 0,
      submenu: [
        ...animations.map((name) => ({ label: name.replace(/_/g, ' '), click: () => send('play-animation', name) })),
        { type: 'separator' },
        { label: 'Stop animation', click: () => send('play-animation', null) },
      ],
    },
    { label: `Talk (${HOTKEY.replace('Alt', '⌥')})`, click: () => send('hotkey') },
    { type: 'separator' },
    { label: 'Quit Dev', click: () => app.quit() },
  ]).popup({ window: win })
})

// 16 kHz mono WAV from the renderer -> text via local whisper.cpp
ipcMain.handle('transcribe', async (_, wav) => {
  const file = path.join(os.tmpdir(), `dev-${Date.now()}.wav`)
  fs.writeFileSync(file, Buffer.from(wav))
  try {
    const out = await new Promise((resolve, reject) =>
      execFile('whisper-cli', ['-m', WHISPER_MODEL, '-f', file, '-nt', '-np', '-l', 'en'], { env: ENV }, (err, stdout) =>
        err ? reject(err) : resolve(stdout)
      )
    )
    return out.replace(/\[[^\]]*\]|\([^)]*\)/g, '').replace(/\s+/g, ' ').trim()
  } finally {
    fs.rmSync(file, { force: true })
  }
})

ipcMain.on('cancel', () => {
  turn++
  child?.kill()
})

// Fast + isolated Claude Code: your global hooks/plugins (e.g. caveman) stay out of Dev's replies,
// and claude.ai connectors aren't loaded (saves ~2.5 s). Chrome tools still come from --chrome.
const MODEL = 'sonnet' // ponytail: 'haiku' starts ~0.8 s sooner but is weaker at driving Chrome/apps
const CLAUDE_ARGS = [
  '-p', '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
  '--model', MODEL, '--effort', 'low',
  '--setting-sources', 'project,local', '--settings', JSON.stringify({ disableAllHooks: true }),
  '--strict-mcp-config', '--chrome',
  '--append-system-prompt', SYSTEM_PROMPT,
  // Drop coding-agent tools Dev never uses: each schema costs context every turn.
  // Keep ToolSearch: the Chrome tools load through it.
  '--disallowedTools', 'Task', 'Agent', 'Artifact', 'CronCreate', 'CronDelete', 'CronList', 'DesignSync',
  'EnterWorktree', 'ExitWorktree', 'ListAgents', 'Monitor', 'NotebookEdit', 'PushNotification', 'RemoteTrigger',
  'ReportFindings', 'ScheduleWakeup', 'SendMessage', 'Skill', 'TaskCreate', 'TaskGet', 'TaskList', 'TaskOutput',
  'TaskStop', 'TaskUpdate', 'Workflow',
]

// Streams the reply: each finished sentence is spoken while Claude keeps writing.
ipcMain.handle('ask', (_, prompt) => {
  child?.kill()
  const t = ++turn
  addHistory('user', prompt)
  const args = [...CLAUDE_ARGS]
  if (sessionId) args.push('--resume', sessionId)
  args.push('--allowedTools', ...ALLOWED_TOOLS)

  return new Promise((resolve) => {
    const proc = (child = spawn('claude', args, { cwd: os.homedir(), env: ENV }))
    let buf = ''
    let spoken = '' // everything said so far
    let n = 0 // sentence index within this reply
    const sentence = (text) => {
      if (t !== turn) return
      const i = n++
      say(text, i)
      send('sentence', i, text)
      addHistory('dev', text)
      spoken += (spoken ? ' ' : '') + text
    }
    let pending = '' // current sentence being written
    let result = ''
    let stderr = ''
    const flush = (all) => {
      let m
      while ((m = pending.match(/^([\s\S]*?[.!?…])(\s+)/)) || (all && pending.trim() && (m = [pending, pending]))) {
        sentence(m[1].trim())
        pending = pending.slice(m[0].length)
      }
    }
    proc.stdin.end(prompt)
    proc.stderr.on('data', (d) => (stderr += d))
    proc.stdout.on('data', (d) => {
      buf += d
      let nl
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl)
        buf = buf.slice(nl + 1)
        let ev
        try { ev = JSON.parse(line) } catch { continue }
        if (ev.session_id) sessionId = ev.session_id
        const e = ev.type === 'stream_event' ? ev.event : null
        if (e?.type === 'content_block_delta' && e.delta?.type === 'text_delta') (pending += e.delta.text), flush(false)
        if (e?.type === 'content_block_stop') flush(true)
        if (e?.type === 'content_block_start' && e.content_block?.type === 'tool_use' && t === turn) {
          send('status', toolLabel(e.content_block.name))
          addHistory('tool', toolLabel(e.content_block.name))
        }
        if (e?.type === 'message_start') {
          const u = e.message?.usage ?? {}
          usage.context = (u.input_tokens ?? 0) + (u.cache_read_input_tokens ?? 0) + (u.cache_creation_input_tokens ?? 0)
        }
        if (e?.type === 'message_delta' && e.usage) (usage.lastOut = e.usage.output_tokens ?? 0), syncUsage()
        if (ev.type === 'result') {
          result = ev.result || (ev.is_error ? 'Something went wrong.' : '')
          const u = ev.usage ?? {}
          usage.context += usage.lastOut
          usage.turnCost = ev.total_cost_usd ?? 0
          usage.sessionCost += usage.turnCost
          usage.sessionTokens += (u.input_tokens ?? 0) + (u.cache_read_input_tokens ?? 0) + (u.cache_creation_input_tokens ?? 0) + (u.output_tokens ?? 0)
          // Main model = the one that did the heavy lifting (Claude Code also makes tiny side calls on Haiku).
          const main = Object.values(ev.modelUsage ?? {}).sort((a, b) => b.costUSD - a.costUSD)[0]
          if (main?.contextWindow) usage.window = main.contextWindow
          syncUsage()
        }
      }
    })
    proc.on('close', async (code) => {
      if (child === proc) child = null
      flush(true)
      if (!result && code !== 0 && !proc.killed) result = `Claude failed: ${stderr.trim().split('\n').pop() || `exit ${code}`}`
      if (/authenticate|not logged in|\/login/i.test(result)) result = 'I am logged out of Claude. Run "claude auth login" in Terminal, then ask again.'
      // Nothing streamed (error, or a tool-only turn): speak the final result instead.
      if (!spoken && result) sentence(result)
      await ttsChain
      resolve(spoken)
    })
    proc.on('error', (e) => resolve(`Could not start claude: ${e.message}`))
  })
})

function toolLabel(name) {
  if (name.startsWith('mcp__claude-in-chrome')) return 'Working in Chrome…'
  if (name === 'Bash') return 'Controlling an app…'
  if (name.startsWith('Web')) return 'Searching the web…'
  if (name === 'Edit' || name === 'Write') return 'Editing a file…'
  return 'Thinking…'
}
