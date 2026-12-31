import { useState } from 'react'
import { Markdown } from './chat/Markdown'
import { core } from './core'
import { Dialog } from './Dialog'
import { Section, useAction } from './panel'
import { explain, size } from './text'
import type { Update } from './useUpdate'

interface WindowProps {
  update: Update
  /** An answer is on its way. */
  busy: boolean
  onClose: () => void
}

/** What is new, and the way to it: download, then install. Neither happens by itself. */
export function UpdateWindow({ update, busy, onClose }: WindowProps) {
  const { status, error } = update
  const [opening, setOpening] = useState(false)
  const offer = status?.offer
  const install = async () => {
    setOpening(true)
    await update.install()
    setOpening(false)
  }
  return (
    <Dialog label="تحديث DarLLM" onClose={onClose}>
      {(close) => (
        <div className="vbox upd">
          <header>
            <b>
              الجديد في <bdi>DarLLM {offer?.version}</bdi>
            </b>
            <button type="button" className="sec" onClick={close}>
              سكر
            </button>
          </header>
          {offer && status && (
            <>
              <div className="vscr" tabIndex={0}>
                {offer.notes ? <Markdown text={offer.notes} live={false} /> : <p>ما فيه تفاصيل لهذا التحديث.</p>}
              </div>
              <footer>
                {!offer.runs ? (
                  <p className="muted">
                    هذا الإصدار يحتاج {core.phone ? 'Android' : 'Windows'} أحدث من اللي عندك، فما أنزله. نسختك الحالية تكمل معك مثل ما هي.
                  </p>
                ) : !status.installs ? (
                  <p className="muted">نسختك تشتغل من مجلد المشروع، فما تتحدث من هنا. التحديث للنسخة المثبتة من ملف التثبيت.</p>
                ) : offer.state === 'running' ? (
                  <div className="prog">
                    <progress max={offer.size} value={offer.done} aria-label="التقدم" />
                    <span className="muted">
                      <bdi>{size(offer.done)}</bdi> من <bdi>{size(offer.size)}</bdi>
                    </span>
                  </div>
                ) : (
                  <p className="muted">
                    {offer.state === 'waiting'
                      ? 'محادثاتك ومودلاتك وإعداداتك تبقى مثل ما هي.'
                      : busy
                        ? 'نزل وتأكدت من توقيعه. انتظر الرد يخلص عشان تثبته.'
                        : core.phone
                          ? 'نزل وتأكدت من توقيعه. بيسألك الجوال قبل ما يثبته، وأول مرة يطلب تسمح لـ DarLLM يثبت التطبيقات.'
                          : 'نزل وتأكدت من توقيعه. بيتسكر DarLLM دقيقة تقريبًا ويفتح لحاله. الملفات المرفقة اللي ما أرسلتها ترفقها من جديد.'}
                  </p>
                )}
                {error && (
                  <p className="fail" role="alert">
                    {explain(error)}
                  </p>
                )}
                <div className="btns">
                  {status.installs && offer.runs && offer.state === 'waiting' && (
                    <button type="button" className="pri" onClick={() => void update.download()}>
                      {offer.done > 0 ? 'كمل التنزيل' : 'نزله'} (<bdi>{size(offer.size)}</bdi>)
                    </button>
                  )}
                  {offer.state === 'running' && (
                    <button type="button" className="sec" onClick={() => void update.stop()}>
                      وقف مؤقتًا
                    </button>
                  )}
                  {offer.runs && offer.state === 'ready' && (
                    <button type="button" className="pri" disabled={busy || opening} onClick={() => void install()}>
                      ثبته الحين
                    </button>
                  )}
                  <button type="button" className="sec" onClick={() => core.openLink(`${status.page}/releases/tag/v${offer.version}`)}>
                    صفحته في GitHub
                  </button>
                </div>
              </footer>
            </>
          )}
        </div>
      )}
    </Dialog>
  )
}

export function UpdateSettings({ update, onOpen, onNews }: { update: Update; onOpen: () => void; onNews: () => void }) {
  const { status, auto } = update
  const { act, busy, result } = useAction()
  const [latest, setLatest] = useState(false)
  if (!status) return null
  return (
    <Section
      title="التحديثات"
      about={
        <>
          نسختك <bdi>{status.version}</bdi>. التحديثات من صفحة DarLLM في GitHub بس، وما يتثبت شي إلا بموافقتك وبعد ما أتأكد من توقيعه.
        </>
      }
    >
      <label className="opt">
        <input type="checkbox" role="switch" checked={auto} onChange={(event) => update.setAuto(event.target.checked)} />
        دور على التحديثات لحالك إذا فيه نت
      </label>
      <div className="btns">
        {status.offer && (
          <button type="button" className="pri" onClick={onOpen}>
            شوف تحديث <bdi>{status.offer.version}</bdi>
          </button>
        )}
        <button type="button" className="sec" disabled={busy} onClick={() => void act(async () => setLatest(!(await update.check())?.offer))}>
          شيك الحين
        </button>
        <button type="button" className="sec" onClick={onNews}>
          وش الجديد في نسختك
        </button>
      </div>
      {result}
      {latest && !busy && !result && !status.offer && (
        <p className="muted" role="status">
          ما فيه نسخة أجدد من نسختك.
        </p>
      )}
    </Section>
  )
}
