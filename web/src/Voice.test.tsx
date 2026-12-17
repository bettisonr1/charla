import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Chat from './Chat'
import { FakeWebSocket, stubWebSocket } from './test/fakes'
import {
  AUDIO_B64,
  FakeAudioContext,
  FakeMediaRecorder,
  stubClock,
  stubVoice,
  unstubVoice,
} from './test/voiceFakes'

const detail = (messages: object[] = []) => ({
  id: 'c1',
  scenario: 'En el mercado',
  level: 'B1',
  dialect: 'spain',
  created_at: '2026-12-14T10:00:00Z',
  messages: [
    {
      id: 'm1',
      role: 'assistant',
      content: '¿Qué quieres comprar?',
      created_at: '2026-12-14T10:00:01Z',
    },
    ...messages,
  ],
})

type Route = { status?: number; body: unknown }

/** fetch stub where each route can also fail with a status. */
function stubRoutes(routes: Record<string, Route>) {
  const fetchMock = vi.fn((path: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${path.replace(/^\/api/, '')}`
    const route = routes[key]
    if (!route) return Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({}) })
    const status = route.status ?? 200
    return Promise.resolve({
      ok: status < 400,
      status,
      statusText: String(status),
      json: () => Promise.resolve(route.body),
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

let clock: { now: number }
let voice: ReturnType<typeof stubVoice>

beforeEach(() => {
  localStorage.clear()
  stubWebSocket()
  voice = stubVoice()
  clock = stubClock()
  FakeAudioContext.level = 0
  FakeAudioContext.onFrame = null
  for (const ctx of FakeAudioContext.instances) {
    ctx.started = []
    ctx.decoded = 0
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  unstubVoice()
})

async function openChat(transcribe: Route = { body: { text: 'yo soy muy cansado' } }, messages: object[] = []) {
  const fetchMock = stubRoutes({
    'GET /conversations/c1': { body: detail(messages) },
    'POST /voice/transcribe': transcribe,
  })
  render(<Chat conversationId="c1" />)
  await screen.findByText('En el mercado')
  const socket = FakeWebSocket.instances[0]
  act(() => socket.serverOpen())
  return { socket, fetchMock }
}

/** Hold the mic for `ms`, then release. */
async function speak(ms: number) {
  const mic = screen.getByRole('button', { name: 'Hold to talk' })
  fireEvent.pointerDown(mic, { pointerId: 1 })
  await screen.findByRole('status') // "Grabando…" once the recorder runs
  clock.now += ms
  fireEvent.pointerUp(screen.getByRole('button', { name: 'Recording, release to send' }))
}

const sent = (socket: FakeWebSocket) => socket.sent.map((s) => JSON.parse(s))

it('shows the mic when the box is empty and Send once you type', async () => {
  await openChat()
  expect(screen.getByRole('button', { name: 'Hold to talk' })).toBeEnabled()
  await userEvent.type(screen.getByLabelText('Your message'), 'Hola')
  expect(screen.getByRole('button', { name: 'Send' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Hold to talk' })).not.toBeInTheDocument()
})

it('records, transcribes and sends a spoken message', async () => {
  const { socket, fetchMock } = await openChat()
  await speak(2400)

  await waitFor(() => expect(sent(socket)).toHaveLength(1))
  expect(sent(socket)[0]).toEqual({
    type: 'message',
    content: 'yo soy muy cansado',
    input_mode: 'voice',
    audio_ms: 2400,
    speech_ms: null, // the fake mic was silent, so no speech span could be measured
  })
  const [path, init] = fetchMock.mock.calls.find(([p]) => p === '/api/voice/transcribe')!
  expect(path).toBe('/api/voice/transcribe')
  expect((init!.body as FormData).get('audio')).toBeInstanceOf(Blob)
  expect(FakeMediaRecorder.instances[0].mimeType).toBe('audio/webm;codecs=opus')
  expect(screen.getByText('yo soy muy cansado')).toBeInTheDocument()
  expect(screen.getByRole('img', { name: 'Spoken' })).toBeInTheDocument()
})

it('measures how long you actually spoke, for speaking pace', async () => {
  const { socket } = await openChat()
  FakeAudioContext.level = 0.2 // speaking
  FakeAudioContext.onFrame = () => {
    clock.now += 100 // each level sample is 100 ms of fake time
  }
  const mic = screen.getByRole('button', { name: 'Hold to talk' })
  fireEvent.pointerDown(mic, { pointerId: 1 })
  await screen.findByRole('status')
  await new Promise((r) => setTimeout(r, 400)) // let the level meter sample a few frames
  FakeAudioContext.onFrame = null
  fireEvent.pointerUp(screen.getByRole('button', { name: 'Recording, release to send' }))

  await waitFor(() => expect(sent(socket)).toHaveLength(1))
  const frame = sent(socket)[0]
  expect(frame.speech_ms).toBeGreaterThanOrEqual(500)
  expect(frame.speech_ms).toBeLessThanOrEqual(frame.audio_ms)
})

it('releases the microphone after each recording', async () => {
  await openChat()
  await speak(1000)
  await waitFor(() => expect(voice.track.stop).toHaveBeenCalled())
  expect(voice.getUserMedia).toHaveBeenCalledWith({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  })
})

it('treats a quick tap as a tap, not a message', async () => {
  const { socket, fetchMock } = await openChat()
  await speak(100)
  expect(await screen.findByText('Hold the mic button while you speak.')).toBeInTheDocument()
  expect(sent(socket)).toEqual([])
  expect(fetchMock.mock.calls.some(([p]) => p === '/api/voice/transcribe')).toBe(false)
})

it('shows why transcription failed and sends nothing', async () => {
  const { socket } = await openChat({ status: 422, body: { detail: 'No speech was recognised.' } })
  await speak(1500)
  expect(await screen.findByRole('alert')).toHaveTextContent("Didn't catch that. Try again.")
  expect(sent(socket)).toEqual([])
})

it('explains a blocked microphone', async () => {
  await openChat()
  vi.mocked(navigator.mediaDevices.getUserMedia).mockRejectedValueOnce(new Error('denied'))
  fireEvent.pointerDown(screen.getByRole('button', { name: 'Hold to talk' }), { pointerId: 1 })
  expect(await screen.findByText(/Microphone access was blocked/)).toBeInTheDocument()
})

it('marks spoken messages from the history', async () => {
  await openChat(undefined, [
    {
      id: 'm2',
      role: 'user',
      content: 'quiero dos kilos',
      input_mode: 'voice',
      created_at: '2026-12-14T10:00:02Z',
    },
  ])
  expect(screen.getByRole('img', { name: 'Spoken' })).toBeInTheDocument()
})

it('toggles spoken replies, remembers the choice, and tells the server', async () => {
  const { socket } = await openChat()
  expect(socket.url).not.toMatch(/speech=1/)
  const toggle = screen.getByRole('button', { name: 'Spoken replies' })
  expect(toggle).toHaveAttribute('aria-pressed', 'false')

  await userEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-pressed', 'true')
  expect(sent(socket)).toEqual([{ type: 'speech', enabled: true }])
  expect(localStorage.getItem('charla.speech')).toBe('1')
})

it('asks for speech on connect when it was left on', async () => {
  localStorage.setItem('charla.speech', '1')
  const { socket } = await openChat()
  expect(socket.url).toMatch(/\/ws\?speech=1$/)
})

it('plays reply audio, but drops the interrupted reply after the mic is pressed', async () => {
  const { socket } = await openChat()
  const ctx = () => FakeAudioContext.instances[0]

  act(() => socket.serverSend({ type: 'audio', seq: 0, mime: 'audio/mpeg', data: AUDIO_B64 }))
  await waitFor(() => expect(ctx().started).toHaveLength(1))

  // Pressing the mic interrupts: audio still arriving for the old reply is dropped...
  fireEvent.pointerDown(screen.getByRole('button', { name: 'Hold to talk' }), { pointerId: 1 })
  act(() => socket.serverSend({ type: 'audio', seq: 1, mime: 'audio/mpeg', data: AUDIO_B64 }))
  // ...until the server acknowledges the new message; then the new reply's audio plays.
  act(() => socket.serverSend({ type: 'user_message_saved', id: 'm9' }))
  act(() => socket.serverSend({ type: 'audio', seq: 0, mime: 'audio/mpeg', data: AUDIO_B64 }))
  await waitFor(() => expect(ctx().started).toHaveLength(2))
  expect(ctx().decoded).toBe(2)
})

it('reports the wait from mic release to the first sound', async () => {
  const { socket } = await openChat()
  await speak(1200)
  await waitFor(() => expect(sent(socket)).toHaveLength(1))
  act(() => socket.serverSend({ type: 'user_message_saved', id: 'm2' }))
  clock.now += 900
  act(() => socket.serverSend({ type: 'audio', seq: 0, mime: 'audio/mpeg', data: AUDIO_B64 }))
  await waitFor(() => expect(sent(socket)).toHaveLength(2))
  const timing = sent(socket)[1]
  expect(timing.type).toBe('timing')
  expect(timing.release_to_audio_ms).toBe(920) // 900 ms waiting + 20 ms scheduling margin
})

it('says so when a reply could not be spoken, without an error', async () => {
  const { socket } = await openChat()
  act(() => socket.serverSend({ type: 'audio_unavailable' }))
  expect(screen.getByText("Couldn't speak this reply aloud.")).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
