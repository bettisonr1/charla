import { useCallback, useEffect, useRef } from 'react'

/**
 * Plays the agent's reply sentence by sentence, back to back, through one Web Audio context.
 *
 * Why Web Audio rather than an <audio> element per sentence (docs/phase-5-plan.md, "Web"):
 * - Gapless: each sentence is scheduled to start exactly when the previous one ends.
 * - iOS only lets a page make sound after a user gesture. A context unlocked once stays unlocked;
 *   separate <audio> elements started from WebSocket events, with no gesture, can be blocked.
 */

let context: AudioContext | null = null

/** The app's one audio context, shared with the recorder's level meter: iOS limits how many a
 * page may open. */
export function audioContext(): AudioContext | null {
  if (context) return context
  const Ctor = window.AudioContext ?? (window as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
  if (!Ctor) return null
  context = new Ctor()
  return context
}

/** Call from inside a user gesture (a tap or key press) so later audio is allowed to play. */
export function unlockAudio(): void {
  const ctx = audioContext()
  if (ctx && ctx.state === 'suspended') void ctx.resume()
}

// The first tap anywhere in the app unlocks audio, so a reply that arrives before the learner
// touches the chat (the opener) can still be heard.
if (typeof document !== 'undefined') {
  const once = () => {
    unlockAudio()
    document.removeEventListener('pointerdown', once)
    document.removeEventListener('keydown', once)
  }
  document.addEventListener('pointerdown', once)
  document.addEventListener('keydown', once)
}

function decodeBase64(data: string): ArrayBuffer {
  const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0))
  return bytes.buffer
}

export interface SpeechPlayer {
  /** Queue one sentence (base64 audio). Ignored if audio can't play yet. */
  enqueue: (data: string) => void
  /** Stop playing and drop everything queued, including sentences still decoding. */
  stop: () => void
}

/**
 * `onFirstSound(delayMs)` is called once per `stop`/start cycle, when the first sentence after it
 * is scheduled; `delayMs` is how long until it is actually heard.
 */
export function useSpeechPlayer(onFirstSound?: (delayMs: number) => void): SpeechPlayer {
  const nextStart = useRef(0)
  const sources = useRef<AudioBufferSourceNode[]>([])
  const generation = useRef(0) // bumped by stop(), so in-flight decodes are discarded
  const chain = useRef<Promise<void>>(Promise.resolve()) // decode in arrival order
  const firstPending = useRef(true)
  const onFirstSoundRef = useRef(onFirstSound)
  useEffect(() => {
    onFirstSoundRef.current = onFirstSound
  })

  const stop = useCallback(() => {
    generation.current += 1
    for (const source of sources.current) {
      try {
        source.stop()
      } catch {
        // already ended
      }
    }
    sources.current = []
    nextStart.current = 0
    firstPending.current = true
  }, [])

  const enqueue = useCallback((data: string) => {
    const ctx = audioContext()
    // Not unlocked yet: playing later would be out of sync with the text, so skip it.
    if (!ctx || ctx.state !== 'running') return
    const mine = generation.current
    chain.current = chain.current
      .then(() => ctx.decodeAudioData(decodeBase64(data)))
      .then((buffer) => {
        if (mine !== generation.current) return
        const source = ctx.createBufferSource()
        source.buffer = buffer
        source.connect(ctx.destination)
        const at = Math.max(ctx.currentTime + 0.02, nextStart.current)
        source.start(at)
        nextStart.current = at + buffer.duration
        sources.current.push(source)
        source.onended = () => {
          sources.current = sources.current.filter((s) => s !== source)
        }
        if (firstPending.current) {
          firstPending.current = false
          onFirstSoundRef.current?.((at - ctx.currentTime) * 1000)
        }
      })
      .catch(() => {
        // An undecodable sentence is skipped; the text is on screen anyway.
      })
  }, [])

  useEffect(() => stop, [stop])

  return { enqueue, stop }
}
