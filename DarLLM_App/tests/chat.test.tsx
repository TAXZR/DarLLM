// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { useChat } from '../src/chat/useChat'
import { CoreError, type ChatRequest, type CoreClient, type StreamEvent } from '../src/core/client'

type Script = (request: ChatRequest, emit: (event: StreamEvent) => void, signal: AbortSignal) => Promise<void>

function fakeCore(script: Script) {
  const requests: ChatRequest[] = []
  const calls: string[] = []
  const core = {
    start: async () => {},
    call: async (method: string, params?: { conversation_id?: string }) => {
      calls.push(method)
      if (method === 'new_chat') return { conversation_id: 'c1' }
      if (method === 'conversations') return { conversations: [] }
      const id = params?.conversation_id
      return {
        conversation: {
          messages: [
            { role: 'user', content: `سؤال ${id}`, files: [{ path: `/w/${id}.pdf`, name: `${id}.pdf` }] },
            { role: 'system', content: 'x' },
            { role: 'assistant', content: `جواب ${id}` },
          ],
        },
      }
    },
    stream: async (request: ChatRequest, emit: (event: StreamEvent) => void, signal: AbortSignal) => {
      requests.push(structuredClone(request))
      await script(request, emit, signal)
    },
    discardAttachments: vi.fn(async () => {}),
    keepAttachments: vi.fn(async () => {}),
  } as unknown as CoreClient
  return { core, requests, calls }
}

const request = { capability_id: 'skill:file_ingest', confirmation_id: 'abc', description: '', arguments: { path: 'a.pdf' } }
const file = { path: '/w/a.pdf', name: 'a.pdf' }

test('a new chat is created once and chunks join in order', async () => {
  const { core, calls } = fakeCore(async (_r, emit) => {
    emit({ type: 'chunk', text: 'أهلًا ' })
    emit({ type: 'chunk', text: 'طلال' })
    emit({ type: 'done', cut: false })
  })
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('هلا')))
  await act(async () => void (await result.current.send('ثاني')))
  expect(result.current.messages.map((m) => m.text)).toEqual(['هلا', 'أهلًا طلال', 'ثاني', 'أهلًا طلال'])
  expect(calls.filter((c) => c === 'new_chat')).toHaveLength(1)
  expect(result.current.busy).toBe(false)
})

test('approval resends the same message with the exact confirmation id', async () => {
  const { core, requests } = fakeCore(async (r, emit) => {
    if (r.confirmed.length) emit({ type: 'chunk', text: 'تم' })
    else {
      emit({ type: 'chunk', text: 'لحظة' })
      emit({ type: 'confirm', request })
    }
  })
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('أضف الملف', [file])))
  expect(result.current.messages[1]!.status).toBe('confirm')
  expect(result.current.busy).toBe(true)
  await act(async () => result.current.answer(true))
  expect(requests).toEqual([
    { conversationId: 'c1', message: 'أضف الملف', attachments: ['/w/a.pdf'], confirmed: [], mode: 'auto' },
    { conversationId: 'c1', message: 'أضف الملف', attachments: ['/w/a.pdf'], confirmed: ['abc'], mode: 'auto' },
  ])
  expect(result.current.messages[1]).toMatchObject({ status: 'done', text: 'تم' })
  // A sent file stays, so it can be opened from the conversation.
  expect(core.keepAttachments).toHaveBeenCalledWith(['/w/a.pdf'])
  expect(core.discardAttachments).not.toHaveBeenCalled()
})

test('refusing never contacts Core again', async () => {
  const { core, requests } = fakeCore(async (_r, emit) => emit({ type: 'confirm', request }))
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('أضف')))
  await act(async () => result.current.answer(false))
  expect(requests).toHaveLength(1)
  expect(result.current.messages[1]!.status).toBe('denied')
  expect(result.current.busy).toBe(false)
})

test('stop keeps the partial answer and unlocks', async () => {
  const { core } = fakeCore(async (_r, emit, signal) => {
    emit({ type: 'chunk', text: 'نص' })
    await new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()))
  })
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('هلا')))
  expect(await result.current.send('ثاني')).toBe(false)
  await act(async () => result.current.stop())
  expect(result.current.messages[1]).toMatchObject({ status: 'stopped', text: 'نص' })
  expect(result.current.busy).toBe(false)
})

test('a failure is shown on the message and unlocks', async () => {
  const { core } = fakeCore(async () => {
    throw new CoreError('core_down', 'x')
  })
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('هلا')))
  expect(result.current.messages[1]!.error!.code).toBe('core_down')
  expect(result.current.busy).toBe(false)
})

test('a message names the conversation on screen, even after Core restarted', async () => {
  const { core, requests, calls } = fakeCore(async (_r, emit) => emit({ type: 'done', cut: false }))
  const { result, rerender } = renderHook(({ ready }) => useChat(core, ready), { initialProps: { ready: true } })
  await act(async () => void (await result.current.open('c9')))
  await act(async () => rerender({ ready: false }))
  await act(async () => rerender({ ready: true }))
  await act(async () => void (await result.current.send('كمل')))
  expect(requests.map((r) => r.conversationId)).toEqual(['c9'])
  expect(calls).not.toContain('new_chat')
})

test('opening a conversation loads its history', async () => {
  const { core, requests } = fakeCore(async () => {})
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.open('c9')))
  expect(result.current.currentId).toBe('c9')
  expect(result.current.messages.map((m) => m.text)).toEqual(['سؤال c9', 'جواب c9'])
  expect(result.current.messages[0]!.attachments).toEqual([{ path: '/w/c9.pdf', name: 'c9.pdf' }])
  // Another conversation replaces it, and the next message goes there.
  await act(async () => void (await result.current.open('c2')))
  expect(result.current.messages.map((m) => m.text)).toEqual(['سؤال c2', 'جواب c2'])
  await act(async () => void (await result.current.send('كمل')))
  expect(requests.at(-1)!.conversationId).toBe('c2')
})

test('an answer that ran out of room says so', async () => {
  const { core } = fakeCore(async (_r, emit) => {
    emit({ type: 'chunk', text: 'نص' })
    emit({ type: 'done', cut: true })
  })
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('هلا')))
  expect(result.current.messages[1]).toMatchObject({ status: 'done', cut: true })
})

test.each([
  ['no_model', 0],
  ['runtime_unavailable', 1],
])('after %s the attached file is kept %i times', async (code, times) => {
  const { core } = fakeCore(async () => {
    throw new CoreError(code, 'x')
  })
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.send('هلا', [file])))
  expect(core.keepAttachments).toHaveBeenCalledTimes(times)
})
