import { useCallback, useEffect, useRef, useState } from 'react'
import {
  CoreError,
  type AgentStep,
  type Attachment,
  type ChatMode,
  type ConfirmationRequest,
  type Conversation,
  type CoreClient,
  type EditStep,
  type Progress,
  type StoredMessage,
  type WebFound,
} from '../core/client'

export type Status = 'thinking' | 'streaming' | 'confirm' | 'denied' | 'stopped' | 'error' | 'done'

export interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  text: string
  status: Status
  attachments?: Attachment[]
  confirm?: ConfirmationRequest
  error?: CoreError
  /** Shown until the first word of the answer. */
  progress?: Progress
  /** The Agent's plan, when the answer needed one. A corrected plan replaces it. */
  steps?: AgentStep[]
  /** How the web search for this answer went, when there was one. */
  web?: WebFound
  /** The model ran out of room before it finished. */
  cut?: boolean
}

interface Pending {
  conversationId: string
  reply: number
  message: string
  attachments: Attachment[]
  confirmed: string[]
  mode: ChatMode
  steps?: EditStep[]
}

let lastId = 0
const newId = () => ++lastId

/** Core refuses these before it stores the message, so nothing will need the files later. */
const notStored = new Set(['no_model', 'invalid_request', 'limit_reached', 'not_found', 'forbidden', 'no_image_model', 'image_files', 'image_no_edit', 'image_english'])

/** Owns one open conversation: history, sending, streaming and approvals. */
export function useChat(core: CoreClient, running: boolean) {
  /** null until the first list arrives. */
  const [conversations, setConversations] = useState<Conversation[] | null>(null)
  /** null means a new chat that Core will only create on the first message. */
  const [currentId, setCurrentId] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  /** Changes when another conversation is shown, not when a new one gets its id. */
  const [view, setView] = useState(0)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<CoreError | null>(null)
  const pending = useRef<Pending | null>(null)
  const abort = useRef<AbortController | null>(null)
  const working = useRef(false)

  const patch = useCallback((id: number, change: (message: ChatMessage) => Partial<ChatMessage>) => {
    setMessages((all) => all.map((m) => (m.id === id ? { ...m, ...change(m) } : m)))
  }, [])

  const refresh = useCallback(async () => {
    try {
      const reply = await core.call<{ conversations: Conversation[] }>('conversations')
      setConversations(
        reply.conversations
          .filter((c) => c.message_count > 0)
          .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)),
      )
      setLoadError(null)
    } catch (error) {
      setLoadError(error as CoreError)
    }
  }, [core])

  useEffect(() => {
    if (running) void refresh()
  }, [running, refresh])

  useEffect(() => () => abort.current?.abort(), [])

  const lock = (on: boolean) => {
    working.current = on
    setBusy(on)
  }

  const run = useCallback(async () => {
    const job = pending.current!
    const controller = new AbortController()
    abort.current = controller
    let waiting = false
    let cut = false
    let stored = true
    try {
      await core.stream(
        {
          conversationId: job.conversationId,
          message: job.message,
          attachments: job.attachments.map((a) => a.path),
          confirmed: job.confirmed,
          mode: job.mode,
          steps: job.steps,
        },
        (event) => {
          if (event.type === 'chunk') {
            patch(job.reply, (m) => ({ text: m.text + event.text, status: 'streaming' }))
          } else if (event.type === 'progress') {
            patch(job.reply, (m) => ({ progress: event.progress, steps: event.progress.steps ?? m.steps, web: event.progress.web ?? m.web }))
          } else if (event.type === 'files') {
            patch(job.reply, () => ({ attachments: event.files }))
          } else if (event.type === 'confirm') {
            waiting = true
            patch(job.reply, () => ({ status: 'confirm', confirm: event.request }))
          } else {
            cut = event.cut
          }
        },
        controller.signal,
      )
      if (!waiting) patch(job.reply, () => ({ status: controller.signal.aborted ? 'stopped' : 'done', cut }))
    } catch (error) {
      const failure = error instanceof CoreError ? error : new CoreError('core_error', String(error))
      stored = !notStored.has(failure.code)
      patch(job.reply, () => ({ status: 'error', error: failure }))
    }
    if (stored && job.attachments.length) {
      void core.keepAttachments(job.attachments.map((a) => a.path)).catch(() => {})
    }
    abort.current = null
    // While a decision is open the message is still in progress, so stay locked.
    if (waiting) return
    pending.current = null
    lock(false)
    void refresh()
  }, [core, patch, refresh])

  const send = useCallback(
    async (text: string, attachments: Attachment[] = [], mode: ChatMode = 'auto', steps?: EditStep[]) => {
      const message = text.trim()
      if (!message || working.current) return false
      lock(true)
      const reply = newId()
      const question = newId()
      setLoadError(null)
      setMessages((all) => [
        ...all,
        { id: question, role: 'user', text: message, status: 'done', attachments },
        { id: reply, role: 'assistant', text: '', status: 'thinking' },
      ])
      let conversationId = currentId
      if (conversationId === null) {
        try {
          const created = await core.call<{ conversation_id: string }>('new_chat')
          conversationId = created.conversation_id
          setCurrentId(conversationId)
        } catch (error) {
          // Nothing was stored, so the message and its files go back to the box.
          setMessages((all) => all.filter((m) => m.id !== question && m.id !== reply))
          setLoadError(error as CoreError)
          lock(false)
          return false
        }
      }
      pending.current = { conversationId, reply, message, attachments, confirmed: [], mode, steps }
      void run()
      return true
    },
    [core, currentId, patch, run],
  )

  const stop = useCallback(() => abort.current?.abort(), [])

  const answer = useCallback(
    (allowed: boolean) => {
      const job = pending.current
      if (!job || abort.current) return
      const request = messages.find((m) => m.id === job.reply)?.confirm
      if (!request) return
      if (allowed) {
        // Approval covers this exact operation; Core restarts the answer.
        job.confirmed.push(request.confirmation_id)
        patch(job.reply, () => ({ status: 'thinking', text: '', confirm: undefined, progress: undefined, steps: undefined, web: undefined }))
        void run()
        return
      }
      patch(job.reply, () => ({ status: 'denied' }))
      pending.current = null
      lock(false)
      void refresh()
    },
    [messages, patch, refresh, run],
  )

  const startNew = useCallback(() => {
    if (working.current) return
    setCurrentId(null)
    setMessages([])
    setView((n) => n + 1)
  }, [])

  const open = useCallback(
    async (id: string) => {
      if (working.current || id === currentId) return
      lock(true)
      try {
        const reply = await core.call<{ conversation: { messages?: StoredMessage[] } | null }>('current_chat', {
          conversation_id: id,
        })
        setCurrentId(id)
        setMessages(
          (reply.conversation?.messages ?? [])
            .filter((m) => m.role === 'user' || m.role === 'assistant')
            .map((m) => ({ id: newId(), role: m.role as 'user' | 'assistant', text: m.content, status: 'done', attachments: m.files, web: m.web })),
        )
        setView((n) => n + 1)
        setLoadError(null)
      } catch (error) {
        setLoadError(error as CoreError)
      } finally {
        lock(false)
      }
    },
    [core, currentId],
  )

  /** Deletes a conversation for good, with its files. */
  const remove = useCallback(
    async (id: string) => {
      if (working.current) return
      lock(true)
      try {
        await core.call('delete_chat', { conversation_id: id }).catch((error: CoreError) => {
          if (error.code !== 'not_found') throw error // It is gone, which is what the user wants.
        })
        if (id === currentId) {
          setCurrentId(null)
          setMessages([])
          setView((n) => n + 1)
        }
        await refresh()
      } catch (error) {
        setLoadError(error as CoreError)
      } finally {
        lock(false)
      }
    },
    [core, currentId, refresh],
  )

  return { conversations, currentId, view, messages, busy, loadError, send, stop, answer, startNew, open, remove, refresh }
}
