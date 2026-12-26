import { useCallback, useEffect, useId, useState } from 'react'
import { core, type PluginAction, type PluginInfo, type PluginSource } from './core'
import { Icon } from './Icon'
import { Section, useAction } from './panel'
import { explain } from './text'

const POLL = 2000
/** With more sources than this, a box to search them helps. */
const MANY = 8

/** What one plugin says about itself. A new plugin needs only its own words here. */
const words: Record<string, { about: string; empty: string; add: string; example: string; ask: (source: string) => string }> = {
  github: {
    about: 'خل المودل يقرا مشاريعك في GitHub: الكود والـ issues وسجل التعديلات. يقرا بس اللي تسمح به، وما يقدر يعدل شي.',
    empty: 'ما فيه مستودعات للحين. أضف مستودع عام من تحت.',
    add: 'أضف مستودع عام',
    example: 'github.com/owner/name',
    ask: (source) => `لخص لي مشروع ${source.split('/').at(-1)}`,
  },
}
const unknown = { about: '', empty: '', add: 'أضف', example: '', ask: (source: string) => source }

type Run = (action: PluginAction, source?: string) => Promise<void>

function SignIn({ plugin, busy, run }: { plugin: PluginInfo; busy: boolean; run: Run }) {
  const { state, account, code, url, error } = plugin.sign_in
  const [copied, setCopied] = useState(false)
  if (state === 'unavailable') {
    return <p className="muted">المستودعات الخاصة تحتاج تسجيل دخول، وهو ما تفعل في هذي النسخة للحين. العامة تشتغل بدونه.</p>
  }
  if (state === 'waiting') {
    return (
      <div className="tool">
        <b>اكتب هذا الرمز في صفحة {plugin.name}</b>
        <p className="pin" dir="ltr">
          {code}
        </p>
        <p className="muted">إذا وافقت هناك، يكمل DarLLM من نفسه. لا تكتب الرمز في أي موقع ثاني.</p>
        <div className="btns">
          <button
            type="button"
            className="pri"
            onClick={() => {
              // Without the clipboard the user can still read the code and type it.
              void navigator.clipboard?.writeText(code ?? '').then(() => setCopied(true), () => {})
              core.openLink(url!)
            }}
          >
            انسخ الرمز وافتح الصفحة
          </button>
          <button type="button" className="sec" disabled={busy} onClick={() => void run('sign_out')}>
            الغ
          </button>
        </div>
        {copied && <p className="muted" role="status">انتسخ الرمز.</p>}
      </div>
    )
  }
  if (state === 'signed_in') {
    return (
      <>
        <p>
          داخل بحساب <bdi>{account}</bdi>.
        </p>
        <div className="btns">
          <button type="button" className={plugin.sources.length ? 'sec' : 'pri'} onClick={() => core.openLink(plugin.choose_url!)}>
            اختر من {plugin.name} وش يشوف DarLLM
          </button>
          <button type="button" className="sec" disabled={busy} onClick={() => void run('sign_out')}>
            سجل خروج
          </button>
        </div>
      </>
    )
  }
  return (
    <>
      <p className="muted">تسجيل الدخول اختياري. تحتاجه للمستودعات الخاصة بس.</p>
      {error && (
        <p className="fail" role="alert">
          {explain({ code: error, message: error })}
        </p>
      )}
      <div className="btns">
        <button type="button" className="sec" disabled={busy} onClick={() => void run('sign_in')}>
          سجل دخول {plugin.name}
        </button>
      </div>
    </>
  )
}

function Sources({ sources, busy, run }: { sources: PluginSource[]; busy: boolean; run: Run }) {
  const [wanted, setWanted] = useState('')
  const shown = sources.filter((source) => source.id.toLowerCase().includes(wanted.trim().toLowerCase()))
  return (
    <>
      {sources.length > MANY && (
        <input className="line" type="search" aria-label="دور في المستودعات" placeholder="دور في المستودعات" value={wanted} onChange={(event) => setWanted(event.target.value)} />
      )}
      <div className="opts">
        {shown.map((source) => (
          <div key={source.id} className="own">
            <label className="opt">
              <input
                type="checkbox"
                role="switch"
                checked={source.allowed}
                disabled={busy}
                onChange={() => void run(source.allowed ? 'block' : 'allow', source.id)}
              />
              <bdi>{source.id}</bdi>
              <span className="muted">{source.private ? 'خاص' : 'عام'}</span>
            </label>
            {source.added && (
              <button type="button" className="sec" disabled={busy} aria-label={`شيل ${source.id}`} onClick={() => void run('remove', source.id)}>
                شيله
              </button>
            )}
          </div>
        ))}
        {!shown.length && <p className="muted">ما لقيت مستودع بهالاسم.</p>}
      </div>
    </>
  )
}

function Card({ plugin, onChange }: { plugin: PluginInfo; onChange: (plugins: PluginInfo[]) => void }) {
  const { act, busy, result } = useAction()
  const [name, setName] = useState('')
  const field = useId()
  const say = words[plugin.id] ?? unknown
  const send: Run = useCallback(
    async (action, source) => {
      try {
        const params = { plugin_id: plugin.id, action, ...(source && { source }) }
        onChange((await core.call<{ plugins: PluginInfo[] }>('plugin_action', params)).plugins)
      } catch (error) {
        // A refusal can change things too: the service may have ended the sign-in.
        await core.call<{ plugins: PluginInfo[] }>('plugins').then((now) => onChange(now.plugins), () => {})
        throw error
      }
    },
    [onChange, plugin.id],
  )
  const run: Run = (action, source) => act(() => send(action, source))

  // The user chooses repositories in the browser, then comes back here.
  const signedIn = plugin.sign_in.state === 'signed_in'
  useEffect(() => {
    if (!signedIn) return
    // Quietly: a lost connection matters only when the user asks for something.
    const look = () => void send('refresh').catch(() => {})
    window.addEventListener('focus', look)
    return () => window.removeEventListener('focus', look)
  }, [signedIn, send])

  const allowed = plugin.sources.find((source) => source.allowed)
  return (
    <Section title={plugin.name} about={say.about}>
      <SignIn plugin={plugin} busy={busy} run={run} />
      <div className="srcs">
        {plugin.sources.length ? <Sources sources={plugin.sources} busy={busy} run={run} /> : !signedIn && <p>{say.empty}</p>}
        {signedIn && !plugin.sources.length && <p>ما اخترت أي مستودع للحين. اختر من الزر اللي فوق، ثم ارجع هنا.</p>}
        {allowed && (
          <p className="muted">
            الحين اسأل عنه في الشات، مثل: «<bdi>{say.ask(allowed.id)}</bdi>».
          </p>
        )}
      </div>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void act(async () => {
            await send('add', name)
            setName('')
          })
        }}
      >
        <label htmlFor={field}>{say.add}</label>
        <div className="btns">
          <input id={field} className="line" dir="ltr" maxLength={300} spellCheck={false} autoComplete="off" placeholder={say.example} value={name} onChange={(event) => setName(event.target.value)} />
          <button type="submit" className="sec" disabled={busy || !name.trim()}>
            أضفه
          </button>
        </div>
      </form>
      {result}
    </Section>
  )
}

export function Plugins({ onClose }: { onClose: () => void }) {
  const [plugins, setPlugins] = useState<PluginInfo[] | null>(null)
  const { act, result } = useAction()
  const load = useCallback(async () => setPlugins((await core.call<{ plugins: PluginInfo[] }>('plugins')).plugins), [])
  useEffect(() => void act(load), [act, load])

  const waiting = plugins?.some((plugin) => plugin.sign_in.state === 'waiting')
  useEffect(() => {
    if (!waiting) return
    // One missed answer changes nothing: the next one brings the same news.
    const timer = setInterval(() => void load().catch(() => {}), POLL)
    return () => clearInterval(timer)
  }, [waiting, load])

  return (
    <div className="scr">
      <div className="sets">
        <header>
          <h1>الإضافات</h1>
          <button type="button" className="sec" onClick={onClose}>
            <Icon name="back" />
            ارجع للمحادثة
          </button>
        </header>
        {plugins?.map((plugin) => (
          <Card key={plugin.id} plugin={plugin} onChange={setPlugins} />
        ))}
        {result}
      </div>
    </div>
  )
}
