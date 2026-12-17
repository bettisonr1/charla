import { vi } from 'vitest'

/** MediaRecorder stand-in: one chunk of audio per recording, delivered on stop(). */
export class FakeMediaRecorder {
  static instances: FakeMediaRecorder[] = []
  static isTypeSupported = (type: string) => type === 'audio/webm;codecs=opus'

  state: 'inactive' | 'recording' = 'inactive'
  mimeType: string
  ondataavailable: ((event: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null

  constructor(_stream: unknown, options?: { mimeType?: string }) {
    this.mimeType = options?.mimeType ?? 'audio/webm'
    FakeMediaRecorder.instances.push(this)
  }

  start() {
    this.state = 'recording'
  }

  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['opus-bytes'], { type: this.mimeType }) })
    this.onstop?.()
  }
}

export class FakeAudioContext {
  static instances: FakeAudioContext[] = []
  /** Microphone level the analyser reports (all samples equal, so this is also the RMS). */
  static level = 0
  /** Called on every analyser read, e.g. to move a fake clock on by one frame. */
  static onFrame: (() => void) | null = null
  state = 'running'
  currentTime = 0
  destination = {}
  started: number[] = [] // start times of scheduled sentences
  decoded = 0

  constructor() {
    FakeAudioContext.instances.push(this)
  }

  resume() {
    this.state = 'running'
    return Promise.resolve()
  }

  decodeAudioData() {
    this.decoded += 1
    return Promise.resolve({ duration: 1.5 })
  }

  createMediaStreamSource() {
    return { connect: () => {}, disconnect: () => {} }
  }

  createAnalyser() {
    return {
      fftSize: 2048,
      getFloatTimeDomainData: (frame: Float32Array) => {
        frame.fill(FakeAudioContext.level)
        FakeAudioContext.onFrame?.()
      },
    }
  }

  createBufferSource() {
    return {
      buffer: null,
      connect: () => {},
      start: (at: number) => this.started.push(at),
      stop: () => {},
      onended: null,
    }
  }
}

/** A controllable clock for performance.now(), so recording lengths are exact. */
export function stubClock() {
  const clock = { now: 1000 }
  vi.spyOn(performance, 'now').mockImplementation(() => clock.now)
  return clock
}

export function stubVoice() {
  FakeMediaRecorder.instances = []
  vi.stubGlobal('MediaRecorder', FakeMediaRecorder)
  vi.stubGlobal('AudioContext', FakeAudioContext)
  const track = { stop: vi.fn() }
  const getUserMedia = vi.fn(() => Promise.resolve({ getTracks: () => [track] }))
  Object.defineProperty(navigator, 'mediaDevices', {
    value: { getUserMedia },
    configurable: true,
  })
  return { getUserMedia, track }
}

export function unstubVoice() {
  Object.defineProperty(navigator, 'mediaDevices', { value: undefined, configurable: true })
}

/** A tiny valid base64 payload for audio events. */
export const AUDIO_B64 = btoa('RIFF')
