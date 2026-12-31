import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChatMessage } from './chat/useChat'
import { core, type Placement } from './core'
import { useAction } from './panel'
import { size } from './text'
import { useLeaving } from './useLeaving'

/** How often to look while nothing else happens. The engine lets go of a model that rests. */
const LOOK_MS = 60_000
/** While a question waits for its first word: the model loads, and long questions take a while after that. */
const WAIT_MS = 2000

/** Where the chat model is now. Null while it is not loaded, or when another program runs it. */
export function usePlacement(ready: boolean, status: ChatMessage['status'] | undefined) {
  const [placement, setPlacement] = useState<Placement | null>(null)
  const last = useRef(0)
  const look = useCallback(async () => {
    const turn = ++last.current
    const reply = await core.call<{ placement: Placement | null }>('engine_placement').catch(() => null)
    if (turn === last.current) setPlacement(reply?.placement ?? null)
  }, [])
  const on = ready && !core.phone
  useEffect(() => {
    if (on) void look()
  }, [on, status, look])
  const loaded = !!placement
  const waiting = status === 'thinking'
  useEffect(() => {
    if (!on || !(loaded || waiting)) return
    const timer = setInterval(() => void look(), loaded ? LOOK_MS : WAIT_MS)
    return () => clearInterval(timer)
  }, [on, loaded, waiting, look])
  /** The next question loads the model again, on the card if it can. */
  const retry = useCallback(async () => {
    await core.call('retry_card')
    await look()
  }, [look])
  return { placement: on ? placement : null, look, retry }
}

/** Less than this on the card is what any program takes. */
const WORTH_SAYING = 100e6

const percent = ({ card_bytes, ram_bytes }: Placement) =>
  // Never "0%" or "100%" of a model that is on both.
  Math.min(99, Math.max(1, Math.round((100 * card_bytes) / (card_bytes + ram_bytes))))

/** Few words for the top of the window. */
export function shortPlace(placement: Placement): string {
  if (placement.state === 'card') return placement.spilled_bytes ? 'على الكرت والرام' : 'على كرت الشاشة'
  if (placement.state === 'cpu') return 'على المعالج'
  return `${percent(placement)}% على كرت الشاشة`
}

const named = (card: string | null) => card && <> <bdi>{card}</bdi></>

const cured = (placement: Placement) => placement.reason === 'failed' || placement.reason === 'no_room' || placement.spilled_bytes > 0

const FELL = {
  failed: 'ما اشتغل المودل على كرت الشاشة، فشغلته على المعالج والرد بيكون أبطأ. ممكن الكرت مشغول بلعبة أو برنامج ثقيل، أو تعريفه يحتاج تحديث.',
  no_room: 'ذاكرة كرت الشاشة ما فيها مكان للمودل، فشغلته على المعالج والرد بيكون أبطأ. إذا فيه لعبة أو برنامج ثقيل مفتوح، سكره وجرب.',
}

/** For the models screen: how much of the model is where, and why. */
export function PlacementInfo({ placement, busy, onRetry }: { placement: Placement; busy: boolean; onRetry: () => Promise<void> }) {
  const { act, busy: trying, result } = useAction()
  const { state, reason, card, card_bytes, ram_bytes, spilled_bytes, held_bytes, pictures_on_card } = placement
  return (
    <div className="place">
      {state === 'card' && !spilled_bytes && (
        <p>
          المودل شغال الحين كله على كرت الشاشة{named(card)}.
        </p>
      )}
      {state === 'split' && (
        <>
          <p>
            المودل شغال الحين على الاثنين: <bdi>{size(card_bytes)}</bdi> على كرت الشاشة{named(card)}، و<bdi>{size(ram_bytes)}</bdi> على الرام.
            {reason === 'no_room' && ' ذاكرة الكرت ما كفته كله، والجزء اللي على الرام يشتغل على المعالج، فالرد أبطأ.'}
          </p>
          <div className="split" role="img" aria-label={`${percent(placement)}% على كرت الشاشة، والباقي على الرام`}>
            <i style={{ inlineSize: `${percent(placement)}%` }} />
          </div>
        </>
      )}
      {spilled_bytes > 0 && (
        <p>
          {state === 'card' && (
            <>
              المودل شغال الحين على كرت الشاشة{named(card)}.{' '}
            </>
          )}
          ذاكرة الكرت امتلت، فنقل ويندوز <bdi>{size(spilled_bytes)}</bdi> من شغل المودل للرام، وممكن يبطأ الرد. إذا فيه لعبة أو برنامج ثقيل مفتوح، سكره وجرب.
        </p>
      )}
      {state === 'cpu' && (
        <p>
          {reason === 'failed' || reason === 'no_room'
            ? FELL[reason]
            : 'المودل شغال الحين على المعالج والرام، لأن المحرك ما لقى كرت شاشة يقدر يستخدمه.'}
          {state === 'cpu' && held_bytes >= WORTH_SAYING && (
            <>
              {' '}
              بس لسا ماخذ <bdi>{size(held_bytes)}</bdi> من ذاكرة الكرت، عشان {pictures_on_card && 'يشوف الصور و'}يقرا الأسئلة الطويلة أسرع. وإذا ما استخدمت المودل عشر دقايق تفضى.
            </>
          )}
        </p>
      )}
      {cured(placement) && (
        <button type="button" className="sec" disabled={busy || trying} onClick={() => void act(onRetry)}>
          جرب الكرت من جديد
        </button>
      )}
      {result}
    </div>
  )
}

/** Says once that the model fell back to the processor, over the conversation. */
export function FellBack({ placement, shown, calm, busy, foldMs, onRetry }: { placement: Placement | null; shown: boolean; calm: boolean; busy: boolean; foldMs: number; onRetry: () => Promise<void> }) {
  const [closed, setClosed] = useState(false)
  const { act, busy: trying, result } = useAction()
  const reason = placement?.state === 'cpu' && (placement.reason === 'failed' || placement.reason === 'no_room') ? placement.reason : null
  /** What it said stays readable while it folds. */
  const said = useRef<keyof typeof FELL>('failed')
  if (reason) said.current = reason
  // Once the card works again, the next failure is news.
  const fine = !!placement && !reason
  useEffect(() => {
    if (fine) setClosed(false)
  }, [fine])
  const open = !!reason && shown && !closed
  const leaving = useLeaving(open, calm, foldMs) === true
  if (!open && !leaving) return null
  return (
    <div className={open ? 'fold' : 'fold out'} inert={!open}>
      <div>
        <div className="note can-shut" role="status">
          <button type="button" className="ib x shut" onClick={() => setClosed(true)} aria-label="سكر تنبيه كرت الشاشة">
            ×
          </button>
          <span>{FELL[said.current]}</span>
          <button
            type="button"
            className="sec"
            disabled={busy || trying}
            onClick={() => void act(onRetry)}
          >
            جرب الكرت من جديد
          </button>
          {result}
        </div>
      </div>
    </div>
  )
}
