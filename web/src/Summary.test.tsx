import { render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Summary, { PRACTICE_RETRY_MS } from './Summary'
import { stubFetch } from './test/fakes'

afterEach(() => vi.unstubAllGlobals())

const base = { conversation_id: 'c1', ended_at: '2026-11-04T10:00:00Z', messages_sent: 3 }

it('lists mistakes by category with the corrected sentence', async () => {
  stubFetch({
    'GET /conversations/c1/summary': {
      ...base,
      total_corrections: 3,
      groups: [
        {
          category: 'ser_estar',
          count: 2,
          examples: [
            {
              sentence: 'Yo soy cansado',
              original: 'soy cansado',
              corrected: 'estoy cansado',
              corrected_sentence: 'Yo estoy cansado',
              explanation: 'Usamos "estar" para estados.',
            },
          ],
        },
        { category: 'gender_agreement', count: 1, examples: [] },
      ],
    },
  })
  render(<Summary conversationId="c1" />)
  expect(await screen.findByText('3 mistakes in 3 messages.')).toBeInTheDocument()
  const headings = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
  expect(headings).toEqual(['Ser / estar ×2', 'Gender agreement ×1'])
  expect(screen.getByText('Yo soy cansado')).toBeInTheDocument()
  expect(screen.getByText('Yo estoy cansado')).toBeInTheDocument()
})

it('celebrates a clean conversation', async () => {
  stubFetch({
    'GET /conversations/c1/summary': { ...base, total_corrections: 0, groups: [] },
  })
  render(<Summary conversationId="c1" />)
  expect(await screen.findByText(/No mistakes flagged in 3 messages/)).toBeInTheDocument()
})

it('shows an error when the summary cannot load', async () => {
  stubFetch({})
  render(<Summary conversationId="c1" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the summary.')
})

it('shows what was practised, and checks again while the sweep is still running', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const line = { pattern_id: 'p1', label: 'ser vs estar', correct_uses: 0, hits: 0 }
  const pending = {
    ...base,
    total_corrections: 0,
    groups: [],
    practice: [line],
    practice_pending: true,
  }
  const fetchMock = stubFetch({ 'GET /conversations/c1/summary': pending })
  render(<Summary conversationId="c1" />)
  expect(await screen.findByText('Checking how these went…')).toBeInTheDocument()

  stubFetch({
    'GET /conversations/c1/summary': {
      ...pending,
      practice: [{ ...line, correct_uses: 2, hits: 1 }],
      practice_pending: false,
    },
  })
  await vi.advanceTimersByTimeAsync(PRACTICE_RETRY_MS)
  expect(await screen.findByText(': used correctly 2 times, 1 slip')).toBeInTheDocument()
  expect(fetchMock).toHaveBeenCalledTimes(1)
  vi.useRealTimers()
})
