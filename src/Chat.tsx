import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ChatEntry, Usage } from './dev.d'
import './chat.css'

const STATUS: Record<string, string> = {
  idle: 'Online',
  listening: 'Listening…',
  transcribing: 'Hearing you…',
  thinking: 'Thinking…',
  speaking: 'Speaking…',
}

// Full conversation with Dev; typing here runs through the same pipeline as speaking to the avatar.
export function Chat() {
  const [history, setHistory] = useState<ChatEntry[]>([])
  const [phase, setPhase] = useState('idle')
  const [draft, setDraft] = useState('')
  const [usage, setUsage] = useState<Usage | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const stick = useRef(true) // follow new messages unless you've scrolled up

  useEffect(() => {
    window.dev.onHistory(setHistory)
    window.dev.onPhase(setPhase)
    window.dev.onUsage(setUsage)
  }, [])

  useLayoutEffect(() => {
    if (stick.current) list.current?.scrollTo({ top: list.current.scrollHeight })
  }, [history, phase])

  function send() {
    const text = draft.trim()
    if (!text) return
    window.dev.chatPrompt(text)
    setDraft('')
    stick.current = true
  }

  const busy = phase === 'thinking' || phase === 'transcribing'
  const waiting = busy && history.at(-1)?.role !== 'dev'

  return (
    <div className={`chat phase-${phase}`}>
      <header className="chat-head">
        <div className="chat-face">
          <img src="./portrait.png" alt="" />
        </div>
        <div>
          <div className="chat-name">Dev</div>
          <div className="chat-status">{STATUS[phase] ?? phase}</div>
        </div>
        {usage && usage.window > 0 && <UsageRing u={usage} />}
      </header>

      <div
        className="chat-list"
        ref={list}
        onScroll={(e) => {
          const el = e.currentTarget
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
        }}
      >
        {history.length === 0 && (
          <div className="chat-empty">
            <img src="./portrait.png" alt="" />
            <p className="chat-empty-title">Hi, I'm Dev</p>
            <p>Talk to me with ⌥Space, or type below.</p>
          </div>
        )}
        {history.map((m, i) =>
          m.role === 'tool' ? (
            <div key={i} className="chat-tool">{m.text}</div>
          ) : (
            <div key={i} className={`chat-row ${m.role}`}>
              {m.role === 'dev' && <img className="chat-mini" src="./portrait.png" alt="" />}
              <div className="chat-msg">{m.text}</div>
            </div>
          )
        )}
        {waiting && (
          <div className="chat-row dev">
            <img className="chat-mini" src="./portrait.png" alt="" />
            <div className="chat-msg chat-typing"><i /><i /><i /></div>
          </div>
        )}
      </div>

      <form className="chat-compose" onSubmit={(e) => (e.preventDefault(), send())}>
        <button
          type="button"
          className={`chat-btn mic ${phase === 'listening' ? 'on' : ''}`}
          title="Talk (⌥Space)"
          aria-label="Talk"
          onClick={() => window.dev.chatMic()}
        >
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path fill="currentColor" d="M12 15a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-2.08A7 7 0 0 0 19 12h-2Z" />
          </svg>
        </button>
        <textarea
          rows={1}
          value={draft}
          placeholder="Message Dev…"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) e.preventDefault(), send()
          }}
        />
        <button type="submit" className="chat-btn send" disabled={!draft.trim()} aria-label="Send">
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path fill="currentColor" d="M12 4 5 11l1.4 1.4L11 7.8V20h2V7.8l4.6 4.6L19 11z" />
          </svg>
        </button>
      </form>
    </div>
  )
}

const k = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`)

// Context-window fill ring (like Claude's); click for the numbers.
function UsageRing({ u }: { u: Usage }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: PointerEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    addEventListener('pointerdown', close)
    return () => removeEventListener('pointerdown', close)
  }, [open])
  const pct = Math.min(1, u.context / u.window)
  const r = 9
  const c = 2 * Math.PI * r
  const level = pct > 0.9 ? 'high' : pct > 0.7 ? 'mid' : 'low'
  return (
    <div className="usage" ref={box}>
      <button
        className={`usage-ring ${level}`}
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-label={`Context ${Math.round(pct * 100)}% used`}
        title="Token usage"
      >
        <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
          <circle cx="12" cy="12" r={r} className="track" />
          <circle cx="12" cy="12" r={r} className="fill" strokeDasharray={c} strokeDashoffset={c * (1 - pct)} />
        </svg>
        <span>{pct < 0.01 ? '<1' : Math.round(pct * 100)}%</span>
      </button>
      {open && (
        <div className="usage-pop" role="dialog" aria-label="Token usage">
          <div className="usage-row"><b>Context</b><span>{k(u.context)} / {k(u.window)} tokens</span></div>
          <div className="usage-bar"><i className={level} style={{ width: `${Math.max(1, pct * 100)}%` }} /></div>
          <div className="usage-row"><span>Last reply</span><span>{k(u.lastOut)} tokens out</span></div>
          <div className="usage-row"><span>This conversation</span><span>{k(u.sessionTokens)} tokens</span></div>
          <div className="usage-row"><span>API-equivalent cost</span><span>${u.sessionCost.toFixed(2)}</span></div>
          <p className="usage-note">On a Claude subscription this counts toward your plan's limits, not billed per token. New conversation resets context.</p>
        </div>
      )}
    </div>
  )
}
