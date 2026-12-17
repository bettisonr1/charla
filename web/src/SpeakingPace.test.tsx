import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { Pace } from './api'
import SpeakingPace from './SpeakingPace'

const pace = (over: Partial<Pace> = {}): Pace => ({
  level: 'B1',
  target_wpm: 110,
  just_right_low: 94,
  just_right_high: 126,
  recent_wpm: 82,
  recent_speech_seconds: 95,
  recent_clips: 14,
  verdict: 'a_little_slow',
  weekly_wpm: [null, null, null, null, 70, null, 78, 82],
  ...over,
})

it('shows the pace, the verdict and where you sit against the target', () => {
  render(<SpeakingPace pace={pace()} />)
  expect(screen.getByText('82')).toBeInTheDocument()
  expect(screen.getByText('A little slow')).toBeInTheDocument()
  expect(screen.getByText(/say it another way/)).toBeInTheDocument()
  expect(
    screen.getByRole('img', {
      name: 'Your pace, 82 words per minute, against just right at 94 to 126',
    }),
  ).toBeInTheDocument()
  expect(screen.getByText(/Target at B1: about 110 words per minute/)).toHaveTextContent(
    '94 to 126 is just right',
  )
  expect(screen.getByText(/1 min 35 s of speech in 14 recordings/)).toBeInTheDocument()
  expect(screen.getByText('70 → 78 → 82')).toBeInTheDocument() // weeks with enough speech
})

it('says when there is not yet enough speech for a verdict', () => {
  const quiet = pace({
    recent_wpm: null,
    verdict: null,
    recent_speech_seconds: 12,
    weekly_wpm: Array(8).fill(null),
  })
  render(<SpeakingPace pace={quiet} />)
  expect(screen.getByText(/12 s of the 30 s it needs/)).toBeInTheDocument()
  expect(screen.queryByText('words per minute')).not.toBeInTheDocument()
  expect(screen.queryByText(/Week by week/)).not.toBeInTheDocument()
})

it('invites you to use the mic before any speech has been timed', () => {
  render(<SpeakingPace pace={null} />)
  expect(screen.getByText(/Hold the mic in a conversation/)).toBeInTheDocument()
})

it('names each verdict in plain words', () => {
  const { rerender } = render(
    <SpeakingPace pace={pace({ verdict: 'just_right', recent_wpm: 110 })} />,
  )
  expect(screen.getByText('Just right')).toBeInTheDocument()
  rerender(<SpeakingPace pace={pace({ verdict: 'quick', recent_wpm: 160 })} />)
  expect(screen.getByText('Quick')).toBeInTheDocument()
  expect(screen.getByText(/Slowing down a little/)).toBeInTheDocument()
})
