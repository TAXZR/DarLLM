import { memo, useEffect, useState } from 'react'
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
        </>
      )}
      {visible.trim() !== '' && <Markdown text={visible} live={!settled} />}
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
      {(message.status === 'done' || message.status === 'stopped') && message.text.trim() !== '' && !message.attachments?.length && !core.phone && (
        <div className="acts">
          <button
            type="button"
            className="ib"
            onClick={() => onSpeak(message.id, message.text)}
            aria-label={heard ? 'وقف القراءة' : 'اقرأه بصوت'}
            title={heard ? 'وقف القراءة' : 'اقرأه بصوت'}
          >
            <Icon name={heard ? 'stop' : 'sound'} />
          </button>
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
  const { message } = props
  if (message.role === 'assistant') return <AssistantMessage {...props} />
  return (
    <article className="us">
      <p dir={textDirection(message.text)}>{message.text}</p>
      {!!message.attachments?.length && (
        <p className="files">
          {message.attachments.map((file, index) =>
            file.path ? (
              <button type="button" key={index} onClick={() => props.onView(file)} title="اعرض الملف">
                <bdi>{file.name}</bdi>
              </button>
            ) : (
              <bdi key={index}>{file.name}</bdi>
            ),
          )}
        </p>
      )}
    </article>
  )
})
