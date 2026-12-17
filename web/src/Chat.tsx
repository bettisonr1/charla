import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type PointerEvent } from 'react'
import { transcribe, type Correction, type ServerEvent } from './api'
import CorrectionSheet from './CorrectionSheet'
import FlaggedText from './FlaggedText'
import { useChat } from './useChat'
import { recordingSupported, useRecorder, type Recording } from './useRecorder'
import { unlockAudio, useSpeechPlayer } from './useSpeechPlayer'

const SPEECH_KEY = 'charla.speech'

/** Whether replies are spoken is a per-device choice (on a train or not), not a learner setting. */
function savedSpeech(): boolean {
  try {
    return localStorage.getItem(SPEECH_KEY) === '1'
  } catch {
    return false
  }
}

function MicIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="currentColor">
      <path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2Z" />
    </svg>
  )
}

function SpeakerIcon({ on }: { on: boolean }) {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="currentColor">
      <path d="M3 9v6h4l5 5V4L7 9H3Z" />
      {on ? (
        <path d="M16.5 12A4.5 4.5 0 0 0 14 7.97v8.05A4.5 4.5 0 0 0 16.5 12ZM14 3.23v2.06a7 7 0 0 1 0 13.42v2.06a9 9 0 0 0 0-17.54Z" />
      ) : (
        <path d="m16 9.4 1.4-1.4 2.1 2.1 2.1-2.1L23 9.4 20.9 11.5l2.1 2.1-1.4 1.4-2.1-2.1-2.1 2.1-1.4-1.4 2.1-2.1L16 9.4Z" />
      )}
    </svg>
  )
}

/** Mounted while recording, so its clock always starts at 0:00. */
function RecordingIndicator() {
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    const began = performance.now()
    const timer = setInterval(() => setElapsed(performance.now() - began), 250)
    return () => clearInterval(timer)
  }, [])
  const seconds = Math.floor(elapsed / 1000)
  return (
    <p className="recording-indicator" role="status">
      <span className="recording-dot" aria-hidden="true" /> Grabando… 0:
      {String(seconds).padStart(2, '0')}
    </p>
  )
}

export default function Chat({ conversationId }: { conversationId: string }) {
  const [speechOn, setSpeechOn] = useState(savedSpeech)
  const [voiceNote, setVoiceNote] = useState<string | null>(null)
  const [transcribing, setTranscribing] = useState(false)
  // From mic press until the server acknowledges the new message, audio still arriving belongs
  // to the reply being interrupted: drop it (docs/phase-5-plan.md, decision 11).
  const muted = useRef(false)
  const releasedAt = useRef<number | null>(null)
  const sendTiming = useRef<(ms: number) => void>(() => {})

  const player = useSpeechPlayer((delayMs) => {
    if (releasedAt.current === null) return
    sendTiming.current(performance.now() - releasedAt.current + delayMs)
    releasedAt.current = null
  })

  function onServerEvent(event: ServerEvent) {
    if (event.type === 'user_message_saved') {
      muted.current = false
      setVoiceNote(null)
    } else if (event.type === 'audio' && !muted.current) {
      player.enqueue(event.data)
    } else if (event.type === 'audio_unavailable') {
      setVoiceNote("Couldn't speak this reply aloud.")
    }
  }

  const {
    scenario,
    level,
    messages,
    streaming,
    status,
    error,
    waitingForReply,
    ended,
    send,
    end,
    setSpeech,
    reportTiming,
    reportError,
  } = useChat(conversationId, { speech: speechOn, onServerEvent })
  useEffect(() => {
    sendTiming.current = reportTiming
  }, [reportTiming])
  const [draft, setDraft] = useState('')
  const [selected, setSelected] = useState<Correction | null>(null)
  const [confirmingEnd, setConfirmingEnd] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)

  async function onRecorded(recording: Recording | null) {
    if (recording === null) {
      setVoiceNote('Hold the mic button while you speak.')
      return
    }
    setTranscribing(true)
    try {
      const text = await transcribe(recording.blob)
      if (!send(text, { audioMs: recording.durationMs, speechMs: recording.speechMs })) {
        reportError('Not connected. Your message was not sent.')
      }
    } catch (e) {
      releasedAt.current = null
      reportError(e instanceof Error ? e.message : 'Speech recognition failed.')
    } finally {
      setTranscribing(false)
    }
  }

  const recorder = useRecorder((recording) => void onRecorded(recording))

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [messages, streaming, waitingForReply, transcribing])

  const flagCount = messages.reduce((n, m) => n + (m.corrections?.length ?? 0), 0)
  const busy = streaming !== '' || waitingForReply || transcribing
  const canSend = status === 'open' && !busy && draft.trim() !== ''
  const canTalk = status === 'open' && !busy
  const showMic = draft.trim() === '' && recordingSupported()
  const recording = recorder.state !== 'idle'

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (canSend && send(draft)) setDraft('')
  }

  async function onEnd() {
    if (await end()) window.location.hash = `${conversationId}/summary`
    else setConfirmingEnd(false)
  }

  function toggleSpeech() {
    unlockAudio()
    const next = !speechOn
    setSpeechOn(next)
    setSpeech(next)
    if (!next) player.stop()
    try {
      localStorage.setItem(SPEECH_KEY, next ? '1' : '0')
    } catch {
      // private mode: the toggle still works for this session
    }
  }

  function press() {
    if (!canTalk) return
    unlockAudio() // a gesture, so the reply can be heard (iOS)
    player.stop()
    muted.current = true
    releasedAt.current = null
    setVoiceNote(null)
    reportError(null)
    void recorder.start()
  }

  function release() {
    if (!recording) return
    releasedAt.current = performance.now()
    recorder.stop()
  }

  function onPointerDown(e: PointerEvent<HTMLButtonElement>) {
    e.preventDefault()
    e.currentTarget.setPointerCapture?.(e.pointerId) // keep the press if the finger drifts
    press()
  }

  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) {
      e.preventDefault()
      press()
    }
  }

  function onKeyUp(e: KeyboardEvent<HTMLButtonElement>) {
    if (e.key === ' ' || e.key === 'Enter') {
      e.preventDefault()
      release()
    }
  }

  const notice = recorder.error ?? voiceNote

  return (
    <div className="chat">
      <header className="chat-header">
        <a href="#" aria-label="Back to conversations">
          ←
        </a>
        <div className="chat-title">
          <p className="chat-scenario">{scenario}</p>
          <p className="chat-sub">
            {level && (
              <span className="level-badge" aria-label={`Level ${level}`}>
                {level}
              </span>
            )}
            {flagCount > 0 && (
              <span>
                {flagCount} {flagCount === 1 ? 'mistake' : 'mistakes'} flagged
              </span>
            )}
          </p>
        </div>
        {!ended && (
          <button
            type="button"
            className="icon-button"
            aria-label="Spoken replies"
            aria-pressed={speechOn}
            title={speechOn ? 'Spoken replies on' : 'Spoken replies off'}
            onClick={toggleSpeech}
          >
            <SpeakerIcon on={speechOn} />
          </button>
        )}
        {ended ? (
          <a href={`#${conversationId}/summary`}>Summary</a>
        ) : (
          <button type="button" className="link-button" onClick={() => setConfirmingEnd(true)}>
            End
          </button>
        )}
      </header>

      {confirmingEnd && !ended && (
        <div className="chat-confirm" role="alertdialog" aria-label="End conversation">
          <span>End this conversation? You can't continue it.</span>
          <button type="button" onClick={onEnd}>
            End conversation
          </button>
          <button type="button" className="link-button" onClick={() => setConfirmingEnd(false)}>
            Keep chatting
          </button>
        </div>
      )}

      <div className="chat-log" role="log" aria-live="polite">
        {messages.map((m) => (
          <p key={m.id} className={`bubble ${m.role}`}>
            {m.input_mode === 'voice' && (
              <span className="voice-tag" role="img" aria-label="Spoken" title="Spoken">
                <MicIcon />
              </span>
            )}
            {m.role === 'user' && m.corrections?.length ? (
              <FlaggedText content={m.content} corrections={m.corrections} onSelect={setSelected} />
            ) : (
              m.content
            )}
          </p>
        ))}
        {transcribing && (
          <p className="bubble user pending" aria-label="Transcribing your message">
            …
          </p>
        )}
        {streaming !== '' && <p className="bubble assistant">{streaming}</p>}
        {waitingForReply && (
          <p className="bubble assistant typing" aria-label="The agent is typing">
            …
          </p>
        )}
        <div ref={endRef} />
      </div>

      {error && (
        <p className="chat-error" role="alert">
          {error}
        </p>
      )}
      {!error && notice && <p className="chat-status">{notice}</p>}
      {!ended && status === 'connecting' && !error && <p className="chat-status">Connecting…</p>}
      {!ended && status === 'closed' && !error && <p className="chat-status">Reconnecting…</p>}

      {ended ? (
        <p className="chat-status">This conversation has ended.</p>
      ) : (
        <form className="chat-input" onSubmit={onSubmit}>
          {recorder.state === 'recording' ? (
            <RecordingIndicator />
          ) : (
            <input
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={showMic ? 'Escribe, o mantén el micro…' : 'Escribe en español…'}
              aria-label="Your message"
              autoComplete="off"
              lang="es"
              maxLength={2000}
            />
          )}
          {showMic ? (
            <button
              type="button"
              className={`mic-button${recording ? ' recording' : ''}`}
              aria-label={recording ? 'Recording, release to send' : 'Hold to talk'}
              disabled={!canTalk && !recording}
              onPointerDown={onPointerDown}
              onPointerUp={release}
              onPointerCancel={recorder.cancel}
              onKeyDown={onKeyDown}
              onKeyUp={onKeyUp}
              onContextMenu={(e) => e.preventDefault()}
            >
              <MicIcon />
            </button>
          ) : (
            <button type="submit" disabled={!canSend}>
              Send
            </button>
          )}
        </form>
      )}

      {selected && <CorrectionSheet correction={selected} onClose={() => setSelected(null)} />}
    </div>
  )
}
