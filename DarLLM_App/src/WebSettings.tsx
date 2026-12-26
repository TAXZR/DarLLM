import { useState } from 'react'
import { core } from './core'
import { webAbout } from './chat/Web'
import { Section, useAction } from './panel'
import type { Web } from './useWeb'

const KEYS = 'https://app.tavily.com'

export function WebSettings({ web: { status, turn, saveKey } }: { web: Web }) {
  const [key, setKey] = useState('')
  const { act, busy, result } = useAction()
  if (!status) return null
  return (
    <Section title="البحث في النت" about={webAbout}>
      <label className="opt">
        <input
          type="checkbox"
          role="switch"
          checked={status.enabled}
          disabled={busy}
          onChange={(event) => {
            const on = event.target.checked
            void act(() => turn(on))
          }}
        />
        خل DarLLM يبحث إذا احتاج
      </label>
      {status.has_key ? (
        <>
          <p className="muted">البحث يشتغل بمفتاحك.</p>
          <div className="btns">
            <button type="button" className="sec" disabled={busy} onClick={() => void act(() => saveKey(''), 'انحذف المفتاح.')}>
              احذف المفتاح
            </button>
          </div>
        </>
      ) : (
        <>
          <p className="muted">
            يشتغل بدون حساب، بس بعدد محدود. إذا وصلت الحد، سو حساب مجاني في{' '}
            <a
              href={KEYS}
              onClick={(event) => {
                event.preventDefault()
                core.openLink(KEYS)
              }}
            >
              <bdi>Tavily</bdi>
            </a>{' '}
            وحط مفتاحك هنا: 1000 بحث في الشهر.
          </p>
          <form
            className="seek"
            onSubmit={(event) => {
              event.preventDefault()
              void act(async () => {
                await saveKey(key.trim())
                setKey('')
              }, 'انحفظ المفتاح.')
            }}
          >
            <input
              type="password"
              autoComplete="off"
              dir="ltr"
              aria-label="مفتاح Tavily"
              placeholder="tvly-…"
              value={key}
              onChange={(event) => setKey(event.target.value)}
            />
            <button type="submit" className="sec" disabled={busy || !key.trim()}>
              احفظ المفتاح
            </button>
          </form>
        </>
      )}
      {result}
    </Section>
  )
}
