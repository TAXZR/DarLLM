import { memo, useEffect, useRef, useState } from 'react'
import { core, type Attachment, type ConfirmationRequest, type CoreError, type Preview } from '../core'
import { Icon } from '../Icon'
import { fileKind } from '../files'
import { explain, operationAbout, operationName, progressText, settingName, visible } from '../text'
import { textDirection } from './direction'
import { Markdown } from './Markdown'
import { stepsDone } from './Steps'
import { useSmoothText } from './smoothText'
import { WebNote } from './Web'
import type { ChatMessage } from './useChat'
import type { Speech } from './useSpeech'

function ConfirmCard({ request, onAnswer }: { request: ConfirmationRequest; onAnswer: (allowed: boolean) => void }) {
  const details = Object.entries(request.arguments)
  return (
    <div className="tool" role="group" aria-label="طلب موافقة">
      <b>DarLLM يطلب موافقتك: {operationName(request.capability_id)}</b>
      {request.description && (
        <p className="muted" dir="auto">
          {operationAbout(request.capability_id, request.description)}
        </p>
      )}
      <dl>
        <div>
          <dt>العملية</dt>
          <dd dir="ltr">{visible(request.capability_id)}</dd>
        </div>
        {details.map(([name, value]) => (
          <div key={name}>
            <dt>{settingName(request.capability_id, name)}</dt>
            <dd dir="auto">{visible(typeof value === 'string' ? value : JSON.stringify(value))}</dd>
          </div>
        ))}
      </dl>
      <div className="btns">
        <button type="button" className="pri" onClick={() => onAnswer(true)}>
          موافق
        </button>
        <button type="button" className="sec" onClick={() => onAnswer(false)}>
          لا
        </button>
      </div>
    </div>
  )
}

/** A picture that the answer brought. A press opens it large. */
function Picture({ file, onView }: { file: Attachment; onView: (file: Attachment) => void }) {
  const [image, setImage] = useState('')
  const [error, setError] = useState<CoreError | null>(null)
  useEffect(() => {
    let open = true
    core.call<Preview>('attachment_preview', { path: file.path, page: 0 }).then(
      (reply) => open && setImage(reply.image ?? ''),
      (reason: CoreError) => open && setError(reason),
    )
    return () => {
      open = false
    }
  }, [file.path])
  if (error) return <p className="muted">{error.code === 'not_found' ? 'الصورة ما هي موجودة. ممكن انحذفت.' : explain(error)}</p>
  return (
    <button type="button" className="pic" onClick={() => onView(file)} aria-label="كبر الصورة">
      {image && <img src={image} alt={file.name} />}
    </button>
  )
}

/** A file that the answer brought. It is a copy inside DarLLM until the user saves it. */
function Result({ file, onView }: { file: Attachment; onView: (file: Attachment) => void }) {
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<CoreError | null>(null)
  const save = () =>
    core.saveAttachment(file.path).then(
      (done) => {
        setSaved((before) => before || done)
        setError(null)
      },
      (reason: CoreError) => setError(reason),
    )
  return (
    <div className="result">
      {fileKind(file.name) === 'picture' && <Picture file={file} onView={onView} />}
      <div className="chip">
        <button type="button" className="name" onClick={() => onView(file)} title="اعرض الملف">
          <bdi>{file.name}</bdi>
        </button>
        {core.canOpen && (
          <button type="button" className="keep" onClick={() => void save()}>
            <Icon name="save" />
            {saved ? 'انحفظ' : 'احفظه عندك'}
          </button>
        )}
      </div>
      {error && (
        <p className="fail" role="alert">
          {explain(error)}
        </p>
      )}
    </div>
  )
}

interface Props {
  message: ChatMessage
  calm: boolean
  onAnswer: (allowed: boolean) => void
  onView: (file: Attachment) => void
  /** Shows or hides the Agent's steps of this message. */
  onSteps: (id: number) => void
  /** Set while this message is read aloud. */
  speech?: Speech
  /** Reads the message aloud, or stops. */
  onSpeak: (id: number, text: string) => void
  /** An answer is on its way, so nothing before it can change now. */
  busy: boolean
  /** The words of a question are open, so the conversation must not glide away from them. */
  onEditing: () => void
  /** Sends a question again with other words. */
  onEdit: (id: number, text: string) => void
  /** Shows another version of an edited question. */
  onVersion: (id: number, version: number) => void
}

/** Copies the whole answer as it was written, so tables, code and formulas survive in what reads Markdown. */
function Copy({ text }: { text: string }) {
  const [state, setState] = useState<'done' | 'failed' | null>(null)
  useEffect(() => {
    if (!state) return
    const timer = setTimeout(() => setState(null), 2000)
    return () => clearTimeout(timer)
  }, [state])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text.trim())
      setState('done')
    } catch {
      setState('failed')
    }
  }
  return (
    <>
      <button type="button" className="ib" onClick={() => void copy()} aria-label="انسخ الرد" title="انسخ الرد">
        <Icon name={state === 'done' ? 'done' : 'copy'} />
      </button>
      <span className="muted" role="status">
        {state === 'done' && 'انتسخ'}
        {state === 'failed' && 'ما قدرت أنسخه. ظلل الكلام وانسخه بنفسك.'}
      </span>
    </>
  )
}

function EditBox({ message, busy, onEditing, onEdit, onClose }: Pick<Props, 'message' | 'busy' | 'onEditing' | 'onEdit'> & { onClose: () => void }) {
  const [text, setText] = useState(message.retry?.text ?? message.text)
  const field = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const el = field.current!
    onEditing()
    el.focus()
    el.setSelectionRange(el.value.length, el.value.length)
  }, [onEditing])
  const ready = !busy && text.trim() !== ''
  const submit = () => {
    if (!ready) return
    onClose()
    onEdit(message.id, text)
  }
  return (
    <form
      className="edit"
      aria-label="تعديل الرسالة"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <textarea
        ref={field}
        className="memo"
        dir="auto"
        rows={Math.min(8, text.split('\n').length + Math.floor(text.length / 60))}
        maxLength={100_000}
        aria-label="نص الرسالة"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return
          if (event.key === 'Escape') onClose()
          // As in the message box: a phone's keyboard has no Shift+Enter.
          if (event.key === 'Enter' && !core.phone && !event.shiftKey) {
            event.preventDefault()
            submit()
          }
        }}
      />
      {message.retry && (
        <p className="fail" role="alert">
          {explain(message.retry.error)}
        </p>
      )}
      <p className="muted">
        {message.unsent
          ? 'أرسلها من جديد مثل ما هي، أو بعد ما تعدلها.'
          : 'يجيك رد جديد من هنا، والكلام القديم ما يروح: ترجع له بالسهمين تحت الرسالة.'}
      </p>
      <div className="btns">
        <button type="submit" className="pri" disabled={!ready}>
          أرسل
        </button>
        <button type="button" className="sec" onClick={onClose}>
          الغ
        </button>
      </div>
    </form>
  )
}

function UserMessage({ message, busy, onView, onEditing, onEdit, onVersion }: Props) {
  const [editing, setEditing] = useState(!!message.retry)
  if (editing) return <EditBox message={message} busy={busy} onEditing={onEditing} onEdit={onEdit} onClose={() => setEditing(false)} />
  const { versions } = message
  const turn = (by: 1 | -1, label: string) => (
    <button
      type="button"
      className="ib"
      disabled={busy || versions!.at + by < 0 || versions!.at + by >= versions!.count}
      onClick={() => onVersion(message.id, versions!.at + by)}
      aria-label={label}
      title={label}
    >
      <Icon name={by < 0 ? 'before' : 'after'} />
    </button>
  )
  return (
    <div className="mine">
      <div>
        <article className="us">
          <p dir={textDirection(message.text)}>{message.text}</p>
          {!!message.attachments?.length && (
            <p className="files">
              {message.attachments.map((file, index) =>
                file.path ? (
                  <button type="button" key={index} onClick={() => onView(file)} title="اعرض الملف">
                    <bdi>{file.name}</bdi>
                  </button>
                ) : (
                  <bdi key={index}>{file.name}</bdi>
                ),
              )}
            </p>
          )}
        </article>
        <button type="button" className="ib pen" disabled={busy} onClick={() => setEditing(true)} aria-label="عدل الرسالة" title="عدل الرسالة">
          <Icon name="pen" />
        </button>
      </div>
      {versions && versions.count > 1 && (
        <div className="turns" role="group" aria-label="تنقل بين تعديلات الرسالة">
          {turn(-1, 'النسخة اللي قبل')}
          <span>
            {versions.at + 1} من {versions.count}
          </span>
          {turn(1, 'النسخة اللي بعد')}
        </div>
      )}
    </div>
  )
}

function AssistantMessage({ message, calm, onAnswer, onView, onSteps, speech, onSpeak }: Props) {
  const live = message.status === 'thinking' || message.status === 'streaming'
  const { visible, settled } = useSmoothText(message.text, live, calm)
  const heard = speech && speech.state !== 'failed'
  const progress = message.progress && progressText(message.progress)
  return (
    <article className="ai">
      {!!message.steps?.length && (
        <div className="tool plan">
          <div>
            <b>خطوات المهمة</b>
            <span role="status">
              {stepsDone(message.steps)} من {message.steps.length}
            </span>
          </div>
          <button type="button" className="sec" onClick={() => onSteps(message.id)}>
            الخطوات
          </button>
        </div>
      )}
      {visible.trim() === '' && live && (
        <>
          <div className="dots" role="status" aria-label="يفكر">
            <i />
            <i />
            <i />
          </div>
          {progress && <p className="muted">{progress}</p>}
          {message.progress?.stage === 'wait_phone' && core.phones && (
            <button type="button" className="sec" onClick={() => void core.phones!.stop().catch(() => {})}>
              وقف رد الجوال
            </button>
          )}
        </>
      )}
      {visible.trim() !== '' && <Markdown text={visible} live={!settled} />}
      {message.unread?.map((file, index) => (
        <p key={index} className="fail" role="alert">
          <bdi>{file.name}</bdi>: {explain({ code: file.code, message: '' })}
        </p>
      ))}
      {message.web && !live && visible.trim() !== '' && <WebNote web={message.web} />}
      {message.attachments?.map((file) => <Result key={file.path} file={file} onView={onView} />)}
      {message.status === 'confirm' && message.confirm && (
        <ConfirmCard request={message.confirm} onAnswer={onAnswer} />
      )}
      {message.status === 'denied' && <p className="muted">تمام، ما سويت العملية.</p>}
      {message.status === 'stopped' && <p className="muted">وقفت الرد هنا.</p>}
      {message.cut && <p className="muted">الرد طويل ووقف عند الحد. اكتب «كمل» وأكمل لك.</p>}
      {message.status === 'error' && (
        <p className="fail" role="alert">
          {explain(message.error)}
        </p>
      )}
      {(message.status === 'done' || message.status === 'stopped') && message.text.trim() !== '' && !message.attachments?.length && (
        <div className="acts">
          {!core.phone && (
            <button
              type="button"
              className="ib"
              onClick={() => onSpeak(message.id, message.text)}
              aria-label={heard ? 'وقف القراءة' : 'اقرأه بصوت'}
              title={heard ? 'وقف القراءة' : 'اقرأه بصوت'}
            >
              <Icon name={heard ? 'stop' : 'sound'} />
            </button>
          )}
          <Copy text={message.text} />
          <span className="muted" role="status">
            {speech?.state === 'loading' && 'أجهز الصوت…'}
          </span>
        </div>
      )}
      {speech?.state === 'failed' && (
        <p className="fail" role="alert">
          {explain(speech.error)}
        </p>
      )}
    </article>
  )
}

export const Message = memo(function Message(props: Props) {
  return props.message.role === 'assistant' ? <AssistantMessage {...props} /> : <UserMessage {...props} />
})
