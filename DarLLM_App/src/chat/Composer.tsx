import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { core, type Attachment, type ChatMode, type CoreError, type EditStep } from '../core'
import { Icon } from '../Icon'
import { explain } from '../text'
import { Tools } from './Tools'
import { WebAsk } from './Web'

/** Core takes no more than this in one message. */
const MAX_FILES = 32

const shapes: { value: ChatMode; label: string }[] = [
  { value: 'image:square', label: 'مربعة' },
  { value: 'image:wide', label: 'بالعرض' },
  { value: 'image:tall', label: 'بالطول' },
]

/** What was typed and not sent, on its way over a restart. */
export const DRAFT = 'draft'

/** Where it is stored that the user read what a web search sends. */
const WEB_KNOWN = 'web.known'

interface Props {
  /** Always holds what is typed now. */
  draft: RefObject<string>
  /** Gets what puts a suggestion of the start screen in the box, for the user to change or send. */
  suggest: RefObject<(text: string) => void>
  busy: boolean
  streaming: boolean
  /** Whether a model that draws is here. */
  canDraw: boolean
  /** Whether DarLLM may search the web. Undefined until Core says so. */
  web?: boolean
  onWeb: (on: boolean) => Promise<void>
  onSend: (text: string, attachments: Attachment[], mode: ChatMode, steps?: EditStep[]) => Promise<boolean>
  /** The user wants to draw, and has no model for it. */
  onNeedDrawing: () => void
  onStop: () => void
  onView: (file: Attachment) => void
}

export function Composer({ draft, suggest, busy, streaming, canDraw, web, onWeb, onSend, onNeedDrawing, onStop, onView }: Props) {
  const [text, setText] = useState(() => localStorage.getItem(DRAFT) ?? '')
  useEffect(() => localStorage.removeItem(DRAFT), [])
  useEffect(() => {
    draft.current = text
  }, [draft, text])
  const [files, setFiles] = useState<Attachment[]>([])
  const [problem, setProblem] = useState('')
  const [mode, setMode] = useState<ChatMode>('auto')
  // The model may have been removed since the button was pressed.
  const drawing = canDraw && mode !== 'auto'
  const [tools, setTools] = useState(false)
  /** What leaves the device is explained before the first search. */
  const [asking, setAsking] = useState(false)
  const turnWeb = async (on: boolean) => {
    setProblem('')
    try {
      await onWeb(on)
      if (on) localStorage.setItem(WEB_KNOWN, '1')
      setAsking(false)
    } catch (error) {
      setProblem(explain(error as CoreError))
    }
  }
  const field = useRef<HTMLTextAreaElement>(null)
  const suggested = useRef('')
  useEffect(() => {
    suggest.current = (offer) => {
      // What the user typed stays. Only another suggestion is replaced.
      const before = suggested.current
      setText((now) => (!now.trim() || now === before ? offer : `${now.trimEnd()}\n${offer}`))
      suggested.current = offer
      setMode('auto')
      if (!core.phone) field.current?.focus()
    }
  }, [suggest])

  const add = (more: Attachment[]) => {
    const extra = more.slice(Math.max(0, MAX_FILES - files.length))
    setProblem(extra.length ? explain({ code: 'too_many_files', message: '' }) : '')
    if (extra.length) void core.discardAttachments(extra.map((file) => file.path)).catch(() => {})
    setFiles((all) => [...all, ...more].slice(0, MAX_FILES))
    field.current?.focus()
  }

  const addNow = useRef(add)
  addNow.current = add
  useEffect(() => core.onDrop((more) => addNow.current(more), (error) => setProblem(explain(error))), [])
  useEffect(() => {
    // On a phone this would open the keyboard over the answer.
    if (!busy && !core.phone) field.current?.focus()
  }, [busy])

  useLayoutEffect(() => {
    const el = field.current!
    el.style.height = '44px'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [text])

  const sendable = !busy && (text.trim() !== '' || (files.length > 0 && !drawing))
  const submit = async () => {
    if (!sendable) return
    const sending = { text, files }
    setText('')
    setFiles([])
    if (!(await onSend(sending.text.trim() || (files.length > 1 ? 'وش في هذه الملفات؟' : 'وش في هذا الملف؟'), files, drawing ? mode : 'auto'))) {
      setText(sending.text)
      setFiles(sending.files)
    }
  }

  /** Files that could not be sent come back, as a message does. */
  const change = async (steps: EditStep[], message: string) => {
    const sending = files
    setFiles([])
    setTools(false)
    if (!(await onSend(message, sending, 'edit', steps))) {
      setFiles(sending)
      setTools(true)
    }
  }

  const pick = async () => {
    try {
      const picked = await core.pickAttachments()
      if (picked.length) addNow.current(picked)
    } catch (error) {
      setProblem(explain(error as CoreError))
    }
  }

  const remove = (file: Attachment) => {
    setFiles((all) => all.filter((f) => f.path !== file.path))
    void core.discardAttachments([file.path]).catch(() => {})
  }

  return (
    <div className="cwrap">
      {problem && (
        <p className="fail" role="alert">
          {problem}
        </p>
      )}
      <div className="comp">
        {files.length > 0 && (
          <div className="chips">
            {files.map((file) => (
              <span className="chip" key={file.path}>
                <button type="button" className="name" onClick={() => onView(file)} title="اعرض الملف">
                  <bdi>{file.name}</bdi>
                </button>
                <button type="button" onClick={() => remove(file)} aria-label={`شيل ${file.name}`}>
                  ×
                </button>
              </span>
            ))}
          </div>
        )}
        {asking && <WebAsk onAnswer={(yes) => (yes ? void turnWeb(true) : setAsking(false))} />}
        {tools && <Tools files={files} busy={busy} onOrder={setFiles} onRun={(steps, message) => void change(steps, message)} />}
        {drawing && (
          <div className="seg shape" role="radiogroup" aria-label="شكل الصورة">
            {shapes.map(({ value, label }) => (
              <label key={value}>
                <input type="radio" name="shape" checked={mode === value} onChange={() => setMode(value)} />
                <span>{label}</span>
              </label>
            ))}
          </div>
        )}
        <div className="crow">
          {core.canAttach && (
            <button type="button" className="ib" onClick={pick} disabled={busy} aria-label="أرفق ملف" title="أرفق ملف">
              <Icon name="plus" />
            </button>
          )}
          {web !== undefined && (
            <button
              type="button"
              className={web ? 'ib on' : 'ib'}
              aria-pressed={web}
              onClick={() => {
                if (web || localStorage.getItem(WEB_KNOWN)) void turnWeb(!web)
                else setAsking(!asking)
              }}
              aria-label="البحث في النت"
              title={web ? 'البحث في النت شغال' : 'البحث في النت طافي'}
            >
              <Icon name="globe" />
            </button>
          )}
          {!core.phone && (
            <>
              <button
                type="button"
                className={drawing ? 'ib on' : 'ib'}
                aria-pressed={drawing}
                disabled={busy}
                onClick={() => {
                  setTools(false)
                  if (canDraw) setMode(drawing ? 'auto' : 'image:square')
                  else onNeedDrawing()
                }}
                aria-label="ارسم صورة"
                title="ارسم صورة"
              >
                <Icon name="image" />
              </button>
              <button
                type="button"
                className={tools ? 'ib on' : 'ib'}
                aria-expanded={tools}
                disabled={busy}
                onClick={() => {
                  setMode('auto')
                  setTools(!tools)
                  if (!tools && files.length === 0 && core.canAttach) void pick()
                }}
                aria-label="أدوات الملفات"
                title="أدوات الملفات: PDF وصور وفيديو"
              >
                <Icon name="tools" />
              </button>
            </>
          )}
          <textarea
            ref={field}
            id="message"
            rows={1}
            dir="auto"
            maxLength={100_000}
            aria-label="رسالتك"
            placeholder={drawing ? 'اوصف الصورة اللي تبيها' : 'اكتب رسالتك'}
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              // A phone's keyboard has no Shift+Enter, so there Enter is a new line.
              if (event.key === 'Enter' && !core.phone && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                void submit()
              }
            }}
          />
          {streaming ? (
            <button type="button" className="go ready" onClick={onStop} aria-label="وقف الرد" title="وقف الرد">
              <Icon key="stop" name="stop" />
            </button>
          ) : (
            <button
              type="button"
              className={sendable ? 'go ready' : 'go'}
              onClick={submit}
              disabled={!sendable}
              aria-label="أرسل"
              title="أرسل"
            >
              <Icon key="send" name="send" />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
