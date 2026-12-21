import { useEffect, useState } from 'react'
import { CATEGORY_LABELS, getSummary, type ConversationSummary, type PracticeLine } from './api'

// While the memory sweep is still running, fetch the summary again this often, this many times.
export const PRACTICE_RETRY_MS = 4000
const PRACTICE_RETRIES = 3

function practiceText(line: PracticeLine): string {
  const parts: string[] = []
  parts.push(
    line.correct_uses === 0
      ? 'no correct uses spotted'
      : `used correctly ${line.correct_uses} ${line.correct_uses === 1 ? 'time' : 'times'}`,
  )
  if (line.hits > 0) parts.push(`${line.hits} ${line.hits === 1 ? 'slip' : 'slips'}`)
  return parts.join(', ')
}

export default function Summary({ conversationId }: { conversationId: string }) {
  const [summary, setSummary] = useState<ConversationSummary | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const load = (retriesLeft: number) => {
      getSummary(conversationId)
        .then((s) => {
          if (cancelled) return
          setSummary(s)
          if (s.practice_pending && (s.practice?.length ?? 0) > 0 && retriesLeft > 0) {
            timer = setTimeout(() => load(retriesLeft - 1), PRACTICE_RETRY_MS)
          }
        })
        .catch(() => {
          if (!cancelled) setError('Could not load the summary.')
        })
    }
    load(PRACTICE_RETRIES)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [conversationId])

  const practice = summary?.practice ?? []

  return (
    <main className="summary">
      <header className="summary-header">
        <a href="#" aria-label="Back to conversations">
          ←
        </a>
        <h1>Summary</h1>
      </header>

      {error && <p role="alert">{error}</p>}
      {!summary && !error && <p className="chat-status">Checking your last messages…</p>}

      {summary && (
        <>
          <p className="summary-totals">
            {summary.total_corrections === 0
              ? `No mistakes flagged in ${summary.messages_sent} messages. ¡Muy bien!`
              : `${summary.total_corrections} ${summary.total_corrections === 1 ? 'mistake' : 'mistakes'} in ${summary.messages_sent} messages.`}
          </p>
          {practice.length > 0 && (
            <section className="summary-group summary-practice">
              <h2>Practised</h2>
              <p className="dash-muted">
                {summary.practice_pending
                  ? 'Checking how these went…'
                  : 'This conversation gave you chances to use these.'}
              </p>
              <ul>
                {practice.map((line) => (
                  <li key={line.pattern_id}>
                    <strong>{line.label}</strong>
                    {!summary.practice_pending && <span>: {practiceText(line)}</span>}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {summary.groups.map((group) => (
            <section key={group.category} className="summary-group">
              <h2>
                {CATEGORY_LABELS[group.category]} <span className="count">×{group.count}</span>
              </h2>
              <ul>
                {group.examples.map((ex, i) => (
                  <li key={i}>
                    <p className="summary-you">
                      <del>{ex.sentence}</del>
                    </p>
                    <p className="summary-fix">{ex.corrected_sentence}</p>
                    <p className="summary-why" lang="es">
                      {ex.explanation}
                    </p>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </>
      )}

      <p>
        <a href={`#${conversationId}`}>View the conversation</a>
      </p>
    </main>
  )
}
