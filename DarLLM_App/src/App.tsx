import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Composer, DRAFT } from './chat/Composer'
import { Message } from './chat/Message'
import { StepsPanel } from './chat/Steps'
import { useChat } from './chat/useChat'
import { useSpeech } from './chat/useSpeech'
import { Viewer } from './chat/Viewer'
import { useFollowScroll } from './chat/useFollowScroll'
import { core, type Attachment, type ChatMode, type EditStep, type MediaKind, type MediaStatus } from './core'
import { Home, SUGGESTIONS_OFF, useSuggestions } from './Home'
import { Icon } from './Icon'
import { ReportWindow } from './Report'
import { Settings } from './Settings'
import { Models } from './Models'
import { FellBack, shortPlace, usePlacement } from './Placement'
import { Plugins } from './Plugins'
import { Sidebar, type Screen } from './Sidebar'
import { Agree, AGREED, hasAgreed } from './Terms'
import { explain } from './text'
import { useCalm, useTheme, type Colour } from './theme'
import { useCoreStatus } from './useCoreStatus'
import { UpdateWindow } from './Updates'
import { useLeaving } from './useLeaving'
import { useReport } from './useReport'
import { UPDATE_CLOSED, UPDATES_OFF, useUpdate } from './useUpdate'
import { useWeb } from './useWeb'
import { NEWS_SEEN, NewsWindow, useNews } from './WhatsNew'
import { Heavy, useCrawl, useWeight, WEIGHT_CLOSED } from './Weight'

/** Where it is stored that the user closed the note about having no model. */
const NO_MODEL_CLOSED = 'no_model.closed'
/** As long as "fold-out" in styles.css. */
const FOLD_MS = 420

/** A screen over the conversation. While it leaves it can be seen, but not used. */
function Page({ leaving, covered, children }: { leaving: boolean; covered: boolean; children: ReactNode }) {
  return (
    <div className={covered ? 'page under' : leaving ? 'page out' : 'page'} inert={leaving} aria-hidden={leaving}>
      {children}
    </div>
  )
}

export function App() {
  const [agreed, setAgreed] = useState(hasAgreed)
  return agreed ? <Main /> : <Agree onAgree={() => setAgreed(true)} />
}

function Main() {
  const { choice, choose } = useTheme()
  const calm = useCalm()
  const draft = useRef('')
  const suggest = useRef((_: string) => {})
  const suggestions = useSuggestions()
  /** What must survive that the app closes and opens again. */
  const kept = useCallback(() => {
    const stored = ['theme', NO_MODEL_CLOSED, UPDATES_OFF, UPDATE_CLOSED, SUGGESTIONS_OFF, WEIGHT_CLOSED, AGREED, NEWS_SEEN].map((key) => [key, localStorage.getItem(key) ?? ''])
    return { ...Object.fromEntries(stored), [DRAFT]: draft.current }
  }, [])
  const restartWithIcon = useCallback((icon: Colour) => core.restartWithIcon(icon, kept()), [kept])
  const update = useUpdate(kept)
  const [updating, setUpdating] = useState(false)
  const whatsNew = useNews()
  const report = useReport()
  const [reporting, setReporting] = useState(false)
  const { status, running, restart, recheck, markLost } = useCoreStatus(core)
  const ready = status.state === 'ready'
  const engine = ready ? status.engine : undefined
  const [noModelClosed, setNoModelClosed] = useState(() => !!localStorage.getItem(NO_MODEL_CLOSED))
  const closeNoModel = useCallback((closed: boolean) => {
    localStorage.setItem(NO_MODEL_CLOSED, closed ? '1' : '')
    setNoModelClosed(closed)
  }, [])
  // With a model the note is over, so losing the last one later is said again.
  useEffect(() => {
    if (engine === 'ready') closeNoModel(false)
  }, [engine, closeNoModel])
  const chat = useChat(core, running)
  const { box, content, follow, stay } = useFollowScroll(calm, !chat.messages.length)
  const [menu, setMenu] = useState(false)
  const [viewed, setViewed] = useState<Attachment | null>(null)
  const [screen, setScreen] = useState<Screen>('chat')
  /** Whose steps the panel holds. They stay while it slides shut. */
  const [panel, setPanel] = useState<{ id?: number; open: boolean }>({ open: false })
  const { send, edit, showVersion, messages, currentId, view } = chat
  const [media, setMedia] = useState<MediaStatus | null>(null)
  const web = useWeb(ready)
  const { placement, look: lookAtPlace, retry: retryCard } = usePlacement(ready, messages.at(-1)?.status)
  const { weight, look: weigh } = useWeight(ready, ready ? status.model : null, screen === 'models')
  const crawled = useCrawl(messages.at(-1), core.phone || !!weight, !!placement)
  const { speech, read, stop: hush } = useSpeech(core)
  /** The kind of model that the user is missing. */
  const [wanted, setWanted] = useState<MediaKind | undefined>()

  const loadMedia = useCallback(
    () => core.call<MediaStatus>('media_status').then(setMedia, () => {}), // Without it the buttons lead to the models.
    [],
  )
  useEffect(() => {
    if (ready && !core.phone) void loadMedia()
  }, [ready, loadMedia])
  const modelsChanged = useCallback(async () => {
    await Promise.all([recheck(), ...(core.phone ? [] : [loadMedia(), lookAtPlace(), weigh()])])
  }, [recheck, loadMedia, lookAtPlace, weigh])
  const need = useCallback((kind: MediaKind) => {
    setWanted(kind)
    setScreen('models')
  }, [])
  const canSpeak = !!media?.voices
  const heard = speech?.state === 'failed' ? undefined : speech?.id
  const speak = useCallback(
    (id: number, text: string) => (heard === id ? hush() : canSpeak ? void read(id, text) : need('voices')),
    [heard, hush, canSpeak, read, need],
  )
  // Another conversation, so its answers are no longer on the screen.
  useEffect(() => hush, [view, hush])

  // Jump, not glide, when a stored conversation opens. A new one starts at the top.
  const empty = !messages.length
  useEffect(() => {
    if (box.current) box.current.scrollTop = empty ? 0 : box.current.scrollHeight
    if (!empty) follow()
  }, [view, box, follow])

  const submit = useCallback(
    (text: string, attachments: Attachment[] = [], mode: ChatMode = 'auto', steps?: EditStep[]) => {
      follow()
      return send(text, attachments, mode, steps)
    },
    [follow, send],
  )

  const resend = useCallback(
    (id: number, text: string) => {
      follow()
      void edit(id, text)
    },
    [follow, edit],
  )
  const turnTo = useCallback(
    (id: number, version: number) => {
      stay()
      void showVersion(id, version)
    },
    [stay, showVersion],
  )

  /** The screen that slides away while the new one comes in. */
  const left = useLeaving(screen, calm)
  const shutting = useLeaving(menu, calm)
  const noModel = engine === 'no_model' && screen !== 'models' && !noModelClosed
  const noModelLeaving = useLeaving(noModel, calm, FOLD_MS) === true
  const news = update.news && screen !== 'settings'
  const newsLeaving = useLeaving(news, calm, FOLD_MS) === true
  const page = (name: Screen) => ({
    shown: screen === name || left === name,
    leaving: screen !== name,
    /** Another screen covers it, so it does not go back to where that one comes from. */
    covered: screen !== name && screen !== 'chat',
  })

  const inside = whatsNew.open || updating || reporting || menu || screen !== 'chat'
  useEffect(() => {
    if (!inside) return
    return core.onBack(() => {
      if (whatsNew.open) return whatsNew.close()
      if (document.querySelector('dialog[open] .terms')) return // It closes itself.
      if (updating) setUpdating(false)
      else if (reporting) setReporting(false)
      else if (menu) setMenu(false)
      else setScreen('chat')
    })
  }, [inside, whatsNew.open, updating, reporting, menu])

  const last = messages.at(-1)
  const streaming = last?.status === 'thinking' || last?.status === 'streaming'
  // The panel opens with a plan and closes with the answer. The message can open it again.
  const working = streaming && !!last?.steps?.length
  useEffect(() => {
    setPanel((now) => (working ? { id: last!.id, open: true } : { ...now, open: false }))
  }, [working, last?.id])
  const toggleSteps = useCallback((id: number) => setPanel((now) => ({ id, open: now.id !== id || !now.open })), [])
  const planned = messages.find((m) => m.id === panel.id)
  const lost = [last?.error, chat.loadError].find((error) => error?.code === 'core_down')
  // An old failed message stays on screen after a restart, so it is reported only once.
  useEffect(() => {
    if (lost) markLost(lost)
  }, [lost, markLost])
  // The engine can close, or its last model can go, between two questions.
  const failure = (last?.error ?? messages.find((m) => m.retry)?.retry?.error)?.code
  useEffect(() => {
    if (failure === 'runtime_unavailable' || failure === 'no_model') void recheck().catch(() => {})
  }, [last?.id, failure, recheck])
  const title = chat.conversations?.find((c) => c.id === currentId)?.title

  return (
    <div className="root">
      {(menu || shutting) && (
        <button
          type="button"
          className={menu ? 'scrim' : 'scrim out'}
          aria-label="سكر القائمة"
          inert={!menu}
          onClick={() => setMenu(false)}
        />
      )}
      <Sidebar
        open={menu}
        busy={chat.busy || !running}
        failed={status.state === 'failed' || !!chat.loadError}
        conversations={chat.conversations}
        currentId={currentId}
        onOpen={(id) => {
          setMenu(false)
          setScreen('chat')
          void chat.open(id)
        }}
        onDelete={(id) => void chat.remove(id)}
        onRename={(id, title) => void chat.rename(id, title)}
        onNew={() => {
          setMenu(false)
          setScreen('chat')
          chat.startNew()
        }}
        screen={screen}
        onScreen={(name) => {
          setMenu(false)
          setWanted(undefined)
          setScreen(name)
        }}
        onReport={
          core.reports &&
          (() => {
            setMenu(false)
            setReporting(true)
          })
        }
      />
      <main className="sheet">
        <header className="top">
          <button type="button" className="ib mn" onClick={() => setMenu(true)} aria-label="القائمة">
            <Icon name="menu" />
          </button>
          <b dir="auto">{screen === 'chat' ? title : ''}</b>
          {ready && status.model && <bdi className="model">{status.model}</bdi>}
          {ready && placement && (
            <button type="button" className="where" onClick={() => setScreen('models')} title="وين يشتغل المودل">
              {shortPlace(placement)}
            </button>
          )}
        </header>

        {status.state === 'failed' ? (
          <div className="note" role="alert">
            <span>{explain(status.error)}</span>
            <button type="button" className="sec" onClick={() => void restart()}>
              شغله من جديد
            </button>
          </div>
        ) : engine === 'no_engine' ? (
          <div className="note" role="status">
            <span>{explain({ code: 'runtime_unavailable', message: '' })}</span>
            {screen !== 'models' && (
              <button type="button" className="sec" onClick={() => setScreen('models')}>
                افتح المودلات
              </button>
            )}
          </div>
        ) : chat.loadError && !noModel ? (
          <div className="note" role="alert">
            {explain(chat.loadError)}
          </div>
        ) : null}
        {(noModel || noModelLeaving) && (
          <div className={noModel ? 'fold' : 'fold out'} inert={!noModel}>
            <div>
              <div className="note can-shut" role="status">
                <button type="button" className="ib x shut" onClick={() => closeNoModel(true)} aria-label="سكر التنبيه">
                  ×
                </button>
                <span>{explain({ code: 'no_model', message: '' })}</span>
                <button type="button" className="sec" onClick={() => setScreen('models')}>
                  افتح المودلات
                </button>
              </div>
            </div>
          </div>
        )}

        <FellBack placement={placement} shown={screen !== 'models'} calm={calm} busy={chat.busy} foldMs={FOLD_MS} onRetry={retryCard} />
        <Heavy weight={weight} name={ready ? status.model : null} placement={placement} crawled={crawled} shown={ready && screen !== 'models'} calm={calm} foldMs={FOLD_MS} onLook={weigh} onModels={() => setScreen('models')} />

        {(news || newsLeaving) && (
          <div className={news ? 'fold' : 'fold out'} inert={!news}>
            <div>
              <div className="note can-shut" role="status">
                <button type="button" className="ib x shut" onClick={update.close} aria-label="سكر تنبيه التحديث">
                  ×
                </button>
                <span>
                  فيه تحديث جديد: <bdi>DarLLM {update.status?.offer?.version}</bdi>
                </span>
                <button type="button" className="sec" onClick={() => setUpdating(true)}>
                  شوف وش الجديد
                </button>
              </div>
            </div>
          </div>
        )}

        <div className="stage">
        {page('models').shown && ready && (
          <Page {...page('models')}>
            <Models show={wanted} placement={placement} answering={chat.busy} onRetryCard={retryCard} onChange={modelsChanged} onClose={() => setScreen('chat')} />
          </Page>
        )}
        {page('plugins').shown && ready && (
          <Page {...page('plugins')}>
            <Plugins onClose={() => setScreen('chat')} />
          </Page>
        )}
        {page('settings').shown && (
          <Page {...page('settings')}>
            <Settings suggestions={suggestions} web={web} ready={ready} busy={chat.busy} colour={choice} onColour={choose} onRestart={restartWithIcon} update={update} onUpdate={() => setUpdating(true)} onNews={whatsNew.show} onClose={() => setScreen('chat')} />
          </Page>
        )}
        {/* Hidden, not removed: a running answer and an unsent draft must survive. */}
        <div
          className={!page('chat').shown || !left ? 'talk' : page('chat').leaving ? 'talk out' : 'talk in'}
          hidden={!page('chat').shown}
          inert={page('chat').leaving}
        >
          <div className="chat">
          <div className="scr" ref={box}>
            <div ref={content}>
              <div className={messages.length ? 'list' : 'hello'} key={view}>
              {messages.length ? (
                messages.map((m) => <Message key={m.id} message={m} calm={calm} onAnswer={chat.answer} onView={setViewed} onSteps={toggleSteps} speech={speech?.id === m.id ? speech : undefined} onSpeak={speak} busy={chat.busy || !ready} onEditing={stay} onEdit={resend} onVersion={turnTo} />)
              ) : (
                <Home conversations={suggestions.on ? chat.conversations : null} onPick={(text) => suggest.current(text)} />
              )}
              </div>
            </div>
          </div>
          <Composer draft={draft} suggest={suggest} web={web.status?.enabled} onWeb={web.turn} busy={chat.busy || !ready} streaming={chat.busy && streaming} canDraw={!!media?.images} onNeedDrawing={() => need('images')} onSend={submit} onStop={chat.stop} onView={setViewed} />
          </div>
          <StepsPanel
            steps={planned?.steps ?? []}
            live={working && planned === last}
            open={panel.open && !!planned?.steps?.length}
            onClose={() => setPanel((now) => ({ ...now, open: false }))}
          />
        </div>
        </div>
      </main>
      {updating && <UpdateWindow update={update} busy={chat.busy} onClose={() => setUpdating(false)} />}
      {whatsNew.open && <NewsWindow onClose={whatsNew.close} />}
      {reporting && <ReportWindow report={report} onClose={() => setReporting(false)} />}
      {viewed && <Viewer key={viewed.path} file={viewed} onClose={() => setViewed(null)} />}
    </div>
  )
}
