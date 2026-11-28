// Bridge exposed by electron/preload.cjs
export type ChatEntry = { role: 'user' | 'dev' | 'tool'; text: string }
export type Usage = { context: number; window: number; lastOut: number; turnCost: number; sessionCost: number; sessionTokens: number }

declare global {
  interface Window {
    dev: {
      // avatar window
      interactive: (on: boolean) => void
      dragStart: () => void
      drag: () => void
      dragEnd: () => void
      menu: () => void
      quit: () => void
      onAudio: (fn: (wav: Uint8Array, idx: number) => void) => void
      onSentence: (fn: (i: number, text: string) => void) => void
      onPrompt: (fn: (text: string) => void) => void
      sendPhase: (p: string) => void
      openChat: () => void
      transcribe: (wav: ArrayBuffer) => Promise<string>
      ask: (prompt: string) => Promise<string>
      cancel: () => void
      onHotkey: (fn: () => void) => void
      onCursor: (fn: (x: number, y: number) => void) => void
      onStatus: (fn: (s: string) => void) => void
      setAnimations: (names: string[]) => void
      onPlayAnimation: (fn: (name: string | null) => void) => void
      // chat window
      chatPrompt: (text: string) => void
      chatMic: () => void
      onHistory: (fn: (h: ChatEntry[]) => void) => void
      onPhase: (fn: (p: string) => void) => void
      onUsage: (fn: (u: Usage) => void) => void
    }
  }
}
