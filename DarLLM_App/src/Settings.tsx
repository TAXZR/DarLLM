import { useEffect, useState } from 'react'
import { textDirection } from './chat/direction'
import { core, type Memory, type Storage } from './core'
import { HomeSettings, type useSuggestions } from './Home'
import { Icon } from './Icon'
import { Logo } from './Logo'
import logo from './logo.json'
import { Section, useAction } from './panel'
import { PhonesSettings } from './Phones'
import { LegalTexts } from './Terms'
import { size } from './text'
import { UpdateSettings } from './Updates'
import type { Update } from './useUpdate'
import { WebSettings } from './WebSettings'
import type { Web } from './useWeb'
import { colours, iconOf, type Colour, type ColourChoice } from './theme'

/** Older versions had a field for each of these. */
const oldFields = [
  { key: 'name', label: 'اسمي' },
  { key: 'university', label: 'الجامعة' },
  { key: 'major', label: 'التخصص' },
  { key: 'language', label: 'لغة الرد المفضلة' },
] as const

const memoryExample = 'مثل اسمك وتخصصك'

/** Puts what older versions saved in separate fields at the top of the one box. */
function allInNotes({ enabled, profile }: Memory): Memory {
  const lines = oldFields.filter(({ key }) => profile[key]).map(({ key, label }) => `${label}: ${profile[key]}`)
  const notes = [...lines, profile.notes].filter(Boolean).join('\n')
  return { enabled, profile: { name: '', university: '', major: '', language: '', notes } }
}

function MemoryForm() {
  const [memory, setMemory] = useState<Memory | null>(null)
  const { act, busy, result } = useAction()
  useEffect(
    () => void act(async () => setMemory(allInNotes((await core.call<{ memory: Memory }>('memory')).memory))),
    [act],
  )

  return (
    <Section title="الذاكرة" about="اكتب أي شي تبي المودل يعرفه عنك في كل المحادثات. ما ينضاف لها شي إلا اللي تكتبه هنا.">
      {memory && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void act(() => core.call('save_memory', { ...memory.profile, enabled: memory.enabled }), 'انحفظت.')
          }}
        >
          <label className="opt">
            <input
              type="checkbox"
              role="switch"
              checked={memory.enabled}
              onChange={(event) => setMemory({ ...memory, enabled: event.target.checked })}
            />
            خل المودل يستخدم الذاكرة
          </label>
          <textarea
            className="memo"
            aria-label="اللي تبي المودل يعرفه عنك"
            // An empty box with "auto" is left to right, and so is its example.
            dir={memory.profile.notes ? textDirection(memory.profile.notes) : 'rtl'}
            rows={7}
            maxLength={4000}
            placeholder={memoryExample}
            value={memory.profile.notes}
            onChange={(event) =>
              setMemory({ ...memory, profile: { ...memory.profile, notes: event.target.value } })
            }
          />
          <div className="btns">
            <button type="submit" className="pri" disabled={busy}>
              احفظ
            </button>
          </div>
        </form>
      )}
      {result}
    </Section>
  )
}

function Prompt() {
  const { act, busy, result } = useAction()
  return (
    <Section title="التعليمات الأساسية" about="الكلام اللي يقراه المودل قبل كل محادثة ويحدد أسلوبه. عدل الملف واحفظه، بعدين طبق التعديل.">
      <div className="btns">
        {core.canOpen && (
          <button type="button" className="sec" disabled={busy} onClick={() => void act(() => core.openPlace('prompt'))}>
            افتح الملف
          </button>
        )}
        <button
          type="button"
          className="sec"
          disabled={busy}
          onClick={() => void act(() => core.call('reload_base_prompt'), 'انطبق التعديل.')}
        >
          طبق التعديل
        </button>
      </div>
      {result}
    </Section>
  )
}

function StorageInfo() {
  const [storage, setStorage] = useState<Storage | null>(null)
  const { act, busy, result } = useAction()
  useEffect(() => void act(async () => setStorage((await core.call<{ storage: Storage }>('storage')).storage)), [act])
  return (
    <Section title="التخزين">
      {storage && (
        <p>
          محادثاتك وبياناتك تاخذ <bdi>{size(storage.data_bytes)}</bdi>، والمساحة الفاضية {core.phone ? 'في الجوال' : 'في القرص'}{' '}
          <bdi>{size(storage.disk_free_bytes)}</bdi>.
        </p>
      )}
      {core.canOpen && (
        <div className="btns">
          <button type="button" className="sec" disabled={busy} onClick={() => void act(() => core.openPlace('data'))}>
            افتح مجلد البيانات
          </button>
        </div>
      )}
      {result}
    </Section>
  )
}

/** The programs of other people inside DarLLM, whose terms ask to be shown. */
function Licenses() {
  const [text, setText] = useState('')
  const { act, busy, result } = useAction()
  return (
    <Section title="الرخص" about="DarLLM فيه برامج مفتوحة المصدر سواها ناس ثانين. هذي أسماؤها وشروطها.">
      {text ? (
        <pre className="legal" dir="ltr" tabIndex={0} aria-label="نص الرخص">
          {text}
        </pre>
      ) : (
        <div className="btns">
          <button
            type="button"
            className="sec"
            disabled={busy}
            onClick={() => void act(async () => setText((await import('./licenses.txt?raw')).default))}
          >
            اعرض الرخص
          </button>
        </div>
      )}
      {result}
    </Section>
  )
}

interface ColoursProps {
  /** An answer is on its way. */
  busy: boolean
  colour: ColourChoice
  onColour: (choice: ColourChoice) => void
  onRestart: (icon: Colour) => Promise<void>
}

/** The page changes at once. The icon belongs to the system, which shows a new one only after a restart. */
function Colours({ busy, colour, onColour, onRestart }: ColoursProps) {
  const [icon, setIcon] = useState<string | null>(null)
  const { result, busy: restarting, act } = useAction()
  useEffect(() => {
    void core.appIcon().then(setIcon, () => {}) // Without it only the page changes.
  }, [])
  const wanted = iconOf(colour)
  return (
    <Section title="اللون">
      <div className="tints">
        {colours.map((value) => (
          <label key={value} className={colour === value ? 'on' : undefined}>
            <input type="radio" name="colour" checked={colour === value} onChange={() => onColour(value)} />
            <Logo tile={value} />
            <span>{logo.colours[value].label}</span>
          </label>
        ))}
      </div>
      <label className="opt">
        <input type="radio" name="colour" checked={colour === 'auto'} onChange={() => onColour('auto')} />
        مثل الجهاز: غيم بالنهار وليل بالليل
      </label>
      {icon && icon !== wanted && (
        <div className="again" role="status">
          <Logo tile={wanted} />
          <p>
            {busy
              ? 'شعار التطبيق بيصير بهذا اللون بعد إعادة التشغيل. انتظر الرد يخلص أول.'
              : `شعار التطبيق بيصير بهذا اللون بعد إعادة التشغيل. كلامك اللي ما أرسلته يبقى${core.phone ? '' : '، والملفات المرفقة ترفقها من جديد'}.`}
          </p>
          <button type="button" className="pri" disabled={busy || restarting} onClick={() => void act(() => onRestart(wanted))}>
            أعد التشغيل
          </button>
        </div>
      )}
      {result}
    </Section>
  )
}

interface Props extends ColoursProps {
  suggestions: ReturnType<typeof useSuggestions>
  web: Web
  ready: boolean
  update: Update
  onUpdate: () => void
  onNews: () => void
  onClose: () => void
}

export function Settings({ suggestions, web, ready, update, onUpdate, onNews, onClose, ...colours }: Props) {
  return (
    <div className="scr">
      <div className="sets">
        <header>
          <h1>الإعدادات</h1>
          <button type="button" className="sec" onClick={onClose}>
            <Icon name="back" />
            ارجع للمحادثة
          </button>
        </header>
        <Colours {...colours} />
        <HomeSettings {...suggestions} />
        {ready && (
          <>
            <MemoryForm />
            <WebSettings web={web} />
            {!core.phone && <Prompt />}
            {core.phones && <PhonesSettings phones={core.phones} />}
            <StorageInfo />
          </>
        )}
        <UpdateSettings update={update} onOpen={onUpdate} onNews={onNews} />
        <Section title="الشروط والخصوصية">
          <LegalTexts />
        </Section>
        <Licenses />
      </div>
    </div>
  )
}
