/**
 * How long the learner actually spoke within a push-to-talk recording: from the first moment of
 * voice to the last, pauses in between included. This is what speaking pace is measured against.
 *
 * Why not the recording's length: the clip also holds the silence while the button is held before
 * the first word and after the last. For a 12-word, 5-second turn, 1 second of that dead air turns
 * 144 words per minute into 120, enough to misjudge every learner as slow.
 *
 * Voice is detected by loudness: each frame's RMS level is compared with a fixed threshold. The
 * recorder runs with noise suppression and auto gain, so background noise stays well under it.
 * A single loud frame (a tap on the phone, a click) is not speech: a run must last at least
 * MIN_RUN_FRAMES to count.
 */

/** How often the level is sampled while recording. */
export const FRAME_MS = 50
/** RMS level (0 to 1) at or above which a frame counts as voice. Check this on real phones. */
export const VOICE_RMS = 0.02
/** Consecutive voiced frames needed before they count as speech (100 ms). */
export const MIN_RUN_FRAMES = 2
/** A shorter span is too short to time; it is reported as unknown. */
export const MIN_SPEECH_MS = 500

/** Root-mean-square level of one frame of samples in -1..1. */
export function rms(samples: Float32Array): number {
  if (samples.length === 0) return 0
  let sum = 0
  for (const s of samples) sum += s * s
  return Math.sqrt(sum / samples.length)
}

export class SpeechSpan {
  private first: number | null = null
  private last: number | null = null
  private runStart: number | null = null
  private runFrames = 0

  /** Record one frame's level, `atMs` after the recording started. */
  push(atMs: number, level: number): void {
    if (level < VOICE_RMS) {
      this.runStart = null
      this.runFrames = 0
      return
    }
    if (this.runStart === null) this.runStart = atMs
    this.runFrames += 1
    if (this.runFrames >= MIN_RUN_FRAMES) {
      if (this.first === null) this.first = this.runStart
      this.last = atMs
    }
  }

  /** Milliseconds from the first voice to the end of the last, or null when too little was heard. */
  spanMs(): number | null {
    if (this.first === null || this.last === null) return null
    const span = this.last - this.first + FRAME_MS // the last frame lasts one frame
    return span >= MIN_SPEECH_MS ? Math.round(span) : null
  }
}
