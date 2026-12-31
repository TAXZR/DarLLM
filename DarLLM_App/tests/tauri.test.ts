import { readdirSync, readFileSync } from 'node:fs'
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

vi.mock('../src-tauri/src/report_source.json', () => ({ relay: 'https://reports.example/' }))

const { phoneClient, tauriClient } = await import('../src/core/tauri')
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

/** Every command of the window, with the names it wants, read from its own code. Those that may be missing end with "?". */
function commands() {
  const place = new URL('../src-tauri/src/', import.meta.url)
  const files = readdirSync(place, { recursive: true, encoding: 'utf8' }).filter((name) => name.endsWith('.rs'))
  const found: Record<string, Record<string, string[]>> = { desktop: {}, phone: {} }
  const listed = (file: string) => /generate_handler!\[([^\]]*)\]/.exec(readFileSync(new URL(file, place), 'utf8'))![1]!.split(',').map((name) => name.trim()).filter(Boolean)
  const declared = (file: string) => {
    const names: Record<string, string[]> = {}
    for (const [, name, inside] of readFileSync(new URL(file, place), 'utf8').replace(/\/\/.*$/gm, '').matchAll(/#\[tauri::command[^\]]*\]\s*(?:#\[[^\]]*\]\s*)*(?:pub )?(?:async )?fn (\w+)[^(]*\(([^)]*(?:\(\)[^)]*)*)\)/g)) {
      names[name!] = inside!
        .split(/,\s*(?=(?:mut )?\w+: )/)
        .map((part) => part.trim().replace(/^mut /, '').replace(/,$/, ''))
        .filter((part) => part && !/: *(tauri::)?(State|Lent|AppHandle|Window|WebviewWindow)\b/.test(part))
        .map((part) => part.split(':')[0]!.replace(/_(\w)/g, (_, letter) => letter.toUpperCase()) + (/: *Option</.test(part) ? '?' : ''))
    }
    return names
  }
  for (const [side, main] of [['desktop', 'desktop.rs'], ['phone', 'mobile.rs']] as const) {
    for (const entry of listed(main)) {
      const [module, name] = entry.includes('::') ? entry.split('::') : [main.slice(0, -3), entry]
      const file = files.find((path) => path === `${module}.rs`)!
      found[side]![name!] = declared(file)[name!]!
    }
  }
  return found
}

test('every button asks for a command that the window has, with the names it knows', async () => {
  window.run = async () => null
  const [computer, phone] = [tauriClient, phoneClient]
  const report = { id: 'i', kind: 'idea', text: 'x' } as const
  const edit = { message: 3 } as any
  const all: Record<string, (() => unknown)[]> = {
    desktop: [
      () => computer.start(), () => computer.call('models'), () => computer.pickAttachments(), () => computer.discardAttachments(['a']), () => computer.keepAttachments(['a']),
      () => computer.openAttachment('a'), () => computer.saveAttachment('a'), () => computer.openPlace('models' as any), () => computer.addModelFiles(), () => computer.appIcon(),
      () => computer.restartWithIcon('night' as any, {}), () => computer.updates!.status(), () => computer.updates!.check(), () => computer.updates!.download(), () => computer.updates!.stop(),
      () => computer.updates!.install({}), () => computer.reports!.status(), () => computer.reports!.send(report), () => computer.phones!.status(), () => computer.phones!.turn(true),
      () => computer.phones!.invite(), () => computer.phones!.cancel(), () => computer.phones!.stop(), () => computer.phones!.remove('p'),
    ],
    phone: [
      () => phone.start(), () => phone.call('models'), () => phone.computer!.status(true), () => phone.computer!.name('c'), () => phone.computer!.pair('c'), () => phone.computer!.forget(),
      () => phone.setWindowTheme('dark' as any, 'dark' as any, 'none'), () => phone.appIcon(), () => phone.restartWithIcon('night' as any, {}), () => phone.updates!.install({}), () => phone.reports!.send(report),
    ],
  }
  const known = commands()
  for (const [side, buttons] of Object.entries(all)) {
    window.calls.length = 0
    for (const button of buttons) await button()
    const abort = new AbortController()
    const answer = (side === 'phone' ? phone : computer).stream({ ...request, edit }, () => {}, abort.signal)
    abort.abort()
    await answer
    expect(window.calls.length).toBe(buttons.length + 2)
    for (const [command, args] of window.calls) {
      const wanted = known[side]![command]
      expect(wanted, `${side} has no ${command}`).toBeDefined()
      const given = Object.keys(args ?? {}).filter((name) => args[name] !== undefined)
      // Both sides get the same question, and each takes what it uses. An update on the phone leaves the page's settings alone.
      if (command !== 'chat_stream' && !(side === 'phone' && command === 'update_install')) expect(given.filter((name) => !wanted!.includes(name) && !wanted!.includes(`${name}?`)), `${side} ${command} does not know these`).toEqual([])
      expect(wanted!.filter((name) => !name.endsWith('?') && !given.includes(name)), `${side} ${command} misses these`).toEqual([])
    }
    expect(window.calls.find(([command]) => command === 'chat_stream')![1].edit).toBe(edit)
  }
})
