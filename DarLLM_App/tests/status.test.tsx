// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { CoreError, type CoreClient, type EngineStatus } from '../src/core/client'
import { useCoreStatus } from '../src/useCoreStatus'

afterEach(() => void vi.useRealTimers())

const fake = (answer: (looked: number) => EngineStatus) => {
  let looked = 0
  return {
    start: async () => {},
    call: async (method: string) => {
      if (method === 'refresh_models') looked++
      return answer(looked)
    },
  } as unknown as CoreClient
}
const none: EngineStatus = { state: 'no_model', model: null }
const some: EngineStatus = { state: 'ready', model: 'qwen3.5:9b • Local' }

test('a model installed a moment ago is found on the first start', async () => {
  const core = fake((looked) => (looked ? some : none))
  const { result } = renderHook(() => useCoreStatus(core))
  await waitFor(() => expect(result.current.status).toEqual({ state: 'ready', engine: 'ready', model: 'qwen3.5:9b' }))
})

test('an engine that opens later is noticed without a restart', async () => {
  vi.useFakeTimers()
  let open = false
  const core = fake(() => (open ? some : { state: 'no_engine', model: null }))
  const { result } = renderHook(() => useCoreStatus(core))
  await act(() => vi.advanceTimersByTimeAsync(0))
  expect(result.current.status).toMatchObject({ engine: 'no_engine', model: null })
  open = true
  await act(() => vi.advanceTimersByTimeAsync(5000))
  expect(result.current.status).toMatchObject({ engine: 'ready', model: 'qwen3.5:9b' })
})

test('Core counts as running before the engines have answered', async () => {
  let answer = (_: EngineStatus) => {}
  const core = {
    start: async () => {},
    call: () => new Promise<EngineStatus>((done) => (answer = done)),
  } as unknown as CoreClient
  const { result } = renderHook(() => useCoreStatus(core))
  await waitFor(() => expect(result.current.running).toBe(true))
  expect(result.current.status.state).toBe('starting')
  await act(async () => answer(some))
  expect(result.current.status.state).toBe('ready')
  act(() => result.current.markLost(new CoreError('core_down', 'x')))
  expect(result.current.running).toBe(false)
})

test('a Core that does not start says why', async () => {
  const core = {
    start: async () => {
      throw new CoreError('core_start_failed', 'x')
    },
  } as unknown as CoreClient
  const { result } = renderHook(() => useCoreStatus(core))
  await waitFor(() => expect(result.current.status).toMatchObject({ state: 'failed', error: { code: 'core_start_failed' } }))
})
