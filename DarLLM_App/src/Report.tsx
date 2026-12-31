import { useEffect, useRef } from 'react'
import { textDirection } from './chat/direction'
import { core, type ReportKind } from './core'
import { Dialog } from './Dialog'
import { explain } from './text'
import { enough, MOST, type Report } from './useReport'

const kinds: { value: ReportKind; label: string; example: string }[] = [
  { value: 'problem', label: 'مشكلة', example: 'وش كنت تسوي، ووش صار؟ إذا المشكلة في مودل، اكتب اسمه.' },
  { value: 'idea', label: 'ملاحظة أو اقتراح', example: 'وش تتمنى يتغير أو ينضاف؟' },
]

/** What the user writes here is published, so it says so beside the button. */
export function ReportWindow({ report, onClose }: { report: Report; onClose: () => void }) {
  const { kind, text, status, sending, sent, error, look, write, send, again } = report
  const words = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    void look()
    // On a phone that would bring the keyboard over the text.
    if (!core.phone) words.current?.focus()
  }, [look])
  const page = (
    <button type="button" className="sec" onClick={() => core.openLink(sent ? `${status!.page}/${sent}` : status!.page)}>
      {sent ? 'شوفه في GitHub' : 'صفحة البلاغات في GitHub'}
    </button>
  )
  return (
    <Dialog label="بلغ عن مشكلة" onClose={onClose}>
      {(close) => (
        <div className="vbox upd rep">
          <header>
            <b>بلغ عن مشكلة أو اكتب ملاحظة</b>
            <button type="button" className="sec" onClick={close}>
              سكر
            </button>
          </header>
          {sent ? (
            <footer>
              <p role="status">
                وصل بلاغك، ورقمه <bdi>{sent}</bdi>. شكرًا لك.
              </p>
              <div className="btns">
                {status && page}
                <button type="button" className="sec" onClick={again}>
                  اكتب بلاغ ثاني
                </button>
              </div>
            </footer>
          ) : (
            <form
              onSubmit={(event) => {
                event.preventDefault()
                void send()
              }}
            >
              <div className="seg">
                {kinds.map(({ value, label }) => (
                  <label key={value}>
                    <input type="radio" name="report" checked={kind === value} disabled={sending} onChange={() => write(value, text)} />
                    <span>{label}</span>
                  </label>
                ))}
              </div>
              <textarea
                ref={words}
                className="memo"
                aria-label="بلاغك"
                dir={text ? textDirection(text) : 'rtl'}
                rows={7}
                maxLength={MOST}
                disabled={sending}
                placeholder={kinds.find(({ value }) => value === kind)!.example}
                value={text}
                onChange={(event) => write(kind, event.target.value)}
              />
              <p>
                <b>البلاغ عام:</b> ينكتب في صفحة DarLLM على GitHub ويقدر أي أحد يقراه، فلا تكتب فيه اسمك أو رقمك أو شي خاص.
              </p>
              <p className="muted">
                {status ? (
                  <>
                    يروح معه إصدار التطبيق والنظام بس: <bdi>DarLLM {status.version}</bdi>، <bdi>{status.system}</bdi>. محادثاتك وملفاتك ما ينرسل منها شي.
                  </>
                ) : (
                  'يروح معه إصدار التطبيق والنظام بس. محادثاتك وملفاتك ما ينرسل منها شي.'
                )}
              </p>
              {error && (
                <p className="fail" role="alert">
                  {explain(error)}
                </p>
              )}
              <div className="btns">
                {error?.code === 'report_closed' && status && page}
                <button type="submit" className="pri" disabled={sending || !enough(text)}>
                  {sending ? 'أرسله…' : 'أرسل البلاغ'}
                </button>
              </div>
            </form>
          )}
        </div>
      )}
    </Dialog>
  )
}
