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
  type QuestionRef,
  type StoredMessage,
  type Unread,
  type Versions,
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
  /** Files that could not be opened safely. */
  unread?: Unread[]
  /** The model ran out of room before it finished. */
  cut?: boolean
  /** How a question was sent, to send it again. */
  mode?: ChatMode
  /** A question that was refused before it was stored. */
  unsent?: boolean
  /** A question that was edited. */
  versions?: Versions
  /** Other words for a question, which could not be sent. */
  retry?: { text: string; error: CoreError }
}

interface Pending {
  conversationId: string
  question: number
  reply: number
  message: string
  attachments: Attachment[]
  confirmed: string[]
  mode: ChatMode
  steps?: EditStep[]
  /** Its number among the stored questions once it is there. */
  place: number
  /** `version` is the place it gets among the versions, and `before` what the screen showed. */
  edit?: { asked: QuestionRef; version: number; before: ChatMessage[] }
}

let lastId = 0
const newId = () => ++lastId

/** Core refuses these before it stores the message, so nothing will need the files later. */
const notStored = new Set(['no_model', 'invalid_request', 'limit_reached', 'not_found', 'forbidden', 'no_image_model', 'image_files', 'image_no_edit', 'image_english'])

const isStored = (message: ChatMessage) => message.role === 'user' && !message.unsent

/** Which question of the stored conversation the one at `index` is. */
const numberOf = (messages: ChatMessage[], index: number) => messages.slice(0, index).filter(isStored).length

async function load(core: CoreClient, id: string): Promise<ChatMessage[]> {
  const reply = await core.call<{ conversation: { messages?: StoredMessage[] } | null }>('current_chat', { conversation_id: id })
  return (reply.conversation?.messages ?? [])
    .filter((m) => m.role === 'user' || m.role === 'assistant')
    .map((m) => ({ id: newId(), role: m.role as 'user' | 'assistant', text: m.content, status: 'done', attachments: m.files, web: m.web, versions: m.versions }))
}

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
  const shown = useRef(messages)
  useEffect(() => void (shown.current = messages), [messages])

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
          edit: job.edit?.asked,
        },
        (event) => {
          if (event.type === 'chunk') {
            patch(job.reply, (m) => ({ text: m.text + event.text, status: 'streaming' }))
          } else if (event.type === 'progress') {
            const { steps, web, unread } = event.progress
            patch(job.reply, (m) => ({
              progress: event.progress,
              steps: steps ?? m.steps,
              web: web ?? m.web,
              unread: unread ? [...(m.unread ?? []), unread] : m.unread,
            }))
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
      const now = await load(core, job.conversationId).catch(() => null)
      const there = now?.filter(isStored)[job.place]
      // The same words can be sent again, so only the version tells whether an edit arrived.
      const arrived = there?.text === job.message && (!job.edit || there.versions?.at === job.edit.version)
      if (job.edit && !arrived) {
        // Nothing was replaced, so what was there comes back, and the new words wait in it.
        const all = now ?? job.edit.before
        const old = all.filter(isStored)[job.place]
        setMessages(all.map((m) => (m === old ? { ...m, retry: { text: job.message, error: failure } } : m)))
      } else {
        patch(job.reply, () => ({ status: 'error', error: failure }))
        if (now ? !arrived : !stored) patch(job.question, () => ({ unsent: true }))
      }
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
      const place = numberOf(shown.current, shown.current.length)
      setLoadError(null)
      setMessages((all) => [
        ...all,
        { id: question, role: 'user', text: message, status: 'done', attachments, mode },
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
      pending.current = { conversationId, question, reply, message, attachments, confirmed: [], mode, steps, place }
      void run()
      return true
    },
    [core, currentId, patch, run],
  )

  /** Sends a question again with other words. Core keeps what was there, with all that followed it, as another version. */
  const edit = useCallback(
    async (id: number, text: string) => {
      const before = shown.current
      const index = before.findIndex((m) => m.id === id)
      const old = before[index]
      const message = text.trim()
      if (!old || !message || working.current) return
      if (old.unsent) {
        // There is nothing to replace. Only the screen has it, with the failure below it.
        setMessages(before.filter((_, at) => at !== index && at !== index + 1))
        // Without its steps a change to files is read from the words.
        await send(message, old.attachments, old.mode === 'edit' ? 'auto' : old.mode)
        return
      }
      if (currentId === null) return
      lock(true)
      setLoadError(null)
      const question = newId()
      const reply = newId()
      const count = old.versions?.count ?? 1
      setMessages([
        ...before.slice(0, index),
        { id: question, role: 'user', text: message, status: 'done', attachments: old.attachments, mode: old.mode, versions: { at: count, count: count + 1 } },
        { id: reply, role: 'assistant', text: '', status: 'thinking' },
      ])
      const place = numberOf(before, index)
      pending.current = {
        conversationId: currentId, question, reply, message, attachments: [], confirmed: [], mode: 'auto', place,
        edit: { asked: { question: place, text: old.text }, version: count, before },
      }
      await run()
    },
    [currentId, run, send],
  )

  /** Shows another version of a question, with all that followed it. */
  const showVersion = useCallback(
    async (id: number, version: number) => {
      const index = shown.current.findIndex((m) => m.id === id)
      const old = shown.current[index]
      if (!old || currentId === null || working.current) return
      lock(true)
      try {
        const asked: QuestionRef = { question: numberOf(shown.current, index), text: old.text }
        const failure = await core.call('show_version', { conversation_id: currentId, ...asked, version }).then(
          () => null,
          (error: CoreError) => error,
        )
        setMessages(await load(core, currentId))
        setLoadError(failure)
      } catch (error) {
        setLoadError(error as CoreError)
      } finally {
        lock(false)
      }
    },
    [core, currentId],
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
        patch(job.reply, () => ({ status: 'thinking', text: '', confirm: undefined, progress: undefined, steps: undefined, web: undefined, unread: undefined }))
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
        const stored = await load(core, id)
        setCurrentId(id)
        setMessages(stored)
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

  const rename = useCallback(
    async (id: string, title: string) => {
      if (working.current) return
      lock(true)
      try {
        await core.call('rename_chat', { conversation_id: id, title })
        await refresh()
      } catch (error) {
        setLoadError(error as CoreError)
      } finally {
        lock(false)
      }
    },
    [core, refresh],
  )

  return { conversations, currentId, view, messages, busy, loadError, send, edit, showVersion, stop, answer, startNew, open, remove, rename, refresh }
}
