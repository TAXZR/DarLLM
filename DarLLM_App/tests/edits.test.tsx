// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { Message } from '../src/chat/Message'
import { useChat, type ChatMessage } from '../src/chat/useChat'
import { CoreError, type ChatRequest, type CoreClient, type StoredMessage, type StreamEvent } from '../src/core/client'
import { Sidebar } from '../src/Sidebar'

afterEach(cleanup)

/** Keeps one conversation as Core does. `refuse` fails an answer before anything is stored. */
function fakeCore(stored: StoredMessage[] = []) {
  const state = { stored, refuse: '', down: false, requests: [] as ChatRequest[], calls: [] as [string, unknown][] }
  const core = {
    start: async () => {},
    call: async (method: string, params: unknown) => {
      state.calls.push([method, params])
      if (state.down) throw new CoreError('core_down', 'x')
      if (method === 'new_chat') return { conversation_id: 'c1' }
      if (method === 'conversations') return { conversations: [] }
      return { conversation: { messages: structuredClone(state.stored) } }
    },
    stream: async (request: ChatRequest, emit: (event: StreamEvent) => void) => {
      state.requests.push(structuredClone(request))
      if (state.refuse) throw new CoreError(state.refuse, 'x')
      const question: StoredMessage = { role: 'user', content: request.message }
      if (request.edit) {
        const places = state.stored.flatMap((m, at) => (m.role === 'user' ? [at] : []))
        const [old] = state.stored.splice(places[request.edit.question]!)
        const count = old!.versions?.count ?? 1
        question.versions = { at: count, count: count + 1 }
      }
      state.stored.push(question, { role: 'assistant', content: `رد ${request.message}` })
      emit({ type: 'chunk', text: `رد ${request.message}` })
      emit({ type: 'done', cut: false })
    },
    keepAttachments: async () => {},
  } as unknown as CoreClient
  return { core, state }
}
const talk = (): StoredMessage[] => [
  { role: 'user', content: 'أ' },
  { role: 'assistant', content: 'رد أ' },
  { role: 'user', content: 'ب', files: [{ path: '/w/b.pdf', name: 'b.pdf' }] },
  { role: 'assistant', content: 'رد ب' },
  { role: 'user', content: 'ت' },
]
async function opened(stored = talk()) {
  const { core, state } = fakeCore(stored)
  const { result } = renderHook(() => useChat(core, true))
  await act(async () => void (await result.current.open('c9')))
  return { state, chat: result, texts: () => result.current.messages.map((m) => m.text) }
}

test('an edited question takes its place, keeps its files and can be edited again', async () => {
  const { state, chat, texts } = await opened()
  await act(() => chat.current.edit(chat.current.messages[2]!.id, ' ب2 '))
  expect(state.requests).toEqual([{ conversationId: 'c9', message: 'ب2', attachments: [], confirmed: [], mode: 'auto', edit: { question: 1, text: 'ب' } }])
  expect(texts()).toEqual(['أ', 'رد أ', 'ب2', 'رد ب2'])
  expect(chat.current.messages[2]).toMatchObject({ versions: { at: 1, count: 2 }, attachments: [{ name: 'b.pdf' }] })
  await act(() => chat.current.edit(chat.current.messages[2]!.id, 'ب3'))
  expect(state.requests[1]!.edit).toEqual({ question: 1, text: 'ب2' })
  expect(chat.current.messages[2]!.versions).toEqual({ at: 2, count: 3 })
  expect(chat.current.busy).toBe(false)
})

test.each([false, true])('an edit that is refused brings back what was there, with the new words (Core gone: %s)', async (down) => {
  const { state, chat, texts } = await opened()
  state.refuse = 'no_model'
  state.down = down
  // The same words again are an edit too, so equal words do not mean that it arrived.
  for (const words of ['ب2', 'ب']) {
    await act(() => chat.current.edit(chat.current.messages[2]!.id, words))
    expect(texts()).toEqual(['أ', 'رد أ', 'ب', 'رد ب', 'ت'])
    expect(chat.current.messages[2]!.retry).toMatchObject({ text: words, error: { code: 'no_model' } })
  }
  expect(chat.current.busy).toBe(false)
})

test('a question that never arrived does not count, and is sent again in full', async () => {
  const { state, chat, texts } = await opened()
  state.refuse = 'no_model'
  await act(async () => void (await chat.current.send('ضاعت', [{ path: '/w/x.png', name: 'x.png' }], 'image:wide')))
  expect(chat.current.messages.at(-2)).toMatchObject({ unsent: true })
  state.refuse = ''
  await act(async () => void (await chat.current.send('ث')))
  await act(() => chat.current.edit(chat.current.messages.at(-2)!.id, 'ث2'))
  expect(state.requests.at(-1)!.edit).toEqual({ question: 3, text: 'ث' })
  await act(async () => void (await chat.current.edit(chat.current.messages.find((m) => m.unsent)!.id, 'ضاعت')))
  expect(state.requests.at(-1)).toMatchObject({ message: 'ضاعت', mode: 'image:wide', attachments: ['/w/x.png'] })
  expect(state.requests.at(-1)!.edit).toBeUndefined()
  expect(texts()).toEqual(['أ', 'رد أ', 'ب', 'رد ب', 'ت', 'ث2', 'رد ث2', 'ضاعت', 'رد ضاعت'])
})

test('another version is asked for by its place, and the conversation is read again', async () => {
  const { state, chat, texts } = await opened()
  await act(() => chat.current.edit(chat.current.messages[2]!.id, 'ب2'))
  state.stored = talk()
  await act(() => chat.current.showVersion(chat.current.messages[2]!.id, 0))
  expect(state.calls).toContainEqual(['show_version', { conversation_id: 'c9', question: 1, text: 'ب2', version: 0 }])
  expect(texts()).toEqual(['أ', 'رد أ', 'ب', 'رد ب', 'ت'])
})

function show(message: Partial<ChatMessage>, busy = false) {
  const calls = { onEdit: vi.fn(), onVersion: vi.fn() }
  render(<Message message={{ id: 1, role: 'user', text: 'هلا', status: 'done', ...message }} calm busy={busy} onAnswer={vi.fn()} onView={vi.fn()} onSteps={vi.fn()} onSpeak={vi.fn()} onEditing={vi.fn()} {...calls} />)
  return calls
}

test('the pen opens the words, Enter sends them and Escape leaves them', () => {
  const { onEdit } = show({})
  const edit = () => fireEvent.click(screen.getByLabelText('عدل الرسالة'))
  edit()
  fireEvent.change(screen.getByLabelText('نص الرسالة'), { target: { value: 'أهلين' } })
  fireEvent.keyDown(screen.getByLabelText('نص الرسالة'), { key: 'Escape' })
  expect(screen.getByText('هلا')).toBeTruthy()
  edit()
  expect(screen.getByLabelText<HTMLTextAreaElement>('نص الرسالة').value).toBe('هلا')
  fireEvent.change(screen.getByLabelText('نص الرسالة'), { target: { value: 'أهلين' } })
  fireEvent.keyDown(screen.getByLabelText('نص الرسالة'), { key: 'Enter', shiftKey: true })
  expect(onEdit).not.toHaveBeenCalled()
  fireEvent.keyDown(screen.getByLabelText('نص الرسالة'), { key: 'Enter' })
  expect(onEdit).toHaveBeenCalledWith(1, 'أهلين')
})

test('the arrows go between versions, but not while an answer is written', () => {
  const { onVersion } = show({ versions: { at: 0, count: 2 } })
  expect(screen.getByText('1 من 2')).toBeTruthy()
  expect(screen.getByLabelText<HTMLButtonElement>('النسخة اللي قبل').disabled).toBe(true)
  fireEvent.click(screen.getByLabelText('النسخة اللي بعد'))
  expect(onVersion).toHaveBeenCalledWith(1, 1)
  cleanup()
  show({ versions: { at: 0, count: 2 } }, true)
  for (const button of screen.getAllByRole<HTMLButtonElement>('button')) expect(button.disabled).toBe(true)
})

test('words that could not be sent wait in the open box, with the reason', () => {
  show({ retry: { text: 'أهلين', error: new CoreError('no_model', 'x') } })
  expect(screen.getByLabelText<HTMLTextAreaElement>('نص الرسالة').value).toBe('أهلين')
  expect(screen.getByRole('alert').textContent).toContain('ما فيه مودل شات')
})

test('a whole answer is copied as it was written, and a refusal is said', async () => {
  const writeText = vi.fn(async (_: string) => {})
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  show({ role: 'assistant', text: '## عنوان\n\n| أ | ب |\n|---|---|\n| 1 | 2 |\n' })
  await act(async () => void fireEvent.click(screen.getByLabelText('انسخ الرد')))
  expect(writeText).toHaveBeenCalledWith('## عنوان\n\n| أ | ب |\n|---|---|\n| 1 | 2 |')
  expect(screen.getByText('انتسخ')).toBeTruthy()
  writeText.mockRejectedValueOnce(new Error())
  await act(async () => void fireEvent.click(screen.getByLabelText('انسخ الرد')))
  expect(screen.getByText(/ما قدرت أنسخه/)).toBeTruthy()
  vi.unstubAllGlobals()
  cleanup()
  show({ role: 'assistant', text: 'نص', status: 'streaming' })
  expect(screen.queryByLabelText('انسخ الرد')).toBeNull()
})

test('a conversation is renamed in the list', () => {
  const onRename = vi.fn()
  const chat = { id: 'c', title: 'قديم', asked: [], updated_at: new Date().toISOString(), message_count: 1, current: false }
  render(<Sidebar open busy={false} failed={false} conversations={[chat]} currentId={null} onOpen={vi.fn()} onDelete={vi.fn()} onRename={onRename} onNew={vi.fn()} screen="chat" onScreen={vi.fn()} />)
  const change = (title: string) => {
    fireEvent.click(screen.getByLabelText('غير اسم محادثة قديم'))
    fireEvent.change(screen.getByLabelText('اسم المحادثة'), { target: { value: title } })
  }
  change('  ')
  expect(screen.getByText<HTMLButtonElement>('احفظ').disabled).toBe(true)
  fireEvent.keyDown(screen.getByLabelText('اسم المحادثة'), { key: 'Escape' })
  change('قديم')
  fireEvent.click(screen.getByText('احفظ'))
  expect(onRename).not.toHaveBeenCalled()
  change('خطة السفر')
  fireEvent.click(screen.getByText('احفظ'))
  expect(onRename).toHaveBeenCalledWith('c', 'خطة السفر')
  expect(screen.queryByLabelText('اسم المحادثة')).toBeNull()
})
