import { useCallback, useEffect, useRef, useState } from 'react'
import { core, type MediaKind, type MediaList } from './core'
import { isRunning, Offer } from './Offer'
import { Section, useAction } from './panel'

const POLL = 1000

const kinds: { kind: MediaKind; title: string; about: string; used: string; slow: string }[] = [
  {
    kind: 'images',
    title: 'الرسم',
    about: 'اضغط زر الصورة جنب خانة الكتابة، واكتب وش تبيني أرسم لك.',
    used: 'هذا اللي يرسم لك.',
    slow: '، وبدون كرت شاشة قوي الصورة ممكن تاخذ دقايق',
  },
  {
    kind: 'listening',
    title: 'التسجيلات والفيديو',
    about: 'أرفق تسجيل أو رسالة صوتية أو فيديو، وأكتب لك وش انقال فيه.',
    used: 'هذا اللي يسمع التسجيلات.',
    slow: '، وعلى جهازك ياخذ وقت أطول من التسجيل نفسه',
  },
  {
    kind: 'voices',
    title: 'القراءة بصوت',
    about: 'زر السماعة تحت كل رد يقراه لك بصوت.',
    used: 'هذا اللي يقرا لك.',
    slow: '، وأبطأ على جهازك',
  },
]

interface Props {
  show?: MediaKind
  /** The user's answer about the specs. The list depends on it. */
  asked: boolean | null
  onChange: () => Promise<void>
}

/** The models for pictures, recordings and reading aloud. */
export function Media({ show, asked, onChange }: Props) {
  const [list, setList] = useState<MediaList | null>(null)
  const { act, busy, result } = useAction()
  const target = useRef<HTMLDivElement>(null)

  const load = useCallback(async () => {
    setList(await core.call<MediaList>('media_list'))
    await onChange()
  }, [onChange])
  useEffect(() => void act(load), [act, load, asked])
  const loaded = !!list
  useEffect(() => {
    if (loaded && show) target.current?.scrollIntoView?.({ block: 'start' })
  }, [loaded, show])

  const running = isRunning(list?.job ?? null)
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => {
      // One missed answer changes nothing: the next one brings the same news.
      void core.call<MediaList>('media_list').then(
        (now) => (isRunning(now.job) ? setList(now) : load()),
        () => {},
      )
    }, POLL)
    return () => clearInterval(timer)
  }, [running, load])

  const change = (method: Parameters<typeof core.call>[0], model_id?: string) =>
    void act(async () => {
      try {
        await core.call(method, model_id ? { model_id } : undefined)
      } finally {
        await load()
      }
    })

  return (
    <>
      {kinds.map(({ kind, title, about, used, slow }) => (
        <div key={kind} className="kind" ref={kind === show ? target : undefined}>
          <Section title={title} about={about}>
            <ul className="offers">
              {list?.models
                .filter((model) => model.kind === kind)
                .map((model) => (
                  <Offer
                    key={model.id}
                    model={model}
                    job={list.job?.id === model.id ? list.job : null}
                    used={model.used}
                    usedText={used}
                    slowText={slow}
                    busy={busy}
                    blocked={running}
                    onDownload={() => change('download_media', model.id)}
                    onPause={() => change('pause_media')}
                    onDiscard={() => change('discard_media', model.id)}
                    onUse={() => change('choose_media', model.id)}
                    onRemove={() => change('remove_media', model.id)}
                  />
                ))}
            </ul>
          </Section>
        </div>
      ))}
      <p className="muted">أول مودل من كل نوع ينزل معه محركه لحاله، وحجم المحرك من 12 إلى 35 MB.</p>
      {result}
    </>
  )
}
