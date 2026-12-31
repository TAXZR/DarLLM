import { CoreError, parseStreamLine, type CoreClient } from './client'

/** Development only: talks to Core through the Vite proxy in dev/coreProxy.ts. */
async function post(method: string, params: Record<string, unknown>, signal?: AbortSignal): Promise<Response> {
  let reply: Response
  try {
    reply = await fetch('/__core', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ method, params }),
      signal,
    })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new CoreError('core_down', String(error))
  }
  if (!reply.ok) {
    const body = await reply.json().catch(() => ({}))
    throw new CoreError(body.code ?? 'core_error', body.error ?? `HTTP ${reply.status}`)
  }
  return reply
}

export const browserClient: CoreClient = {
  phone: false,
  async start() {
    await post('health', {})
  },
  async call(method, params = {}) {
    return (await post(method, params)).json()
  },
  async stream({ conversationId, message, attachments, confirmed, mode, steps, edit }, onEvent, signal) {
    try {
      const reply = await post(
        'chat_stream',
        { conversation_id: conversationId, message, attachments, confirmation_ids: confirmed, mode, steps, edit },
        signal,
      )
      const reader = reply.body!.pipeThrough(new TextDecoderStream()).getReader()
      let rest = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        const lines = (rest + value).split('\n')
        rest = lines.pop()!
        for (const line of lines) {
          if (!line.trim()) continue
          const event = parseStreamLine(line)
          onEvent(event)
          if (event.type === 'done' || event.type === 'confirm') return
        }
      }
      throw new CoreError('incomplete', 'Core closed the stream early.')
    } catch (error) {
      if (!signal.aborted) throw error
    }
  },
  canAttach: false,
  pickAttachments: async () => [],
  onDrop: () => () => {},
  discardAttachments: async () => {},
  keepAttachments: async () => {},
  openAttachment: async () => {},
  saveAttachment: async () => false,
  openLink: (url) => void window.open(url, '_blank', 'noopener,noreferrer'),
  canOpen: false,
  openPlace: async () => {},
  addModelFiles: async () => false,
  setWindowTheme: () => {},
  appIcon: async () => null,
  restartWithIcon: async () => {},
  onBack: () => () => {},
}
