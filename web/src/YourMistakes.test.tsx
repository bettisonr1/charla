import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { MistakePattern } from './api'
import { stubFetch } from './test/fakes'
import YourMistakes from './YourMistakes'

afterEach(() => vi.unstubAllGlobals())

const pattern = (over: Partial<MistakePattern>): MistakePattern => ({
  id: 'p1',
  label: 'ser vs estar for states',
  rule: 'Use estar for temporary states.',
  category: 'ser_estar',
  status: 'active',
  status_source: 'rule',
  stage: 'working_on',
  hits: 3,
  last_hit_at: '2026-12-10T10:00:00Z',
  correct_uses: 0,
  correct_uses_since_last_hit: 0,
  examples: [
    {
      sentence: 'Yo soy cansado',
      original: 'soy cansado',
      corrected: 'estoy cansado',
      corrected_sentence: 'Yo estoy cansado',
      explanation: '',
    },
  ],
  ...over,
})

const patterns = [
  pattern({}),
  pattern({
    id: 'p2',
    label: 'por vs para',
    stage: 'getting_there',
    correct_uses: 2,
    correct_uses_since_last_hit: 2,
  }),
  pattern({ id: 'p3', label: 'gender of -ma nouns', status: 'mastered', stage: 'fixed' }),
  pattern({ id: 'p4', label: 'hidden one', status: 'dismissed', stage: 'dismissed' }),
]

it('groups patterns by stage and hides dismissed ones', async () => {
  stubFetch({ 'GET /memory/patterns': patterns })
  render(<YourMistakes fallback={<p>old list</p>} />)
  expect(await screen.findByText('Your mistakes')).toBeInTheDocument()
  const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
  expect(headings).toEqual(['Working on 1', 'Getting there 1', 'Fixed 1'])
  expect(screen.getByText('3 slips')).toBeInTheDocument()
  expect(screen.getByText('right in 2 of 3 conversations')).toBeInTheDocument()
  expect(screen.queryByText('hidden one')).toBeNull()
  expect(screen.queryByText('old list')).toBeNull()
})

it('shows the fallback when there are no patterns yet', async () => {
  stubFetch({ 'GET /memory/patterns': [] })
  render(<YourMistakes fallback={<p>old list</p>} />)
  expect(await screen.findByText('old list')).toBeInTheDocument()
})

it('lets the learner mark a pattern fixed', async () => {
  const fetchMock = stubFetch({
    'GET /memory/patterns': [patterns[0]],
    'PATCH /memory/patterns/p1': pattern({
      status: 'mastered',
      status_source: 'learner',
      stage: 'fixed',
    }),
  })
  render(<YourMistakes fallback={null} />)
  const row = await screen.findByRole('button', { name: /ser vs estar/ })
  await userEvent.click(row)
  expect(screen.getByText('Use estar for temporary states.')).toBeInTheDocument()
  expect(screen.getByText('Yo estoy cansado')).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: 'Mark as fixed' }))
  const fixed = await screen.findByRole('heading', { name: 'Fixed 1' })
  expect(fixed).toBeInTheDocument()
  expect(within(screen.getByRole('list')).getByText('you marked this fixed')).toBeInTheDocument()
  const [, init] = fetchMock.mock.calls.at(-1)!
  expect(init?.body).toBe(JSON.stringify({ status: 'mastered' }))
})
