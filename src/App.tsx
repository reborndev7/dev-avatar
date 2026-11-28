import { Canvas } from '@react-three/fiber'
import { Suspense, useEffect, useLayoutEffect, useRef, useState } from 'react'
import './dev.d'
import { Avatar } from './components/Avatar'
import { record, type Recording } from './recorder'
import { enqueue, events, isPlaying, stopAll, voiceLevel } from './player'
import { isDanceCommand, isDieCommand, isPraise } from './commands'

const BUBBLE_SPACE = 100 // px above the avatar stage reserved for the speech cloud
const IDLE_ANIM_AFTER_MS = 5 * 60 * 1000 // play the Idle clip after this long with nothing happening

type Phase = 'idle' | 'listening' | 'transcribing' | 'thinking' | 'speaking'

export function App() {
  const [phase, setPhase] = useState<Phase>('idle')
  const [heard, setHeard] = useState('')
  const [sentences, setSentences] = useState<string[]>([]) // Dev's current reply, one entry per sentence
  const [now, setNow] = useState(-1) // sentence being spoken
  const cloudRef = useRef<HTMLDivElement>(null)
  const phaseRef = useRef<Phase>('idle')
  const rec = useRef<Recording | null>(null)
  const look = useRef({ yaw: 0, pitch: 0 })
  phaseRef.current = phase

  const [activity, setActivity] = useState('')
  const asking = useRef(false)

  // Skeleton clips (from the rigged model). anim.name null = rest pose.
  const [anim, setAnim] = useState<{ name: string | null; loop: boolean; seq: number }>({ name: null, loop: false, seq: 0 })
  const clips = useRef<string[]>([])
  const [poked, setPoked] = useState(0) // bumped on any interaction: restarts the idle countdown
  const play = (name: string | null, loop = false) => setAnim((a) => ({ name, loop, seq: a.seq + 1 }))
  const animRef = useRef(anim)
  animRef.current = anim
  // Any interaction ends the Idle loop (other clips play out) and restarts the countdown.
  function poke() {
    if (animRef.current.name === 'Idle') play(null)
    setPoked((n) => n + 1)
  }
  function dance() {
    const dances = clips.current.filter((n) => /dance|groove/i.test(n))
    if (dances.length) play(dances[Math.floor(Math.random() * dances.length)])
  }

  function reset() {
    setHeard('')
    setSentences([])
    setNow(-1)
    setActivity('')
  }

  async function listen() {
    reset()
    setPhase('listening')
    try {
      rec.current = await record()
      const wav = await rec.current.done
      rec.current = null
      if (!wav) return setPhase('idle')
      setPhase('transcribing')
      const text = await window.dev.transcribe(wav)
      if (!text) return setPhase('idle')
      await run(text)
    } catch (e) {
      fail(e)
    }
  }

  // Shared by voice and the chat window's text box.
  async function run(text: string) {
    // Handled locally, no Claude round trip.
    if (isDanceCommand(text)) return setHeard(text), setPhase('idle'), dance()
    if (isPraise(text)) return setHeard(text), setPhase('idle'), play('Agree_Gesture')
    if (isDieCommand(text)) return setHeard(text), setPhase('idle'), play('Dead') // quits once the clip ends (onAnimDone)
    try {
      setHeard(text)
      setPhase('thinking')
      asking.current = true
      await window.dev.ask(text) // 'sentence' + 'audio' events stream in while this runs
      asking.current = false
      if (phaseRef.current === 'thinking' || phaseRef.current === 'speaking') setPhase(isPlaying() ? 'speaking' : 'idle')
    } catch (e) {
      fail(e)
    }
  }

  function fail(e: unknown) {
    asking.current = false
    setSentences([String(e)])
    setPhase('idle')
  }

  // One button does everything: talk, finish talking, cancel, shut up.
  function toggle() {
    poke()
    const p = phaseRef.current
    if (p === 'idle') listen()
    else if (p === 'listening') rec.current?.stop()
    else window.dev.cancel(), stopAll(), (asking.current = false), setPhase('idle')
  }
  const toggleRef = useRef(toggle)
  toggleRef.current = toggle

  useEffect(() => {
    window.dev.onHotkey(() => toggleRef.current())
    window.dev.onStatus(setActivity)
    window.dev.onSentence((i, text) => setSentences((s) => { const c = [...s]; c[i] = text; return c }))
    window.dev.onAudio(enqueue)
    window.dev.onPlayAnimation((name) => (setPoked((n) => n + 1), play(name, name === 'Idle')))
    window.dev.onPrompt((text) => {
      if (phaseRef.current !== 'idle') window.dev.cancel(), stopAll(), rec.current?.stop()
      reset()
      run(text)
    })
    // Speaking while audio plays; between sentences (or during tool use) fall back to thinking.
    events.start = (i) => {
      if (i >= 0) setNow(i)
      if (phaseRef.current !== 'listening') setPhase('speaking')
    }
    events.idle = () => phaseRef.current === 'speaking' && setPhase(asking.current ? 'thinking' : 'idle')
    // Cursor (window px) -> head angles; the head sits ~35% down the avatar stage.
    window.dev.onCursor((x, y) => {
      const clamp = (v: number, m: number) => Math.max(-m, Math.min(m, v))
      look.current.yaw = clamp(Math.atan2(x - innerWidth / 2, 500), 0.6)
      look.current.pitch = clamp(Math.atan2(y - (BUBBLE_SPACE + (innerHeight - BUBBLE_SPACE) * 0.35), 700), 0.3)
    })
    // Click-through except over [data-hit] elements.
    let over = false
    const move = (e: MouseEvent) => {
      const hit = !!(e.target as Element).closest?.('[data-hit]')
      if (hit !== over) window.dev.interactive((over = hit))
    }
    window.addEventListener('mousemove', move)
    return () => window.removeEventListener('mousemove', move)
  }, [])

  // Drag the avatar anywhere on screen; a press without movement is a click.
  function onMouseDown(e: React.MouseEvent) {
    if (e.button !== 0) return
    let moved = 0
    window.dev.dragStart()
    const move = (m: MouseEvent) => {
      moved += Math.abs(m.movementX) + Math.abs(m.movementY)
      if (moved > 4) window.dev.drag()
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      if (moved <= 4) toggle()
      else window.dev.dragEnd()
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }

  useEffect(() => window.dev.sendPhase(phase), [phase])

  // Idle clip after IDLE_ANIM_AFTER_MS of rest: idle phase, no clip playing, no interaction. Loops until poked.
  useEffect(() => {
    if (phase !== 'idle') {
      if (animRef.current.name === 'Idle') play(null)
      return
    }
    if (anim.name) return
    const t = setTimeout(() => play('Idle', true), IDLE_ANIM_AFTER_MS)
    return () => clearTimeout(t)
  }, [phase, anim.name, poked])

  // Keep the sentence being spoken centred in the cloud (it scrolls by hand too).
  useLayoutEffect(() => {
    const box = cloudRef.current
    const el = box?.querySelector<HTMLElement>(`[data-i="${now}"]`)
    if (box && el) box.scrollTo({ top: el.offsetTop - box.clientHeight / 2 + el.offsetHeight / 2, behavior: 'smooth' })
  }, [now])

  const thinking = phase === 'thinking' || phase === 'transcribing'
  const status =
    phase === 'listening' ? 'Listening…' : phase === 'transcribing' ? 'Hearing you…' : thinking ? activity || 'Thinking…' : ''
  const showBubble = phase !== 'idle' || sentences.length > 0

  return (
    <div style={{ position: 'relative', height: '100%' }}>
      {showBubble && (
        <div className="cloud" data-hit title="Click to open the chat" onClick={() => window.dev.openChat()}>
          <div className="cloud-body" ref={cloudRef}>
            <div className="cloud-inner">
              {heard && <div className="cloud-heard">“{heard}”</div>}
              {sentences.length > 0 && (
                <div>
                  {sentences.map((t, i) => (
                    <span key={i} data-i={i} className={i === now ? 'now' : i < now ? 'said' : ''}>
                      {t}{' '}
                    </span>
                  ))}
                </div>
              )}
              {status && (
                <div className="cloud-status">
                  <span style={dot(phase)} />
                  {status}
                </div>
              )}
            </div>
          </div>
          <i className="tail t1" /><i className="tail t2" />
        </div>
      )}
      <div style={{ position: 'absolute', inset: `${BUBBLE_SPACE}px 0 0 0` }}>
        {/* Thinking aura: drifting green blobs + rising sparks behind the avatar (CSS composites cleanly on the transparent window) */}
        <div className="aura" style={{ opacity: thinking || location.hash.includes('thinking') ? 1 : 0 }}>
          <div className="aura-blobs"><i /><i /><i /></div>
          <div className="aura-sparks">{Array.from({ length: 8 }, (_, i) => <b key={i} />)}</div>
        </div>
        {/* Fixed framing: fits the 1.9-unit standing model and the 1.8-unit-wide sitting cape */}
        <Canvas camera={{ fov: 30, position: [0, 1.15, 5] }} onCreated={({ camera }) => camera.lookAt(0, 1.15, 0)} gl={{ alpha: true }} style={{ position: 'absolute', inset: 0 }}>
          <hemisphereLight args={['#ffffff', '#445566', 1.6]} />
          <directionalLight position={[2, 4, 3]} intensity={2} />
          <Suspense fallback={null}>
            <Avatar
              standingUrl="./models/dev-animated.glb"
              sittingUrl="./models/sitting.glb"
              thinking={thinking}
              look={look}
              mouth={voiceLevel}
              anim={anim}
              onClips={(names) => ((clips.current = names), window.dev.setAnimations(names))}
              onAnimDone={() => (animRef.current.name === 'Dead' ? setTimeout(window.dev.quit, 600) : play(null))}
            />
          </Suspense>
        </Canvas>
        {/* ponytail: rectangular hit area, swap for a pixel-alpha test if clicks near the edges matter */}
        <div
          data-hit
          title={`Click or ⌥Space to talk · drag to move · right-click for menu`}
          onMouseDown={onMouseDown}
          onContextMenu={(e) => (e.preventDefault(), poke(), window.dev.menu())}
          style={{ position: 'absolute', left: '22%', right: '22%', top: '20%', bottom: '4%', cursor: 'pointer' }}
        />
      </div>
    </div>
  )
}

const dot = (p: Phase): React.CSSProperties => ({
  display: 'inline-block',
  width: 8,
  height: 8,
  marginRight: 8,
  borderRadius: '50%',
  background: p === 'listening' ? '#ff5577' : '#3dff7a',
  boxShadow: `0 0 8px ${p === 'listening' ? '#ff5577' : '#3dff7a'}`,
})
