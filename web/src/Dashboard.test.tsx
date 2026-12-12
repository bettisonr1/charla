import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { Dashboard as DashboardData } from './api'
import Dashboard from './Dashboard'
import { stubFetch } from './test/fakes'

afterEach(() => vi.unstubAllGlobals())

const weeks = Array.from({ length: 8 }, (_, i) => ({
  week_start: `2026-10-${12 + i * 7 > 31 ? '01' : 12 + i * 7}`,
  conversations: i % 3,
  messages_sent: 4,
  corrections: 2,
  words: 40,
}))

const data: DashboardData = {
  generated_at: '2026-12-02T12:00:00Z',
  window_weeks: 8,
  headline: { this_week_rate: 5, last_week_rate: 10, change_pct: -50, words_this_week: 60 },
  categories: [
    {
      category: 'ser_estar',
      total: 9,
      this_week_rate: 3.3,
      weekly_rates: [null, 4, 6, 5, 4, 3, 2, 3.3],
      direction: 'down',
      examples: [
        {
          sentence: 'Yo soy cansado',
          original: 'soy',
          corrected: 'estoy',
          corrected_sentence: 'Yo estoy cansado',
          explanation: 'Usamos "estar" para estados.',
        },
      ],
    },
    {
      category: 'spelling',
      total: 2,
      this_week_rate: null,
      weekly_rates: null,
      direction: null,
      examples: [],
    },
  ],
  recurring: [
    {
      original: 'soy',
      corrected: 'estoy',
      category: 'ser_estar',
      count: 4,
      example_sentence: 'Yo estoy cansado',
    },
  ],
  weeks,
  recent: [
    {
      id: 'c1',
      scenario: 'Pedir café',
      created_at: '2026-12-01T10:00:00Z',
      ended_at: '2026-12-01T10:20:00Z',
      messages_sent: 6,
      corrections: 1,
    },
    {
      id: 'c2',
      scenario: 'En el médico',
      created_at: '2026-12-02T10:00:00Z',
      ended_at: null,
      messages_sent: 2,
      corrections: 0,
    },
  ],
}

it('shows the headline, category trends, recurring mistakes and recent conversations', async () => {
  stubFetch({ 'GET /dashboard': data })
  render(<Dashboard />)
  expect(await screen.findByText(/50% fewer than last week/)).toBeInTheDocument()
  expect(screen.getByText('5.0')).toBeInTheDocument()

  const ser = screen.getByRole('button', { name: /Ser \/ estar/ })
  expect(within(ser).getByRole('img', { name: 'Ser / estar, last 8 weeks' })).toBeInTheDocument()
  expect(within(ser).getByText('fewer mistakes lately')).toBeInTheDocument()

  const spelling = screen.getByRole('button', { name: /Spelling/ })
  expect(within(spelling).getByText('not enough data')).toBeInTheDocument()

  expect(screen.getByText('Mistakes you keep making')).toBeInTheDocument()
  expect(screen.getByText('×4')).toBeInTheDocument()

  expect(screen.getByRole('link', { name: 'Pedir café' })).toHaveAttribute('href', '#c1/summary')
  expect(screen.getByRole('link', { name: 'En el médico' })).toHaveAttribute('href', '#c2')
})

it('expands a category to show example sentences', async () => {
  stubFetch({ 'GET /dashboard': data })
  render(<Dashboard />)
  const row = await screen.findByRole('button', { name: /Ser \/ estar/ })
  expect(row).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByText('Usamos "estar" para estados.')).toBeNull()
  await userEvent.click(row)
  expect(row).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('Yo soy cansado')).toBeInTheDocument()
  expect(screen.getByText('Usamos "estar" para estados.')).toBeInTheDocument()
})

it('shows an empty state when nothing has been checked yet', async () => {
  const empty: DashboardData = {
    ...data,
    headline: { this_week_rate: null, last_week_rate: null, change_pct: null, words_this_week: 0 },
    categories: [],
    recurring: [],
    recent: [],
    weeks: weeks.map((w) => ({ ...w, words: 0, conversations: 0, corrections: 0 })),
  }
  stubFetch({ 'GET /dashboard': empty })
  render(<Dashboard />)
  expect(await screen.findByText(/Nothing to show yet/)).toBeInTheDocument()
  expect(screen.queryByText('By type of mistake')).toBeNull()
})

it('reports an error when the API is unreachable', async () => {
  stubFetch({})
  render(<Dashboard />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your progress.')
})
