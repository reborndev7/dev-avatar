// Plays WAV chunks back-to-back and exposes a 0..1 loudness level that drives the mouth.
let ctx: AudioContext | null = null
let analyser: AnalyserNode
let current: AudioBufferSourceNode | null = null
let chain = Promise.resolve()
let gen = 0
let playing = 0
const samples = new Float32Array(1024)

export const voiceLevel = { value: 0 }
export const events = { start: (_idx: number) => {}, idle: () => {} }

function audio() {
  if (!ctx) {
    ctx = new AudioContext()
    analyser = ctx.createAnalyser()
    analyser.fftSize = 1024
    analyser.connect(ctx.destination)
    const tick = () => {
      analyser.getFloatTimeDomainData(samples)
      const rms = Math.sqrt(samples.reduce((s, x) => s + x * x, 0) / samples.length)
      // ponytail: fixed gain/gate; tune if the mouth barely moves or never closes for a voice
      voiceLevel.value = Math.min(1, Math.max(0, (rms - 0.01) * 7))
      requestAnimationFrame(tick)
    }
    tick()
  }
  return ctx
}

export function enqueue(wav: ArrayBuffer | Uint8Array, idx = -1) {
  const g = gen
  const bytes = wav instanceof Uint8Array ? wav.slice().buffer : wav
  const decoded = audio().decodeAudioData(bytes as ArrayBuffer)
  playing++
  chain = chain.then(async () => {
    try {
      const buf = await decoded
      if (g !== gen) return
      events.start(idx)
      await new Promise<void>((resolve) => {
        const src = (current = ctx!.createBufferSource())
        src.buffer = buf
        src.connect(analyser)
        src.onended = () => resolve()
        src.start()
      })
    } catch {
      // undecodable chunk: skip it
    } finally {
      if (--playing === 0) events.idle()
    }
  })
}

export function stopAll() {
  gen++
  current?.stop()
}

export const isPlaying = () => playing > 0
