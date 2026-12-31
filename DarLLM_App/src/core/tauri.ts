import { onBackButtonPress } from '@tauri-apps/api/app'
import { Channel, invoke } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { openUrl } from '@tauri-apps/plugin-opener'
import { relay } from '../../src-tauri/src/report_source.json'
import { CoreError, parseStreamLine, type Attachment, type CoreClient } from './client'

function toCoreError(error: unknown): CoreError {
  const { code, message } = (error ?? {}) as { code?: string; message?: string }
  return new CoreError(code ?? 'core_error', message ?? String(error))
}

async function run<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  try {
    return await invoke<T>(command, args)
  } catch (error) {
    throw toCoreError(error)
  }
}

let nextStream = 1

/** The date where the user is, such as 2026-12-26. Only the phone needs it: Core reads its own clock. */
const localDay = (now: Date) =>
  [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((part) => String(part).padStart(2, '0')).join('-')

export const tauriClient: CoreClient = {
  phone: false,
  start: () => run('core_start'),
  call: (method, params = {}) => run('core_call', { method, params }),
  async stream({ conversationId, message, attachments, confirmed, mode, steps, edit }, onEvent, signal) {
    if (signal.aborted) return
    const id = nextStream++
    let finished = false
    let failure: unknown = null
    const channel = new Channel<string>()
    channel.onmessage = (line) => {
      if (signal.aborted || finished || failure) return
      try {
        const event = parseStreamLine(line)
        finished = event.type === 'done' || event.type === 'confirm'
        onEvent(event)
      } catch (error) {
        failure = error
      }
    }
    const stop = () => void invoke('chat_stop', { id })
    signal.addEventListener('abort', stop, { once: true })
    try {
      await run('chat_stream', { id, conversationId, message, attachments, confirmed, mode, steps, edit, today: localDay(new Date()), channel })
      // Channel messages can land just after the command resolves.
      for (let i = 0; i < 100 && !finished && !failure && !signal.aborted; i++) {
        await new Promise((resolve) => setTimeout(resolve, 10))
      }
      if (signal.aborted) return
      if (failure) throw failure
      if (!finished) throw new CoreError('incomplete', 'Core closed the stream early.')
    } catch (error) {
      if (!signal.aborted) throw error
    } finally {
      signal.removeEventListener('abort', stop)
    }
  },
  canAttach: true,
  pickAttachments: () => run<Attachment[]>('pick_attachments'),
  onDrop(listener, onError) {
    const offs = [
      listen<Attachment[]>('attachments-dropped', (event) => listener(event.payload)),
      listen('attachments-failed', (event) => onError(toCoreError(event.payload))),
    ]
    return () => offs.forEach((off) => void off.then((stop) => stop()))
  },
  discardAttachments: (paths) => run('discard_attachments', { paths }),
  keepAttachments: (paths) => run('keep_attachments', { paths }),
  openAttachment: (path) => run('open_attachment', { path }),
  saveAttachment: (path) => run<boolean>('save_attachment', { path }),
  openLink: (url) => void openUrl(url),
  canOpen: true,
  openPlace: (place) => run('open_place', { place }),
  addModelFiles: () => run('add_model_files'),
  setWindowTheme: (choice) => void getCurrentWindow().setTheme(choice),
  appIcon: () => run<string | null>('app_icon'),
  restartWithIcon: (colour, kept) => run('restart_with_icon', { colour, kept }),
  updates: {
    status: () => run('update_status'),
    check: () => run('update_check'),
    download: () => run('update_download'),
    stop: () => run('update_stop'),
    install: (kept) => run('update_install', { kept }),
  },
  reports: relay ? { status: () => run('report_status'), send: (report) => run<number>('report_send', report) } : undefined,
  phones: {
    status: () => run('phones_status'),
    turn: (on) => run('phones_turn', { on }),
    invite: () => run('phones_invite'),
    cancel: () => run('phones_cancel'),
    stop: () => run('phones_stop'),
    remove: (id) => run('phones_remove', { id }),
  },
  onBack: () => () => {},
}

/** The same commands, answered on the phone itself by src-tauri/src/phone. */
export const phoneClient: CoreClient = {
  ...tauriClient,
  phone: true,
  canAttach: false,
  canOpen: false,
  phones: undefined,
  computer: {
    status: (look) => run('computer_status', { look }),
    name: (code) => run('computer_name', { code }),
    pair: (code) => run('computer_pair', { code }),
    forget: () => run('computer_forget'),
  },
  onDrop: () => () => {},
  setWindowTheme: (_, shown, sheet) => void run('set_bars', { dark: shown === 'dark', sheet }).catch(() => {}),
  onBack(listener) {
    // Android closes the app itself while nobody listens.
    const off = onBackButtonPress(listener)
    return () => void off.then((stop) => stop.unregister())
  },
}
