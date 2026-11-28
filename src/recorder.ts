// Mic capture -> 16 kHz mono 16-bit WAV, auto-stops after you stop talking.
const RATE = 16000
const SPEECH_RMS = 0.02 // ponytail: fixed threshold, calibrate here if it cuts you off or never stops
const SILENCE_MS = 1200
const NO_SPEECH_MS = 6000
const MAX_MS = 20000

export type Recording = { done: Promise<ArrayBuffer | null>; stop: () => void }

export async function record(): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  })
  const ctx = new AudioContext({ sampleRate: RATE })
  const src = ctx.createMediaStreamSource(stream)
  const proc = ctx.createScriptProcessor(4096, 1, 1)
  const chunks: Float32Array[] = []
  const start = performance.now()
  let spoke = false
  let lastLoud = start
  let finish!: (v: ArrayBuffer | null) => void
  const done = new Promise<ArrayBuffer | null>((r) => (finish = r))

  const stop = () => {
    proc.disconnect()
    src.disconnect()
    stream.getTracks().forEach((t) => t.stop())
    ctx.close()
    finish(spoke ? encodeWav(chunks) : null)
  }

  proc.onaudioprocess = (e) => {
    const data = new Float32Array(e.inputBuffer.getChannelData(0))
    chunks.push(data)
    const rms = Math.sqrt(data.reduce((s, x) => s + x * x, 0) / data.length)
    const now = performance.now()
    if (rms > SPEECH_RMS) (spoke = true), (lastLoud = now)
    if ((spoke && now - lastLoud > SILENCE_MS) || (!spoke && now - start > NO_SPEECH_MS) || now - start > MAX_MS) stop()
  }
  src.connect(proc)
  proc.connect(ctx.destination)

  let stopped = false
  return { done, stop: () => !stopped && ((stopped = true), stop()) }
}

function encodeWav(chunks: Float32Array[]): ArrayBuffer {
  const len = chunks.reduce((n, c) => n + c.length, 0)
  const buf = new ArrayBuffer(44 + len * 2)
  const v = new DataView(buf)
  const str = (o: number, s: string) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)))
  str(0, 'RIFF'); v.setUint32(4, 36 + len * 2, true); str(8, 'WAVE')
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true)
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true)
  str(36, 'data'); v.setUint32(40, len * 2, true)
  let o = 44
  for (const c of chunks) for (const x of c) v.setInt16(o, Math.max(-1, Math.min(1, x)) * 0x7fff, true), (o += 2)
  return buf
}
