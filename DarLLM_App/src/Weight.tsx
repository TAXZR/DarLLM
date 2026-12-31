import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChatMessage } from './chat/useChat'
import { core, type ModelWeight, type Placement } from './core'
import { useAction } from './panel'
import { size } from './text'
import { useLeaving } from './useLeaving'

/** Where it is stored which note the user closed: what it said, and of which model. */
export const WEIGHT_CLOSED = 'weight.closed'

/** An answer that brings fewer letters than this in this time stands nearly still. */
const CRAWL_MS = 20_000
const CRAWL_LETTERS = 20
const LOOK_MS = 5000
/** So long may a loaded model read the question before its first word. */
const READ_MS = 60_000

/** Whether the chat model is too heavy for this computer. Null when Core cannot say, as for a model in the cloud. */
export function useWeight(ready: boolean, model: string | null, choosing: boolean) {
  const [weight, setWeight] = useState<ModelWeight | null>(null)
  const last = useRef(0)
  const look = useCallback(async () => {
    const turn = ++last.current
    const reply = await core.call<{ weight: ModelWeight | null }>('model_weight').catch(() => null)
    if (turn === last.current) setWeight(reply?.weight ?? null)
  }, [])
  const on = ready && !core.phone
  // The models screen can change the model, and whether the specs may be read.
  useEffect(() => {
    if (on && !choosing) void look()
  }, [on, model, choosing, look])
  return { weight: on ? weight : null, look }
}

/**
 * The id of the answer that stands nearly still, until one runs well. `loaded` says that the model is in
 * the memory: before that the wait is for the disk.
 */
export function useCrawl(message: ChatMessage | undefined, on: boolean, loaded: boolean): number | null {
  const [crawled, setCrawled] = useState<number | null>(null)
  const now = useRef(message)
  now.current = message
  const id = message?.id
  const writing = on && message?.status === 'streaming'
  // Other work before the answer, such as a search or a picture, says what it is.
  const stage = message?.progress?.stage
  const reading = on && loaded && message?.status === 'thinking' && (!stage || stage === 'load' || stage === 'load_cpu')
  useEffect(() => {
    if (!reading || id === undefined) return
    const timer = setTimeout(() => setCrawled(id), READ_MS)
    return () => clearTimeout(timer)
  }, [reading, id])
  useEffect(() => {
    if (!writing || id === undefined) return
    let since = { at: Date.now(), letters: now.current!.text.length, progress: now.current!.progress }
    const timer = setInterval(() => {
      const { text, progress } = now.current!
      const grown = text.length - since.letters
      if (progress !== since.progress || grown >= CRAWL_LETTERS) {
        // Other work, such as reading a file, is not the model being slow.
        if (progress === since.progress) setCrawled(null)
        since = { at: Date.now(), letters: text.length, progress }
      } else if (Date.now() - since.at >= CRAWL_MS) setCrawled(id)
    }, LOOK_MS)
    return () => clearInterval(timer)
  }, [writing, id])
  return on ? crawled : null
}

type Kind = Exclude<ModelWeight['state'], 'fine'> | 'crawl'

interface Props {
  weight: ModelWeight | null
  name: string | null
  placement: Placement | null
  crawled: number | null
  shown: boolean
  calm: boolean
  foldMs: number
  onLook: () => Promise<void>
  onModels: () => void
}

/** Says over the conversation that the model is too heavy for this device. */
export function Heavy({ weight, name, placement, crawled, shown, calm, foldMs, onLook, onModels }: Props) {
  const [closed, setClosed] = useState(() => localStorage.getItem(WEIGHT_CLOSED))
  /** The slow answer whose note was closed. */
  const [quiet, setQuiet] = useState<number | null>(null)
  const { act, busy, result } = useAction()
  // What the engine did counts more than what was worked out before: all on the card is not too heavy.
  const onCard = placement?.state === 'card' && !placement.spilled_bytes
  // "I do not know your device" and "it is too big for it" are two notes.
  const note = weight && `${weight.state} ${weight.model_id}`
  const heavy = weight && weight.state !== 'fine' && !onCard && closed !== note ? weight.state : null
  const kind: Kind | null = heavy ?? (crawled !== null && crawled !== quiet ? 'crawl' : null)
  /** What it said stays readable while it folds. */
  const said = useRef<{ kind: Kind; weight: ModelWeight | null; name: string | null }>({ kind: 'crawl', weight, name })
  if (kind) said.current = { kind, weight, name }
  const open = !!kind && shown
  const leaving = useLeaving(open, calm, foldMs) === true
  if (!open && !leaving) return null
  const now = said.current
  const close = () => {
    if (heavy) {
      localStorage.setItem(WEIGHT_CLOSED, note!)
      setClosed(note)
    }
    setQuiet(crawled)
  }
  const needs = <bdi>{size(now.weight?.memory ?? 0)}</bdi>
  return (
    <div className={open ? 'fold' : 'fold out'} inert={!open}>
      <div>
        <div className="note can-shut" role="status">
          <button type="button" className="ib x shut" onClick={close} aria-label="سكر تنبيه المودل الثقيل">
            ×
          </button>
          <span>
            {now.kind === 'crawl' ? (
              'المودل بطيء مرة الحين. الأغلب إنه ثقيل على الجهاز اللي يشغله، أو فيه برامج ثانية ماخذة الذاكرة. سكرها، أو اختر مودل أخف.'
            ) : now.kind === 'too_big' ? (
              <>
                <bdi>{now.name}</bdi> أكبر من جهازك: يحتاج ذاكرة حوالي {needs}، وجهازك يقدر يعطيه حوالي <bdi>{size(now.weight?.room ?? 0)}</bdi>. ممكن يعلق الجهاز وهو يرد، فالأفضل تختار أخف منه.
              </>
            ) : now.kind === 'slow' ? (
              <>
                <bdi>{now.name}</bdi> ثقيل على جهازك: الذاكرة تكفيه، بس الرد بيكون بطيء مرة. إذا تبي أسرع اختر أخف منه.
              </>
            ) : (
              <>
                <bdi>{now.name}</bdi> مودل ثقيل، يحتاج ذاكرة حوالي {needs}، وإذا ما كفت يعلق الجهاز وهو يرد. ما أدري عن جهازك لأني ما قريت مواصفاته. المعلومات ما تطلع من جهازك.
              </>
            )}
          </span>
          <div className="btns">
            {now.kind === 'maybe' && (
              <button
                type="button"
                className="sec"
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    await core.call('allow_device_specs', { allowed: true })
                    await onLook()
                  })
                }
              >
                اسمح وتأكد
              </button>
            )}
            <button type="button" className="sec" onClick={onModels}>
              اختر مودل أخف
            </button>
          </div>
          {result}
        </div>
      </div>
    </div>
  )
}
