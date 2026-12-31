import { useEffect, useRef, useState } from 'react'
import { core, type Attachment, type CoreError, type Preview } from '../core'
import { Dialog } from '../Dialog'
import { explain } from '../text'
import { textDirection } from './direction'

const problems: Record<string, string> = {
  empty: 'الملف فاضي.',
  encrypted: 'الملف محمي بكلمة سر.',
  scan: 'الملف صور بدون نص.',
  recording: 'هذا تسجيل. افتحه في برنامجه، وأول ما أفرغه لك يطلع كلامه هنا.',
  unsupported: 'ما أقدر أعرض هذا النوع هنا.',
  damaged: 'الملف خربان أو ما قدرت أفتحه.',
  too_large: 'الملف أكبر من إني أعرضه هنا.',
}

/** When the closed-off reader itself was ended, the words are those of the chat. */
const why = (problem: string) =>
  problem.startsWith('reader_') ? explain({ code: problem, message: '' }) : problems[problem] ?? problems.damaged

const load = (path: string, page: number) => core.call<Preview>('attachment_preview', { path, page })

/** Later PDF pages are drawn only when they are about to be seen. */
function Page({ path, page }: { path: string; page: number }) {
  const box = useRef<HTMLDivElement>(null)
  const [image, setImage] = useState('')
  const [error, setError] = useState<CoreError | null>(null)
  useEffect(() => {
    let open = true
    const watch = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return
        watch.disconnect()
        load(path, page).then(
          (reply) => open && setImage(reply.image ?? ''),
          (reason: CoreError) => open && setError(reason),
        )
      },
      { rootMargin: '600px' },
    )
    watch.observe(box.current!)
    return () => {
      open = false
      watch.disconnect()
    }
  }, [path, page])
  return (
    <div ref={box} className={image ? undefined : 'blank'}>
      {image && <img src={image} alt={`صفحة ${page + 1}`} />}
      {error && <p className="fail">{explain(error)}</p>}
    </div>
  )
}

export function Viewer({ file, onClose }: { file: Attachment; onClose: () => void }) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState<CoreError | null>(null)

  useEffect(() => {
    let open = true
    load(file.path, 0).then(
      (reply) => open && setPreview(reply),
      (reason: CoreError) => open && setError(reason),
    )
    return () => {
      open = false
    }
  }, [file.path])

  return (
    <Dialog label={file.name} onClose={onClose}>
      {(close) => (
      <div className="vbox">
        <header>
          <b>
            <bdi>{file.name}</bdi>
          </b>
          {core.canOpen && (
            <button
              type="button"
              className="sec"
              onClick={() => void core.openAttachment(file.path).then(() => setError(null), setError)}
            >
              افتحه في برنامجه
            </button>
          )}
          <button type="button" className="sec" onClick={close}>
            سكر
          </button>
        </header>
        {error && (
          <p className="fail" role="alert">
            {error.code === 'not_found' ? 'ما لقيت نسخة الملف. ممكن انحذفت.' : explain(error)}
          </p>
        )}
        <div className="vscr" tabIndex={0}>
          {!preview && !error && (
            <p className="muted" role="status">
              أفتح الملف…
            </p>
          )}
          {preview?.kind === 'none' && <p>{why(preview.problem ?? '')}</p>}
          {preview?.kind === 'image' && <img src={preview.image} alt={file.name} />}
          {preview?.kind === 'text' && <pre dir={textDirection(preview.text ?? '')}>{preview.text}</pre>}
          {preview?.kind === 'pages' && (
            <div className="pages">
              <div>
                <img src={preview.image} alt="صفحة 1" />
              </div>
              {Array.from({ length: (preview.pages ?? 1) - 1 }, (_, i) => (
                <Page key={i + 1} path={file.path} page={i + 1} />
              ))}
            </div>
          )}
        </div>
      </div>
      )}
    </Dialog>
  )
}
