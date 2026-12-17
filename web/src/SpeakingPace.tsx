import type { Pace, PaceVerdict } from './api'

const VERDICTS: Record<PaceVerdict, { label: string; advice: string }> = {
  slow: {
    label: 'Slow',
    advice:
      "Long pauses are normal at first. Try shorter sentences, and when a word won't come, describe it instead of stopping.",
  },
  a_little_slow: {
    label: 'A little slow',
    advice: "Nearly there. When you're stuck on a word, say it another way rather than pausing.",
  },
  just_right: {
    label: 'Just right',
    advice: 'A comfortable pace for your level.',
  },
  a_little_quick: {
    label: 'A little quick',
    advice: 'Quick for your level. That is fine as long as your mistakes are not going up.',
  },
  quick: {
    label: 'Quick',
    advice: 'Very quick for your level. Slowing down a little often means fewer mistakes.',
  },
}

const SCALE_WIDTH = 300

/**
 * Where your pace sits against the target: the "just right" band, and a marker for you. The
 * scale runs from half the target to 1.6 times it; a pace outside that sits at the edge.
 */
function PaceScale({ pace, wpm }: { pace: Pace; wpm: number }) {
  const lo = pace.target_wpm * 0.5
  const hi = pace.target_wpm * 1.6
  const x = (v: number) => ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * SCALE_WIDTH
  const band = { from: x(pace.just_right_low), to: x(pace.just_right_high) }
  const you = x(wpm)
  return (
    <svg
      className="pace-scale"
      viewBox={`0 -14 ${SCALE_WIDTH} 50`}
      role="img"
      aria-label={`Your pace, ${wpm} words per minute, against just right at ${pace.just_right_low} to ${pace.just_right_high}`}
    >
      <rect x="0" y="6" width={SCALE_WIDTH} height="8" rx="4" className="pace-track" />
      <rect x={band.from} y="6" width={band.to - band.from} height="8" className="pace-band" />
      <text x="2" y="30" className="pace-end">
        slower
      </text>
      <text x={SCALE_WIDTH - 2} y="30" textAnchor="end" className="pace-end">
        quicker
      </text>
      <text x={band.from} y="30" textAnchor="middle" className="pace-tick">
        {pace.just_right_low}
      </text>
      <text x={band.to} y="30" textAnchor="middle" className="pace-tick">
        {pace.just_right_high}
      </text>
      <line x1={you} x2={you} y1="0" y2="20" className="pace-you" />
      <text x={you} y="-4" textAnchor="middle" className="pace-you-label">
        you
      </text>
    </svg>
  )
}

function minutesAndSeconds(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return m === 0 ? `${s} s` : `${m} min ${s} s`
}

/** The speaking pace card. `pace` is null until the learner has used the mic. */
export default function SpeakingPace({ pace }: { pace: Pace | null | undefined }) {
  if (!pace) {
    return (
      <section className="dash-card">
        <h2>Speaking pace</h2>
        <p className="dash-muted">
          Hold the mic in a conversation to speak, and your speaking pace will appear here.
        </p>
      </section>
    )
  }

  // The weeks with enough speech, oldest first; the last four of them are shown as a trend.
  const weekly = pace.weekly_wpm.filter((v): v is number => v !== null).slice(-4)
  return (
    <section className="dash-card dash-pace">
      <h2>Speaking pace</h2>
      {pace.recent_wpm === null || pace.verdict === null ? (
        <p>
          Speak a little more to see your pace: {pace.recent_speech_seconds} s of the 30 s it needs
          in the last two weeks.
        </p>
      ) : (
        <>
          <p className="dash-big">
            {pace.recent_wpm} <span>words per minute</span>
          </p>
          <p>
            <span className={`pace-verdict pace-${pace.verdict}`}>
              {VERDICTS[pace.verdict].label}
            </span>
          </p>
          <PaceScale pace={pace} wpm={pace.recent_wpm} />
          <p>{VERDICTS[pace.verdict].advice}</p>
        </>
      )}
      {weekly.length >= 2 && (
        <p className="pace-trend">
          Week by week: <strong>{weekly.join(' → ')}</strong> words per minute
        </p>
      )}
      <p className="dash-muted">
        Target at {pace.level}: about {pace.target_wpm} words per minute ({pace.just_right_low} to{' '}
        {pace.just_right_high} is just right). Based on{' '}
        {minutesAndSeconds(pace.recent_speech_seconds)} of speech in {pace.recent_clips}{' '}
        {pace.recent_clips === 1 ? 'recording' : 'recordings'} over the last two weeks, pauses
        included.
      </p>
    </section>
  )
}
