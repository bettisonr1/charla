import { useCallback, useEffect, useRef, useState } from 'react'

export type RecorderState = 'idle' | 'starting' | 'recording'

export interface Recording {
  blob: Blob
  durationMs: number
}

/** Shorter than this is an accidental tap, not speech. */
export const MIN_RECORDING_MS = 300
/** Long enough for any conversational turn; also caps upload size. */
export const MAX_RECORDING_MS = 60_000

// Chrome and Firefox record Opus in WebM; iOS Safari records AAC in MP4. The server takes both.
const FORMATS = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']

export function recordingSupported(): boolean {
  return typeof MediaRecorder !== 'undefined' && !!navigator.mediaDevices?.getUserMedia
}

/**
 * Push-to-talk recording. `start` on press, `stop` on release; `onDone` gets the clip, or `null`
 * when it was too short to be speech.
 *
 * The microphone is opened on each press and released after each clip, so the phone's
 * "mic in use" indicator is only on while you hold the button. The cost is a short start-up
 * delay, so the button only shows "recording" once the recorder is really running.
 */
export function useRecorder(onDone: (recording: Recording | null) => void) {
  const [state, setState] = useState<RecorderState>('idle')
  const [error, setError] = useState<string | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const startedAt = useRef(0)
  const wanted = useRef(false) // false once released, even if the mic is still opening
  const cancelled = useRef(false)
  const maxTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const onDoneRef = useRef(onDone)
  useEffect(() => {
    onDoneRef.current = onDone
  })

  const stop = useCallback(() => {
    wanted.current = false
    clearTimeout(maxTimer.current)
    if (recorder.current?.state === 'recording') recorder.current.stop()
  }, [])

  const cancel = useCallback(() => {
    cancelled.current = true
    stop()
  }, [stop])

  const start = useCallback(async () => {
    if (wanted.current) return
    wanted.current = true
    cancelled.current = false
    setError(null)
    setState('starting')
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        // The same settings the spike recorded with, so the vendor hears what it was tested on.
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
    } catch {
      wanted.current = false
      setState('idle')
      setError('Microphone access was blocked. Allow it in your browser settings, or type.')
      return
    }
    if (!wanted.current) {
      // Released before the mic opened: treat as a tap.
      stream.getTracks().forEach((t) => t.stop())
      setState('idle')
      onDoneRef.current(null)
      return
    }
    const mimeType = FORMATS.find((f) => MediaRecorder.isTypeSupported(f))
    const rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
    const chunks: Blob[] = []
    rec.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data)
    }
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop())
      recorder.current = null
      setState('idle')
      if (cancelled.current) return
      const durationMs = performance.now() - startedAt.current
      if (durationMs < MIN_RECORDING_MS || chunks.length === 0) {
        onDoneRef.current(null)
        return
      }
      onDoneRef.current({ blob: new Blob(chunks, { type: rec.mimeType }), durationMs })
    }
    recorder.current = rec
    startedAt.current = performance.now()
    rec.start()
    setState('recording')
    maxTimer.current = setTimeout(stop, MAX_RECORDING_MS)
  }, [stop])

  return { state, error, start, stop, cancel }
}
