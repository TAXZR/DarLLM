// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { useSpeech } from '../src/chat/useSpeech'
import { CoreError, parseStreamLine, type CoreClient } from '../src/core/client'

/** Plays nothing. `end` finishes the piece that is heard. */
const player = { heard: [] as string[], closed: 0, end: () => {} }
class FakeAudio {
  destination = {}
  decodeAudioData = async (data: ArrayBuffer) => new TextDecoder().decode(data)
  createBufferSource = () => {
    const source = { buffer: '', onended: () => {}, connect: () => {}, start: () => void player.heard.push(source.buffer) }
    player.end = () => source.onended()
    return source
  }
  close = async () => void player.closed++
}
beforeEach(() => {
  player.heard = []
  player.closed = 0
  vi.stubGlobal('AudioContext', FakeAudio)
})
afterEach(() => vi.unstubAllGlobals())

const setup = (speak: (part: number) => { audio: string; parts: number }) => {
  const call = vi.fn(async (_: string, params: any) => speak(params.part))
  return { call, ...renderHook(() => useSpeech({ call } as unknown as CoreClient)) }
}

test('pieces are heard in order, and the next one is made meanwhile', async () => {
  const { call, result } = setup((part) => ({ audio: btoa(`p${part}`), parts: 2 }))
  act(() => void result.current.read(7, 'نص'))
  expect(result.current.speech).toEqual({ id: 7, state: 'loading' })
  await waitFor(() => expect(player.heard).toEqual(['p0']))
  expect(result.current.speech?.state).toBe('playing')
  expect(call.mock.calls.map(([, params]) => params.part)).toEqual([0, 1])
  await act(async () => player.end())
  await waitFor(() => expect(player.heard).toEqual(['p0', 'p1']))
  await act(async () => player.end())
  await waitFor(() => expect(result.current.speech).toBeNull())
  expect(call).toHaveBeenCalledTimes(2)
})

test('stopping is silent, and a failure says why', async () => {
  const { result } = setup((part) => {
    if (part) throw new CoreError('voice_failed', 'x')
    return { audio: btoa('p0'), parts: 2 }
  })
  act(() => void result.current.read(1, 'نص'))
  await waitFor(() => expect(player.heard).toEqual(['p0']))
  act(() => result.current.stop())
  expect(player.closed).toBe(1)
  expect(result.current.speech).toBeNull()
  act(() => void result.current.read(2, 'نص'))
  await waitFor(() => expect(player.heard).toHaveLength(2))
  await act(async () => player.end())
  await waitFor(() => expect(result.current.speech).toMatchObject({ id: 2, state: 'failed', error: { code: 'voice_failed' } }))
})

test('a picture arrives as a file of the answer', () => {
  const files = [{ path: '/w/image.png', name: 'image.png' }]
  expect(parseStreamLine(JSON.stringify({ progress: { stage: 'files', done: 1, total: 1, files } }))).toEqual({ type: 'files', files })
})
