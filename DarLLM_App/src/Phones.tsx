import { useCallback, useEffect, useState } from 'react'
import type { PhoneCode, Phones, PhonesStatus } from './core'
import { Icon } from './Icon'
import { Section, useAction } from './panel'

const POLL = 1000

/** Dark on white whatever the colours of the app, because that is what a camera reads. */
function Code({ code }: { code: PhoneCode }) {
  const lines = Array.from({ length: code.size }, (_, y) => code.squares.slice(y * code.size, (y + 1) * code.size))
  const path = lines.flatMap((line, y) => [...line.matchAll(/1+/g)].map((run) => `M${run.index} ${y}h${run[0].length}v1h-${run[0].length}z`)).join('')
  return (
    <svg className="qr" viewBox={`-4 -4 ${code.size + 8} ${code.size + 8}`} role="img" aria-label="رمز الربط" shapeRendering="crispEdges">
      <rect x="-4" y="-4" width={code.size + 8} height={code.size + 8} fill="#fff" />
      <path d={path} fill="#000" />
    </svg>
  )
}

const day = new Intl.DateTimeFormat('ar-SA-u-ca-gregory-nu-latn', { day: 'numeric', month: 'long', hour: 'numeric', minute: '2-digit' })

/** On the computer: lets the user's phone use its model at home. */
export function PhonesSettings({ phones }: { phones: Phones }) {
  const [status, setStatus] = useState<PhonesStatus | null>(null)
  const [code, setCode] = useState<{ picture: PhoneCode; until: number; known: string[] } | null>(null)
  const [news, setNews] = useState('')
  const [removing, setRemoving] = useState<string | null>(null)
  const { act, busy, result } = useAction()
  useEffect(() => void act(async () => setStatus(await phones.status())), [act, phones])

  // The phone does the rest, so look for it while the code is shown.
  useEffect(() => {
    if (!code) return
    let left = false
    const timer = setInterval(async () => {
      const now = await phones.status().catch(() => null)
      if (left || !now) return
      setStatus(now)
      if (now.inviting && Date.now() < code.until) return
      const fresh = now.phones.find((phone) => !code.known.includes(phone.id))
      setCode(null)
      setNews(fresh ? 'انربط جوالك. تقدر تسأل منه الحين.' : 'انتهى وقت الرمز. اطلع رمز جديد إذا تبي تربط.')
    }, POLL)
    return () => {
      left = true
      clearInterval(timer)
    }
  }, [code, phones])
  // A code that nobody sees must not work.
  useEffect(() => () => void phones.cancel().catch(() => {}), [phones])

  const hide = useCallback(() => {
    setCode(null)
    void phones.cancel().catch(() => {})
  }, [phones])
  const on = !!status?.on && status.listening
  const turn = (wanted: boolean) =>
    act(async () => {
      setNews('')
      if (!wanted) hide()
      try {
        await phones.turn(wanted)
      } finally {
        setStatus(await phones.status())
      }
    })

  return (
    <Section
      title="مودل الكمبيوتر على جوالك"
      about="خل تطبيق DarLLM في جوالك يستخدم مودل هذا الكمبيوتر وأنت في البيت. الشغل كله على الكمبيوتر، ومحادثات الجوال تبقى في الجوال."
    >
      {status && (
        <>
          <label className="opt">
            <input type="checkbox" role="switch" checked={on} disabled={busy} onChange={(event) => void turn(event.target.checked)} />
            اسمح لجوالي يستخدم مودل هذا الكمبيوتر
          </label>
          {status.on && !status.listening && !busy && (
            <p className="fail" role="alert">
              كان شغال وما قدر يفتح الاتصال هالمرة. شغله من جديد.
            </p>
          )}
          {!on && (
            <p className="muted">
              أول مرة تشغله ممكن يسألك جدار الحماية في Windows. اسمح للشبكات الخاصة (Private) بس، ولا تسمح للعامة (Public).
            </p>
          )}
          {on && (
            <p className="muted">
              يشتغل طول ما DarLLM مفتوح والكمبيوتر صاحي، وفي الشبكات اللي معلمة خاصة (Private) في Windows بس. الجوال المربوط يسأل المودل ويوصله الرد، وما يشوف محادثاتك ولا ملفاتك هنا.
            </p>
          )}
          {status.phones.length > 0 && (
            <div className="opts">
              {status.phones.map((phone) => (
                <div key={phone.id} className="own">
                  <span className="opt">
                    <bdi>{phone.name}</bdi>
                    <span className="muted">{phone.answering ? 'يستخدم المودل الحين' : `آخر استخدام: ${day.format(phone.seen * 1000)}`}</span>
                  </span>
                  {phone.answering && removing !== phone.id && (
                    <button
                      type="button"
                      className="sec"
                      disabled={busy}
                      onClick={() =>
                        void act(async () => {
                          await phones.stop()
                          setStatus(await phones.status())
                        }, 'وقفت رد الجوال. الربط باقي مثل ما هو.')
                      }
                    >
                      وقف الرد
                    </button>
                  )}
                  {removing === phone.id ? (
                    <span className="sure">
                      <button
                        type="button"
                        className="sec bad"
                        disabled={busy}
                        onClick={() =>
                          void act(async () => {
                            setRemoving(null)
                            setStatus(await phones.remove(phone.id))
                          }, 'انلغى الربط. الجوال هذا ما عاد يقدر يستخدم المودل.')
                        }
                      >
                        الغ ربطه
                      </button>
                      <button type="button" className="sec" onClick={() => setRemoving(null)}>
                        لا، خله
                      </button>
                    </span>
                  ) : (
                    <button type="button" className="sec" disabled={busy} aria-label={`الغ ربط ${phone.name}`} onClick={() => setRemoving(phone.id)}>
                      الغ الربط
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
          {on && code && (
            <div className="pairing">
              <Code code={code.picture} />
              <div>
                <p>
                  <b>صور هذا الرمز من جوالك</b>
                </p>
                <ol>
                  <li>وصل الجوال على نفس شبكة الكمبيوتر.</li>
                  <li>افتح DarLLM في الجوال، ثم «المودلات».</li>
                  <li>اضغط «صور رمز الكمبيوتر».</li>
                </ol>
                <p className="muted">الرمز يشتغل مرة وحدة، ولمدة 5 دقايق. لا ترسل صورته لأحد.</p>
                <button type="button" className="sec" onClick={hide}>
                  اخف الرمز
                </button>
              </div>
            </div>
          )}
          {on && !code && (
            <div className="btns">
              <button
                type="button"
                className="pri"
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    setNews('')
                    const picture = await phones.invite()
                    setCode({ picture, until: Date.now() + picture.seconds * 1000, known: status.phones.map((phone) => phone.id) })
                  })
                }
              >
                <Icon name="plus" />
                اربط جوال
              </button>
            </div>
          )}
          <div aria-live="polite">{news && <p>{news}</p>}</div>
        </>
      )}
      {result}
    </Section>
  )
}
