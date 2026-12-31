// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { ChatMessage } from '../src/chat/useChat'
import { useCrawl } from '../src/Weight'

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

const answer = (now: Partial<ChatMessage>): ChatMessage => ({ id: 1, role: 'assistant', text: 'هلا', status: 'streaming', ...now })
const show = (message: ChatMessage, on = true, loaded = false) => renderHook((now: { message: ChatMessage }) => useCrawl(now.message, on, loaded), { initialProps: { message } })
const pass = (seconds: number) => act(() => void vi.advanceTimersByTime(seconds * 1000))

test('an answer that stops at its third word is noticed, and a good one ends that', () => {
  const { result, rerender } = show(answer({}))
  pass(15)
  expect(result.current).toBeNull()
  pass(10)
  expect(result.current).toBe(1)
  rerender({ message: answer({ status: 'stopped' }) })
  expect(result.current).toBe(1)
  rerender({ message: answer({ id: 2 }) })
  rerender({ message: answer({ id: 2, text: 'ك'.repeat(80) }) })
  pass(5)
  expect(result.current).toBeNull()
})

test('a few letters now and then are still too slow, and a steady answer is not', () => {
  const { result, rerender } = show(answer({ text: '' }))
  for (let n = 1; n <= 5; n++) {
    rerender({ message: answer({ text: 'ab'.repeat(n) }) })
    pass(5)
  }
  expect(result.current).toBe(1)
  const good = show(answer({ text: '' }))
  for (let n = 1; n <= 12; n++) {
    good.rerender({ message: answer({ text: 'x'.repeat(25 * n) }) })
    pass(5)
  }
  expect(good.result.current).toBeNull()
})

test('a loaded model that brings no first word for a minute is noticed, but not a search', () => {
  const wait = { status: 'thinking', text: '' } as const
  const load = { ...wait, progress: { stage: 'load', done: 0, total: 0 } }
  const [plain, loading, search] = [wait, load, { ...wait, progress: { stage: 'web', done: 0, total: 0 } }].map((now) => show(answer(now), true, true))
  pass(55)
  expect([plain, loading, search].map((item) => item.result.current)).toEqual([null, null, null])
  pass(10)
  expect([plain, loading, search].map((item) => item.result.current)).toEqual([1, 1, null])
})

test('waiting for the disk, other work, and a model in the cloud do not count', () => {
  const waiting = show(answer({ status: 'thinking', text: '' }))
  const cloud = show(answer({}), false)
  pass(90)
  const reading = show(answer({}))
  for (let n = 0; n < 8; n++) {
    reading.rerender({ message: answer({ progress: { stage: 'scan', done: n, total: 9 } }) })
    pass(10)
  }
  expect([waiting, cloud, reading].map((item) => item.result.current)).toEqual([null, null, null])
})
