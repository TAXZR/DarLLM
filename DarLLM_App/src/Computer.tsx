import { useEffect, useRef, useState } from 'react'
import { CoreError, type ComputerLink, type ComputerStatus } from './core'
import { Section, useAction } from './panel'
import { readCode } from './readCode'
import { explain } from './text'

/** On the phone: pairs it with the user's computer, whose model then answers. */
export function ComputerModel({ link, onChange }: { link: ComputerLink; onChange: () => Promise<void> }) {
  const [status, setStatus] = useState<ComputerStatus | null>(null)
  const [leaving, setLeaving] = useState(false)
  /** The computer of a code, until the user says that it is theirs. */
  const [asked, setAsked] = useState<{ code: string; name: string } | null>(null)
  const camera = useRef<HTMLInputElement>(null)
  const album = useRef<HTMLInputElement>(null)
  const { act, busy, result } = useAction()
  useEffect(
    () =>
      void act(async () => {
        const known = await link.status(false)
        setStatus(known)
        if (known.computer) setStatus(await link.status(true))
      }),
    [act, link],
  )

  const take = (input: HTMLInputElement) => {
    const photo = input.files?.[0]
    input.value = '' // So that the same photo can be chosen again.
    if (!photo) return
    void act(async () => {
      const code = await readCode(photo).catch(() => null)
      if (!code) throw new CoreError('computer_no_code', 'There is no code in the photo.')
      setAsked({ code, name: await link.name(code) })
    })
  }
  const pair = (code: string) =>
    act(async () => {
      setAsked(null)
      setStatus(await link.pair(code))
      await onChange()
    }, 'انربط الكمبيوتر، ومودله هو اللي يرد عليك الحين.')
  const photo = (box: typeof camera, capture: boolean) => (
    <input ref={box} type="file" accept="image/*" capture={capture ? 'environment' : undefined} hidden onChange={(event) => take(event.target)} />
  )

  const computer = status?.computer
  return (
    <Section
      title="مودل كمبيوترك"
      about="إذا عندك DarLLM على كمبيوتر، يقدر جوالك يستخدم مودله وأنت في البيت. يناسبك إذا جوالك ما يشغل مودل قوي."
    >
      {photo(camera, true)}
      {photo(album, false)}
      {!computer && asked && (
        <div role="group" aria-label="تأكيد الربط">
          <p>
            <b>
              تربط جوالك مع <bdi>{asked.name}</bdi>؟
            </b>
          </p>
          <p className="muted">
            إذا ربطته يصير مودله هو اللي يرد عليك، ويوصله كلامك في المحادثات وذاكرتك. اربط كمبيوترك أنت بس، وإذا الاسم ما تعرفه لا تكمل.
          </p>
          <div className="btns">
            <button type="button" className="pri" disabled={busy} onClick={() => void pair(asked.code)}>
              إيه، اربطه
            </button>
            <button type="button" className="sec" disabled={busy} onClick={() => setAsked(null)}>
              لا
            </button>
          </div>
        </div>
      )}
      {status && !computer && !asked && (
        <>
          <p>في الكمبيوتر افتح «الإعدادات»، ثم «مودل الكمبيوتر على جوالك»، واضغط «اربط جوال». بعدها صور الرمز اللي يطلع لك.</p>
          <div className="btns">
            <button type="button" className="pri" disabled={busy} onClick={() => camera.current?.click()}>
              {busy ? 'أربط…' : 'صور رمز الكمبيوتر'}
            </button>
            <button type="button" className="sec" disabled={busy} onClick={() => album.current?.click()}>
              اختر صورة الرمز
            </button>
          </div>
        </>
      )}
      {computer && (
        <>
          <p>
            مربوط مع <bdi>{computer.name}</bdi>
            {computer.model && (
              <>
                ، والمودل اللي عليه: <bdi>{computer.model}</bdi>
              </>
            )}
            .
          </p>
          <p className="muted">إذا اخترته من قائمة «مودلاتك»، تروح رسايلك مشفرة لكمبيوترك وبس. المحادثة تبقى في جوالك.</p>
          {status.problem && !busy && (
            <p className="fail" role="alert">
              {explain(status.problem)}
            </p>
          )}
          <div className="btns">
            <button type="button" className="sec" disabled={busy} onClick={() => void act(async () => {
              setStatus(await link.status(true))
              await onChange()
            })}>
              {busy ? 'أتصل بالكمبيوتر…' : 'جرب الاتصال'}
            </button>
            {leaving ? (
              <span className="sure">
                <button
                  type="button"
                  className="sec bad"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      setLeaving(false)
                      setStatus(await link.forget())
                      await onChange()
                    }, 'انلغى الربط.')
                  }
                >
                  الغه
                </button>
                <button type="button" className="sec" onClick={() => setLeaving(false)}>
                  لا، خله
                </button>
              </span>
            ) : (
              <button type="button" className="sec" disabled={busy} onClick={() => setLeaving(true)}>
                الغ الربط
              </button>
            )}
          </div>
        </>
      )}
      {result}
    </Section>
  )
}
