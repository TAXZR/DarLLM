import { useCallback, useEffect, useRef, useState } from 'react'
import { core, type CoreError, type MediaKind, type ModelInfo, type ModelJob, type ModelList, type OfferedModel, type Placement } from './core'
import { ComputerModel } from './Computer'
import { Icon } from './Icon'
import { Media } from './Media'
import { isRunning, Offer, Progress } from './Offer'
import { Section, useAction } from './panel'
import { PlacementInfo } from './Placement'
import { explain, modelName, size } from './text'

const POLL = 1000
/** What the internet has for this device. It looks by itself when it appears. */
function useSearch(ready: boolean, allowed: boolean | null) {
  const [found, setFound] = useState<OfferedModel[] | null>(null)
  const [error, setError] = useState<CoreError | null>(null)
  const [asked, setAsked] = useState('')
  const last = useRef(0)
  const search = useCallback(async (text: string) => {
    const turn = ++last.current
    setAsked(text)
    setFound(null)
    setError(null)
    try {
      const reply = await core.call<{ models: OfferedModel[] }>('search_models', { text })
      if (turn === last.current) setFound(reply.models)
    } catch (reason) {
      if (turn === last.current) setError(reason as CoreError)
    }
  }, [])
  useEffect(() => {
    if (ready) void search('')
  }, [ready, allowed, search])
  return { found, error, asked, search }
}

interface Props {
  /** The kind of media model that the user came for. */
  show?: MediaKind
  /** Where the model that answers is now, when it is loaded. */
  placement: Placement | null
  answering: boolean
  onRetryCard: () => Promise<void>
  onChange: () => Promise<void>
  onClose: () => void
}

export function Models({ show, placement, answering, onRetryCard, onChange, onClose }: Props) {
  const [models, setModels] = useState<ModelInfo[] | null>(null)
  const [main, setMain] = useState<string | null>(null)
  const [list, setList] = useState<ModelList | null>(null)
  const [words, setWords] = useState('')
  const [removing, setRemoving] = useState<string | null>(null)
  const mine = useAction()
  const offers = useAction()
  const web = useAction()
  const act = offers.act
  const busy = mine.busy || offers.busy || web.busy

  const load = useCallback(async () => {
    const [installed, current, offered] = await Promise.all([
      core.call<{ models: ModelInfo[] }>('models'),
      core.call<{ model: ModelInfo | null }>('main_model'),
      core.call<ModelList>('model_list'),
    ])
    setModels(installed.models.filter((m) => m.capabilities.includes('chat')))
    setMain(current.model?.id ?? null)
    setList(offered)
  }, [])
  useEffect(() => void act(load), [act, load])

  const reload = useCallback(async () => {
    await load()
    await onChange()
  }, [load, onChange])

  const online = useSearch(!!list && list.allowed !== null, list?.allowed ?? null)
  const running = isRunning(list?.job ?? null)
  const latest = useRef(reload)
  latest.current = reload
  useEffect(() => {
    if (!running) return
    let left = false
    const timer = setInterval(async () => {
      // One missed answer changes nothing: the next one brings the same news.
      const reply = await core.call<{ job: ModelJob | null }>('model_job').catch(() => null)
      if (left || !reply) return
      if (isRunning(reply.job)) setList((now) => now && { ...now, job: reply.job })
      else void latest.current().catch(() => {})
    }, POLL)
    return () => {
      left = true
      clearInterval(timer)
    }
  }, [running])

  const use = (action: typeof mine, id: string) =>
    action.act(async () => {
      await core.call('set_main_model', { model_id: id })
      setMain(id)
      await onChange()
    })
  /** Asks Core for a change, then shows how things are now. */
  const change = (method: Parameters<typeof core.call>[0], params?: Record<string, unknown>, action = offers) =>
    action.act(async () => {
      try {
        await core.call(method, params)
      } finally {
        await load()
      }
    })

  const job = list?.job ?? null
  const adding = job?.kind === 'add' ? job : null
  // A search is not repeated after every step, so what happened since comes from the lists.
  const found = online.found?.map((model) => ({
    ...model,
    done: list?.models.find((m) => m.id === model.id)?.done ?? 0,
    model_id: models?.find((m) => m.id.startsWith(`gguf:${model.id}/`))?.id ?? null,
  }))
  const listed = list?.models.filter((model) => !found?.some((m) => m.id === model.id)) ?? []
  const offer = (model: OfferedModel, action: typeof offers) => (
    <Offer
      key={model.id}
      model={model}
      job={job?.kind === 'download' && job.id === model.id ? job : null}
      used={model.model_id === main}
      usedText="هذا المودل اللي يرد عليك."
      busy={busy}
      blocked={running}
      onDownload={() => void change('download_model', { model_id: model.id }, action)}
      onRead={list?.device ? undefined : () => void change('allow_device_specs', { allowed: true }, action)}
      onPause={() => void change('pause_download', undefined, action)}
      onDiscard={() => void change('discard_download', { model_id: model.id }, action)}
      onUse={() => void use(action, model.model_id!)}
    />
  )
  return (
    <div className="scr">
      <div className="sets">
        <header>
          <h1>المودلات</h1>
          <button type="button" className="sec" onClick={onClose}>
            <Icon name="back" />
            ارجع للمحادثة
          </button>
        </header>

        <Section title="مودلاتك" about="اختر اللي يرد عليك في الشات.">
          {models?.length === 0 && <p>ما فيه مودل على جهازك للحين. نزل واحد من القائمة تحت{core.canOpen && '، أو أضف ملف عندك'}.</p>}
          <div className="opts">
            {models?.map((model) => (
              <div key={model.id} className="own">
                <label className="opt">
                  <input
                    type="radio"
                    name="model"
                    checked={model.id === main}
                    disabled={busy}
                    onChange={() => void use(mine, model.id)}
                  />
                  <bdi>{modelName(model.name)}</bdi>
                  <span className="muted">
                    {!!model.metadata?.installed_size_gb && !model.metadata.cloud && <bdi>{model.metadata.installed_size_gb.toFixed(1)} GB</bdi>}
                    {model.capabilities.includes('vision') && ' يشوف الصور'}
                    {model.provider === 'local-runtime' && (model.metadata?.cloud ? ' سحابي: كلامك يروح لسيرفرات Ollama' : ' عن طريق Ollama')}
                    {model.provider === 'computer' && <> على كمبيوترك <bdi>{model.source}</bdi></>}
                  </span>
                </label>
                {model.source === 'models-folder' &&
                  (removing === model.id ? (
                    <span className="sure">
                      <button
                        type="button"
                        className="sec bad"
                        disabled={busy}
                        onClick={() =>
                          void mine.act(async () => {
                            setRemoving(null)
                            await core.call('remove_model_file', { model_id: model.id })
                            await reload()
                          }, 'انحذف المودل.')
                        }
                      >
                        احذفه من الجهاز
                      </button>
                      <button type="button" className="sec" onClick={() => setRemoving(null)}>
                        لا، خله
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="sec"
                      disabled={busy}
                      aria-label={`احذف ${modelName(model.name)}`}
                      onClick={() => setRemoving(model.id)}
                    >
                      احذف
                    </button>
                  ))}
              </div>
            ))}
          </div>
          {placement && <PlacementInfo placement={placement} busy={busy || answering} onRetry={onRetryCard} />}
          {adding && isRunning(adding) && (
            <div>
              <p>
                أضيف <bdi>{adding.id}</bdi>…
              </p>
              <Progress job={adding} done={adding.done} total={adding.total} />
            </div>
          )}
          {adding?.state === 'failed' && (
            <p className="fail" role="alert">
              {explain({ code: adding.error ?? '', message: adding.error ?? '' })}
            </p>
          )}
          <div className="btns">
            {core.canOpen && (
              <button
                type="button"
                className="sec"
                disabled={busy || running}
                onClick={() =>
                  void mine.act(async () => {
                    if (await core.addModelFiles()) await load()
                  })
                }
              >
                أضف ملف GGUF عندك
              </button>
            )}
            {!core.phone && (
              <button
                type="button"
                className="sec"
                disabled={busy}
                onClick={() =>
                  void mine.act(async () => {
                    await core.call('refresh_models')
                    await reload()
                  }, 'حدثت القائمة.')
                }
              >
                حدث القائمة
              </button>
            )}
            {core.canOpen && (
              <button type="button" className="sec" disabled={busy} onClick={() => void mine.act(() => core.openPlace('models'))}>
                افتح مجلد المودلات
              </button>
            )}
          </div>
          {mine.result}
        </Section>

        {core.computer && <ComputerModel link={core.computer} onChange={reload} />}

        {show && list && !core.phone && <Media show={show} asked={list.allowed} onChange={onChange} />}

        <Section title="مودلات جربناها">
          {list?.allowed === null && (
            <div className="tool">
              <b>تسمح لي أقرا مواصفات جهازك؟</b>
              <p>
                {core.phone
                  ? 'أقرا حجم الذاكرة ونوع المعالج والكرت المدمج، وأقيس سرعة المعالج في أقل من ثانية'
                  : 'أقرا حجم الذاكرة والمعالج وكرت الشاشة بس'}
                ، عشان أعرض لك المودلات اللي
                تشتغل عليه{core.phone && ' ويشتغل المودل بأسرع شكل'}. المعلومات ما تطلع من جهازك.
              </p>
              <div className="btns">
                <button type="button" className="pri" disabled={busy} onClick={() => void change('allow_device_specs', { allowed: true })}>
                  اسمح
                </button>
                <button type="button" className="sec" disabled={busy} onClick={() => void change('allow_device_specs', { allowed: false })}>
                  لا، ورني كل المودلات
                </button>
              </div>
            </div>
          )}
          {list && list.allowed !== null && (
            <>
              <p className="muted">
                {list.device ? (
                  <>
                    جهازك: ذاكرة <bdi>{Math.round(list.device.ram / 2 ** 30)} GB</bdi>
                    {list.device.chip && (
                      <>
                        ، ومعالج <bdi>{list.device.chip}</bdi>
                      </>
                    )}
                    {core.phone && list.device.gpu && (
                      <>
                        ، وكرت مدمج <bdi>{list.device.gpu}</bdi>
                      </>
                    )}
                    {!core.phone && list.device.gpu && (
                      <>
                        ، وكرت شاشة <bdi>{list.device.gpu}</bdi> (<bdi>{(list.device.gpu_memory / 2 ** 30).toFixed(0)} GB</bdi>)
                      </>
                    )}
                    ، والفاضي {core.phone ? 'في التخزين' : 'في القرص'} <bdi>{size(list.disk_free)}</bdi>.
                    {list.too_big > 0 && ` ما عرضت ${list.too_big === 1 ? 'مودل واحد' : `${list.too_big} مودلات`} ${core.phone ? 'أثقل على' : 'أكبر من'} جهازك.`}
                    {list.device.measured && ' رتبتها على ذاكرتك وسرعة معالجك اللي قستها، لأن المودل يشتغل على المعالج مو على الكرت.'}
                  </>
                ) : (
                  <>هذي كل المودلات. ما قريت مواصفات جهازك، فممكن بعضها ما يشتغل عليه.{!core.phone && ' الثقيلة تحت.'}</>
                )}{' '}
                <button
                  type="button"
                  className="ln"
                  disabled={busy}
                  onClick={() => void change('allow_device_specs', { allowed: !list.allowed })}
                >
                  {list.allowed ? 'الغ الإذن' : 'اسمح بقراءة المواصفات'}
                </button>
              </p>
              {listed.length === 0 && <p>ما فيه مودل جربناه يناسب جهازك. شف نتائج البحث تحت{core.canOpen && '، أو أضف ملف صغير من عندك'}.</p>}
              {core.phone && <p className="muted">الأفضل تنزل على Wi-Fi. التنزيل يكمل حتى لو طلعت من التطبيق.</p>}
              <ul className="offers">{listed.map((model) => offer(model, offers))}</ul>
            </>
          )}
          {offers.result}
        </Section>

        {list && list.allowed !== null && (
          <Section
            title="من الإنترنت"
            about="أبحث لك في Hugging Face عن المودلات المشهورة الحين اللي يقدر المحرك يشغلها. ما ينزل شي إلا اللي تختاره، ومواصفات جهازك ما أرسلها."
          >
            <form
              className="seek"
              role="search"
              onSubmit={(event) => {
                event.preventDefault()
                void online.search(words.trim())
              }}
            >
              <input
                type="search"
                dir={words ? 'auto' : undefined}
                maxLength={100}
                value={words}
                aria-label="اسم المودل"
                placeholder={core.phone ? 'اسم مودل، مثل coder' : 'اكتب اسم مودل بالإنجليزي، مثل coder'}
                onChange={(event) => setWords(event.target.value)}
              />
              <button type="submit" className="sec">
                ابحث
              </button>
            </form>
            <div aria-live="polite">
              {!found && !online.error && <p className="muted">أبحث في الإنترنت…</p>}
              {found?.length === 0 && (
                <p>{online.asked ? 'ما لقيت مودل بهذا الاسم يناسب جهازك.' : 'ما لقيت الحين مودل ثاني يناسب جهازك.'}</p>
              )}
            </div>
            {online.error && (
              <>
                <p className="fail" role="alert">
                  {explain(online.error)}
                </p>
                <button type="button" className="sec" onClick={() => void online.search(online.asked)}>
                  جرب مرة ثانية
                </button>
              </>
            )}
            {!!found?.length && <ul className="offers">{found.map((model) => offer(model, web))}</ul>}
            {web.result}
          </Section>
        )}

        {!show && list && !core.phone && <Media asked={list.allowed} onChange={onChange} />}
      </div>
    </div>
  )
}
