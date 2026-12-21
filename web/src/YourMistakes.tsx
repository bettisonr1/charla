import { useEffect, useState, type ReactNode } from 'react'
import {
  listPatterns,
  setPatternStatus,
  type MistakePattern,
  type PatternStage,
  type PatternStatus,
} from './api'

// The rule behind "Fixed" lives in the API (api/app/memory.py); keep this copy in step with it.
const MASTERY_CONVERSATIONS = 3

const GROUPS: { stage: PatternStage; title: string }[] = [
  { stage: 'working_on', title: 'Working on' },
  { stage: 'getting_there', title: 'Getting there' },
  { stage: 'fixed', title: 'Fixed' },
]

function progress(p: MistakePattern): string {
  if (p.stage === 'fixed') return p.status_source === 'learner' ? 'you marked this fixed' : 'fixed'
  if (p.stage === 'getting_there') {
    const n = p.correct_uses_since_last_hit
    return `right in ${n} of ${MASTERY_CONVERSATIONS} conversations`
  }
  return `${p.hits} ${p.hits === 1 ? 'slip' : 'slips'}`
}

function PatternRow({
  pattern,
  onChange,
}: {
  pattern: MistakePattern
  onChange: (status: PatternStatus) => Promise<void>
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const act = (status: PatternStatus) => async () => {
    setBusy(true)
    try {
      await onChange(status)
    } finally {
      setBusy(false)
    }
  }
  return (
    <li className="dash-pattern">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="dash-pattern-label">{pattern.label}</span>
        <span className="dash-muted">{progress(pattern)}</span>
      </button>
      {open && (
        <div className="dash-pattern-detail">
          <p>{pattern.rule}</p>
          {pattern.examples.length > 0 && (
            <ul className="dash-examples">
              {pattern.examples.map((ex, i) => (
                <li key={i}>
                  <p className="summary-you">
                    <del>{ex.sentence}</del>
                  </p>
                  <p className="summary-fix">{ex.corrected_sentence}</p>
                </li>
              ))}
            </ul>
          )}
          <div className="dash-pattern-actions">
            {pattern.stage === 'fixed' ? (
              <button type="button" disabled={busy} onClick={act('active')}>
                Still working on it
              </button>
            ) : (
              <button type="button" disabled={busy} onClick={act('mastered')}>
                Mark as fixed
              </button>
            )}
            <button type="button" disabled={busy} onClick={act('dismissed')}>
              Not a mistake
            </button>
          </div>
        </div>
      )}
    </li>
  )
}

/** The profile section: what you keep getting wrong, and what you've stopped getting wrong.
 *  Shows `fallback` (the older exact-match list) until there are patterns to show. */
export default function YourMistakes({ fallback }: { fallback: ReactNode }) {
  const [patterns, setPatterns] = useState<MistakePattern[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    listPatterns()
      .then(setPatterns)
      .catch(() => setPatterns([]))
  }, [])

  const visible = (patterns ?? []).filter((p) => p.stage !== 'dismissed')
  if (visible.length === 0) return <>{fallback}</>

  const change = async (id: string, status: PatternStatus) => {
    setError(null)
    try {
      const updated = await setPatternStatus(id, status)
      setPatterns((ps) => (ps ?? []).map((p) => (p.id === id ? updated : p)))
    } catch {
      setError('Could not save that. Try again.')
    }
  }

  return (
    <section className="dash-card">
      <h2>Your mistakes</h2>
      <p className="dash-muted">
        Your conversations quietly give you chances to practise these. Tap one for details.
      </p>
      {error && <p role="alert">{error}</p>}
      {GROUPS.map(({ stage, title }) => {
        const items = visible.filter((p) => p.stage === stage)
        if (items.length === 0) return null
        return (
          <div key={stage} className="dash-pattern-group">
            <h3>
              {title} <span className="count">{items.length}</span>
            </h3>
            <ul className="dash-pattern-list">
              {items.map((p) => (
                <PatternRow key={p.id} pattern={p} onChange={(s) => change(p.id, s)} />
              ))}
            </ul>
          </div>
        )
      })}
    </section>
  )
}
