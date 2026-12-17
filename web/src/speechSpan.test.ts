import { expect, it } from 'vitest'
import { FRAME_MS, SpeechSpan, VOICE_RMS, rms } from './speechSpan'

const LOUD = VOICE_RMS * 5
const QUIET = VOICE_RMS / 4

/** Feed one level per frame, starting at 0 ms. */
function span(levels: number[]): number | null {
  const tracker = new SpeechSpan()
  levels.forEach((level, i) => tracker.push(i * FRAME_MS, level))
  return tracker.spanMs()
}

const repeat = (level: number, frames: number) => Array<number>(frames).fill(level)

it('leaves out the silence before the first word and after the last', () => {
  // 1 s of silence, 2 s of voice, 1.5 s of silence.
  expect(span([...repeat(QUIET, 20), ...repeat(LOUD, 40), ...repeat(QUIET, 30)])).toBe(2000)
})

it('keeps the pauses between words', () => {
  // 1 s voice, 0.5 s pause, 1 s voice: the pause is part of how fast you speak.
  expect(span([...repeat(LOUD, 20), ...repeat(QUIET, 10), ...repeat(LOUD, 20)])).toBe(2500)
})

it('ignores a single loud frame such as a tap on the phone', () => {
  const tap = [LOUD, ...repeat(QUIET, 19)]
  expect(span([...tap, ...repeat(LOUD, 20), ...repeat(QUIET, 10), LOUD])).toBe(1000)
})

it('reports nothing when no voice was heard or it was too short to time', () => {
  expect(span(repeat(QUIET, 40))).toBeNull()
  expect(span([...repeat(QUIET, 5), ...repeat(LOUD, 4), ...repeat(QUIET, 5)])).toBeNull()
})

it('measures the RMS level of a frame', () => {
  expect(rms(new Float32Array([0.5, -0.5, 0.5, -0.5]))).toBeCloseTo(0.5)
  expect(rms(new Float32Array([]))).toBe(0)
})
