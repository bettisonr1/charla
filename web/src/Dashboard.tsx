import { useEffect, useState } from 'react'
import {
  CATEGORY_LABELS,
  getDashboard,
  type CategoryTrend,
  type Dashboard as DashboardData,
  type Direction,
} from './api'
import Sparkline from './Sparkline'
import TabBar from './TabBar'
import YourMistakes from './YourMistakes'

const DIRECTION: Record<Direction, { arrow: string; text: string }> = {
  up: { arrow: '↑', text: 'more mistakes lately' },
  down: { arrow: '↓', text: 'fewer mistakes lately' },
  flat: { arrow: '→', text: 'steady' },
}

function formatRate(rate: number | null): string {
  return rate === null ? '–' : rate.toFixed(1)
}

function CategoryRow({ trend }: { trend: CategoryTrend }) {
  const [open, setOpen] = useState(false)
  const name = CATEGORY_LABELS[trend.category]
  const direction = trend.direction ? DIRECTION[trend.direction] : null
  return (
    <li className="dash-category">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="dash-category-name">{name}</span>
        {trend.weekly_rates ? (
          <Sparkline values={trend.weekly_rates} label={`${name}, last 8 weeks`} />
        ) : (
          <span className="dash-muted">not enough data</span>
        )}
        <span className="dash-category-rate">{formatRate(trend.this_week_rate)}</span>
        {direction && (
          <span className="dash-direction" title={direction.text}>
            <span aria-hidden="true">{direction.arrow}</span>
            <span className="visually-hidden">{direction.text}</span>
          </span>
        )}
      </button>
      {open && (
        <ul className="dash-examples">
          {trend.examples.map((ex, i) => (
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
      )}
    </li>
  )
}

function Headline({ data }: { data: DashboardData }) {
  const { this_week_rate, change_pct, words_this_week } = data.headline
  let comparison = 'No earlier week to compare with yet.'
  if (change_pct !== null) {
    const size = Math.abs(Math.round(change_pct))
    comparison =
      size === 0
        ? 'About the same as last week.'
        : `${change_pct < 0 ? '↓' : '↑'} ${size}% ${change_pct < 0 ? 'fewer' : 'more'} than last week.`
  }
  return (
    <section className="dash-card dash-headline">
      <h2>This week</h2>
      {this_week_rate === null ? (
        <p>No checked messages this week yet.</p>
      ) : (
        <>
          <p className="dash-big">
            {formatRate(this_week_rate)} <span>mistakes per 100 words</span>
          </p>
          <p>{comparison}</p>
          <p className="dash-muted">{words_this_week} words checked.</p>
        </>
      )}
    </section>
  )
}

export default function Dashboard() {
  const [data, setData] = useState<DashboardData | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getDashboard()
      .then(setData)
      .catch(() => setError('Could not load your progress.'))
  }, [])

  const hasData = data !== null && data.weeks.some((w) => w.words > 0)
  const busiest = data ? Math.max(1, ...data.weeks.map((w) => w.conversations)) : 1

  return (
    <main className="dashboard with-tabbar">
      <header className="summary-header">
        <h1>Your progress</h1>
      </header>

      {error && <p role="alert">{error}</p>}
      {!data && !error && <p className="chat-status">Loading…</p>}

      {data && !hasData && (
        <p className="dash-card">
          Nothing to show yet. Chat for a bit and your progress will appear here.
        </p>
      )}

      {data && hasData && (
        <>
          <Headline data={data} />

          <YourMistakes
            fallback={
              data.recurring.length > 0 && (
                <section className="dash-card">
                  <h2>Mistakes you keep making</h2>
                  <ul className="dash-recurring">
                    {data.recurring.map((r) => (
                      <li key={`${r.original}→${r.corrected}`}>
                        <p>
                          <del>{r.original}</del> → <strong>{r.corrected}</strong>{' '}
                          <span className="count">×{r.count}</span>
                        </p>
                        <p className="summary-fix">{r.example_sentence}</p>
                      </li>
                    ))}
                  </ul>
                </section>
              )
            }
          />

          <section className="dash-card">
            <h2>By type of mistake</h2>
            <p className="dash-muted">Mistakes per 100 words this week, with the last 8 weeks.</p>
            {data.categories.length === 0 ? (
              <p>No mistakes flagged in the last 8 weeks. ¡Muy bien!</p>
            ) : (
              <ul className="dash-category-list">
                {data.categories.map((c) => (
                  <CategoryRow key={c.category} trend={c} />
                ))}
              </ul>
            )}
          </section>

          <section className="dash-card">
            <h2>Practice</h2>
            <p className="dash-muted">Conversations per week, oldest first.</p>
            <ol className="dash-weeks" aria-label="Conversations per week, oldest first">
              {data.weeks.map((w) => (
                <li key={w.week_start} title={`Week of ${w.week_start}`}>
                  <span
                    className="dash-bar"
                    style={{ height: `${(w.conversations / busiest) * 100}%` }}
                  />
                  <span className="dash-weeks-count">{w.conversations}</span>
                </li>
              ))}
            </ol>
          </section>

          {data.recent.length > 0 && (
            <section className="dash-card">
              <h2>Recent conversations</h2>
              <ul className="conversation-list">
                {data.recent.map((c) => (
                  <li key={c.id}>
                    <a href={c.ended_at ? `#${c.id}/summary` : `#${c.id}`}>{c.scenario}</a>
                    <span className="dash-muted">
                      {c.messages_sent} messages, {c.corrections}{' '}
                      {c.corrections === 1 ? 'mistake' : 'mistakes'}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
      <TabBar current="progress" />
    </main>
  )
}
