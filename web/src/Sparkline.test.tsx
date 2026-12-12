import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import Sparkline from './Sparkline'

it('draws one polyline for a continuous series and labels it', () => {
  const { container } = render(<Sparkline values={[1, 2, 3, 2]} label="Ser / estar" />)
  expect(screen.getByRole('img', { name: 'Ser / estar' })).toBeInTheDocument()
  expect(container.querySelectorAll('polyline')).toHaveLength(1)
})

it('breaks the line at a gap and draws a lone point as a dot', () => {
  const { container } = render(<Sparkline values={[1, 2, null, 3, null, 1, 2]} label="x" />)
  expect(container.querySelectorAll('polyline')).toHaveLength(2)
  expect(container.querySelectorAll('circle')).toHaveLength(1)
})

it('draws nothing for an all-gap series and a flat line for all zeros', () => {
  const gaps = render(<Sparkline values={[null, null]} label="x" />)
  expect(gaps.container.querySelectorAll('polyline, circle')).toHaveLength(0)
  const zeros = render(<Sparkline values={[0, 0, 0]} label="y" />)
  const ys = zeros.container.querySelector('polyline')!.getAttribute('points')!
  expect(new Set(ys.split(' ').map((p) => p.split(',')[1])).size).toBe(1)
})
