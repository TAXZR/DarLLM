import { useEffect, useRef, useState } from 'react'

/** Longer runs without a space (Chinese, base64, a long link) are not treated as one word. */
const LONGEST_WORD = 40

/**
 * How many characters to show next. Models send text in uneven bursts; this
 * spreads a burst over a few frames and does not stop in the middle of a word.
 */
export function nextLength(text: string, shown: number, elapsedMs: number, finished: boolean): number {
  const backlog = text.length - shown
  if (backlog <= 0) return text.length
  const perSecond = Math.max(60, backlog * 4)
  let next = Math.min(text.length, shown + Math.max(1, Math.round((perSecond * elapsedMs) / 1000)))
  let end = next
  while (end < text.length && end - next < LONGEST_WORD && !/\s/.test(text[end]!)) end++
  if (end === text.length || /\s/.test(text[end]!)) next = end
  else if (/[\uDC00-\uDFFF]/.test(text[next]!)) next++ // Never half of an emoji.
  // The last word may still be growing, so hold it until a space or the end.
  if (next === text.length && !finished && !/\s$/.test(text)) {
    const start = text.search(/\s\S*$/) + 1
    if (text.length - start <= LONGEST_WORD) next = Math.max(shown, start)
  }
  return next
}

/** Reveals `text` smoothly while `live`; returns the visible part. */
export function useSmoothText(text: string, live: boolean, calm: boolean): { visible: string; settled: boolean } {
  // Text that was already complete when the message appeared is shown at once.
  const [shown, setShown] = useState(live ? 0 : text.length)
  const state = useRef({ text, live })
  state.current = { text, live }
  const length = Math.min(shown, text.length)
  const settled = calm || (!live && length >= text.length)

  useEffect(() => {
    if (settled) return
    let last = performance.now()
    let frame = requestAnimationFrame(function step(now) {
      if (now - last >= 32) {
        const { text: full, live: more } = state.current
        const elapsed = Math.min(now - last, 100)
        last = now
        setShown((n) => nextLength(full, Math.min(n, full.length), elapsed, !more))
      }
      frame = requestAnimationFrame(step)
    })
    return () => cancelAnimationFrame(frame)
  }, [settled])

  return { visible: calm ? text : text.slice(0, length), settled }
}
