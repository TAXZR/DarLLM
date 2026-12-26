import { useMemo, useState } from 'react'
import { core, type Conversation } from './core'
import { Icon } from './Icon'
import { Logo } from './Logo'
import { groupByDay } from './text'

export type Screen = 'chat' | 'models' | 'plugins' | 'settings'

interface Props {
  open: boolean
  busy: boolean
  /** null until they are read. */
  conversations: Conversation[] | null
  /** They could not be read, and the reason is shown elsewhere. */
  failed: boolean
  currentId: string | null
  onOpen: (id: string) => void
  onDelete: (id: string) => void
  onNew: () => void
  screen: Screen
  onScreen: (screen: Screen) => void
}

export function Sidebar({ open, busy, conversations, failed, currentId, onOpen, onDelete, onNew, screen, onScreen }: Props) {
  const [query, setQuery] = useState('')
  /** The conversation that the user is asked about. */
  const [removing, setRemoving] = useState<string | null>(null)
  const groups = useMemo(() => {
    const wanted = query.trim().toLowerCase()
    return groupByDay(
      (conversations ?? []).filter((c) => c.title.toLowerCase().includes(wanted)),
      new Date(),
    )
  }, [conversations, query])
  return (
    <aside className={open ? 'side open' : 'side'}>
      <svg className="cloud" viewBox="0 0 340 120" aria-hidden="true">
        <path className="k1" d="M20 120c-6-34 24-52 48-40 8-34 58-40 74-8 24-16 54 0 54 24 26-10 54 4 56 24z" />
        <path className="k2" d="M90 120c0-26 26-36 44-26 10-24 48-24 58 0 26-12 58 2 62 26z" />
      </svg>
      <div className="bar">
        <div className="brand">
          <Logo />
          DarLLM
        </div>
      </div>
      <button type="button" className={currentId === null && screen === 'chat' ? 'new on' : 'new'} onClick={onNew} disabled={busy}>
        <Icon name="pen" />
        محادثة جديدة
      </button>
      <input
        className="find"
        type="search"
        aria-label="دور في المحادثات"
        placeholder="دور في المحادثات"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      <nav className="hist" aria-label="المحادثات">
        {groups.map((group) => (
          <section key={group.label}>
            <h2>{group.label}</h2>
            {group.items.map((c) =>
              removing === c.id ? (
                <div key={c.id} className="sure" role="group" aria-label={`حذف ${c.title}`}>
                  <span>تحذفها مع ملفاتها؟ ما ترجع.</span>
                  <button
                    type="button"
                    className="sec bad"
                    disabled={busy}
                    onClick={() => {
                      setRemoving(null)
                      onDelete(c.id)
                    }}
                  >
                    احذف
                  </button>
                  <button type="button" className="sec" autoFocus onClick={() => setRemoving(null)}>
                    لا
                  </button>
                </div>
              ) : (
                <div key={c.id} className={c.id === currentId && screen === 'chat' ? 'hs on' : 'hs'}>
                  <button
                    type="button"
                    aria-current={c.id === currentId && screen === 'chat' ? 'page' : undefined}
                    disabled={busy}
                    title={c.title}
                    onClick={() => onOpen(c.id)}
                  >
                    <span dir="auto">{c.title}</span>
                  </button>
                  <button
                    type="button"
                    className="bin"
                    disabled={busy}
                    aria-label={`احذف محادثة ${c.title}`}
                    title="احذف المحادثة"
                    onClick={() => setRemoving(c.id)}
                  >
                    <Icon name="bin" />
                  </button>
                </div>
              ),
            )}
          </section>
        ))}
        {groups.length === 0 && !(failed && !conversations) && (
          <p className="muted">{!conversations ? 'أجيب محادثاتك…' : query ? 'ما لقيت محادثة بهالاسم.' : 'محادثاتك بتطلع هنا.'}</p>
        )}
      </nav>
      {(
        [
          ['models', 'box', 'المودلات'],
          ['plugins', 'plug', 'الإضافات'],
          ['settings', 'gear', 'الإعدادات'],
        ] as const
      )
        .filter(([name]) => !core.phone || name !== 'plugins')
        .map(([name, icon, label]) => (
        <button
          type="button"
          key={name}
          className={screen === name ? 'new on' : 'new'}
          onClick={() => onScreen(name)}
          aria-current={screen === name ? 'page' : undefined}
        >
          <Icon name={icon} />
          {label}
        </button>
      ))}
    </aside>
  )
}
