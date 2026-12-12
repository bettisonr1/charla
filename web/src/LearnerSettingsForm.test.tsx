import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import LearnerSettingsForm from './LearnerSettingsForm'
import { stubFetch } from './test/fakes'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('shows the saved level and dialect', async () => {
  stubFetch({ 'GET /settings': { level: 'B2', dialect: 'argentina' } })
  render(<LearnerSettingsForm />)
  expect(await screen.findByRole('radio', { name: 'B2' })).toBeChecked()
  expect(screen.getByRole('radio', { name: 'B1' })).not.toBeChecked()
  expect(screen.getByLabelText('Spanish from')).toHaveValue('argentina')
})

it('saves a new level straight away, keeping the dialect', async () => {
  const fetchMock = stubFetch({
    'GET /settings': { level: 'B1', dialect: 'spain' },
    'PUT /settings': { level: 'A2', dialect: 'spain' },
  })
  render(<LearnerSettingsForm />)
  await userEvent.click(await screen.findByRole('radio', { name: 'A2' }))

  const put = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT')
  expect(JSON.parse(put![1]!.body as string)).toEqual({
    level: 'A2',
    dialect: 'spain',
  })
  await waitFor(() => expect(screen.getByRole('radio', { name: 'A2' })).toBeChecked())
})

it('saves a new dialect, keeping the level', async () => {
  const fetchMock = stubFetch({
    'GET /settings': { level: 'B1', dialect: 'neutral' },
    'PUT /settings': { level: 'B1', dialect: 'mexico' },
  })
  render(<LearnerSettingsForm />)
  await userEvent.selectOptions(await screen.findByLabelText('Spanish from'), 'mexico')

  const put = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT')
  expect(JSON.parse(put![1]!.body as string)).toEqual({
    level: 'B1',
    dialect: 'mexico',
  })
})

it('reverts and says so when saving fails', async () => {
  stubFetch({ 'GET /settings': { level: 'B1', dialect: 'neutral' } }) // no PUT route: 404
  render(<LearnerSettingsForm />)
  await userEvent.click(await screen.findByRole('radio', { name: 'B2' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save your settings.')
  expect(screen.getByRole('radio', { name: 'B1' })).toBeChecked()
})
