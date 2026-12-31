import { useEffect, useState } from 'react'
import { core } from './core'
import { Dialog } from './Dialog'
import { Logo } from './Logo'
import { legalTitle, points, summary, TERMS_DATE, TERMS_VERSION, type Legal } from './terms'
import { useTheme } from './theme'
import { skipNewsIfFirst } from './WhatsNew'

/** Where it is stored which version of the terms the user agreed to. */
export const AGREED = 'terms.agreed'
export const hasAgreed = () => localStorage.getItem(AGREED) === TERMS_VERSION

function Text({ which, onClose }: { which: Legal; onClose: () => void }) {
  return (
    <Dialog label={legalTitle[which]} onClose={onClose}>
      {(close) => (
        <div className="vbox">
          <Back onBack={close} />
          <header>
            <b>{legalTitle[which]}</b>
            <button type="button" className="sec" onClick={close}>
              سكر
            </button>
          </header>
          <div className="vscr terms" tabIndex={0}>
            {points(which, core.phone).map(({ title, text }) => (
              <section key={title}>
                <h2>{title}</h2>
                <p>{text}</p>
              </section>
            ))}
            <p className="muted">آخر تحديث: {TERMS_DATE}</p>
          </div>
        </div>
      )}
    </Dialog>
  )
}

/** Android's back button closes the text, not the app. */
function Back({ onBack }: { onBack: () => void }) {
  useEffect(() => core.onBack(onBack), [])
  return null
}

/** The two buttons that open the whole text. */
export function LegalTexts() {
  const [open, setOpen] = useState<Legal | null>(null)
  return (
    <>
      <div className="btns">
        {(['terms', 'privacy'] as const).map((which) => (
          <button key={which} type="button" className="sec" onClick={() => setOpen(which)}>
            {legalTitle[which]}
          </button>
        ))}
      </div>
      {open && <Text which={open} onClose={() => setOpen(null)} />}
    </>
  )
}

/** The first screen. Nothing else starts before the user agrees. */
export function Agree({ onAgree }: { onAgree: () => void }) {
  useTheme()
  return (
    <main className="agree">
      <div>
        <Logo />
        <h1>قبل ما تبدأ</h1>
        <dl>
          {summary(core.phone).map(({ title, text }) => (
            <div key={title}>
              <dt>{title}</dt>
              <dd>{text}</dd>
            </div>
          ))}
        </dl>
        <LegalTexts />
        <p className="muted">إذا ضغطت «موافق» فأنت موافق على شروط الاستخدام وقريت سياسة الخصوصية. تلقاهم بعدين في الإعدادات.</p>
        <button
          type="button"
          className="pri"
          onClick={() => {
            skipNewsIfFirst()
            localStorage.setItem(AGREED, TERMS_VERSION)
            onAgree()
          }}
        >
          موافق، ابدأ
        </button>
      </div>
    </main>
  )
}
