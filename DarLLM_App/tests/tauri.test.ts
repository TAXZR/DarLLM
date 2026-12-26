import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { StreamEvent } from '../src/core/client'

type Line = (text: string) => void
const window = vi.hoisted(() => ({
  calls: [] as [string, any][],
  run: async (_command: string, _args: any): Promise<unknown> => undefined,
}))
vi.mock('@tauri-apps/api/core', () => ({
  Channel: class {
    onmessage: Line = () => {}
  },
  invoke: async (command: string, args: any) => {
    window.calls.push([command, args])
    return window.run(command, args)
  },
}))
vi.mock('@tauri-apps/api/app', () => ({ onBackButtonPress: vi.fn() }))
vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn() }))
vi.mock('@tauri-apps/api/window', () => ({ getCurrentWindow: vi.fn() }))
vi.mock('@tauri-apps/plugin-opener', () => ({ openUrl: vi.fn() }))

const { tauriClient } = await import('../src/core/tauri')
const request = { conversationId: 'c1', message: 'هلا', attachments: ['/w/a'], confirmed: ['id'], mode: 'image:wide' as const }

/** Runs one stream; `script` plays the part of the window. */
function stream(script: (send: Line, args: any) => Promise<unknown> | unknown, signal = new AbortController().signal) {
  window.run = async (command, args) => (command === 'chat_stream' ? script((t) => args.channel.onmessage(t), args) : undefined)
  const events: StreamEvent[] = []
  return { events, done: tauriClient.stream(request, (event) => events.push(event), signal) }
}

beforeEach(() => void (window.calls.length = 0))
afterEach(() => void vi.useRealTimers())

test('a last line that lands after the command ended is still read', async () => {
  const { events, done } = stream((send) => {
    send('{"chunk":"هلا"}')
    setTimeout(() => send('{"done":true}'), 30)
  })
  await done
  expect(events).toEqual([{ type: 'chunk', text: 'هلا' }, { type: 'done', cut: false }])
  expect(window.calls[0]).toMatchObject(['chat_stream', { conversationId: 'c1', message: 'هلا', attachments: ['/w/a'], confirmed: ['id'], mode: 'image:wide' }])
})

test('news about reading does not end the answer', async () => {
  const { events, done } = stream((send) => {
    send('{"progress":{"stage":"scan","done":3,"total":80}}')
    send('{"chunk":"هلا"}')
    send('{"done":true}')
  })
  await done
  expect(events.map((event) => event.type)).toEqual(['progress', 'chunk', 'done'])
  expect(events[0]).toEqual({ type: 'progress', progress: { stage: 'scan', done: 3, total: 80 } })
})

test('an answer without an end is reported as incomplete', async () => {
  vi.useFakeTimers()
  const { done } = stream((send) => send('{"chunk":"هلا"}'))
  const result = expect(done).rejects.toMatchObject({ code: 'incomplete' })
  await vi.runAllTimersAsync()
  await result
})

test('stopping tells the window which answer to stop, and later lines are ignored', async () => {
  const abort = new AbortController()
  let end = () => {}
  const { events, done } = stream(async (send) => {
    send('{"chunk":"a"}')
    await new Promise<void>((resolve) => (end = resolve))
    send('{"chunk":"b"}')
  }, abort.signal)
  abort.abort()
  end()
  await done
  const [started, stopped] = window.calls
  expect(stopped).toEqual(['chat_stop', { id: started![1].id }])
  expect(events).toEqual([{ type: 'chunk', text: 'a' }])
})

test('an error keeps its code, from the stream and from the window', async () => {
  await expect(stream((send) => send('{"error":{"code":"no_model","error":"x"}}')).done).rejects.toMatchObject({ code: 'no_model' })
  await expect(
    stream(() => {
      throw { code: 'timeout', message: 'slow' }
    }).done,
  ).rejects.toMatchObject({ code: 'timeout', message: 'slow' })
  window.run = async () => {
    throw 'plain text'
  }
  await expect(tauriClient.call('models')).rejects.toMatchObject({ code: 'core_error', message: 'plain text' })
})
