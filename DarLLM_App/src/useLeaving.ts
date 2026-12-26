import { useEffect, useState } from 'react'

/** How long something takes to go. The animations named "…-out" in styles.css last as long. */
export const LEAVE_MS = 260

/**
 * The value that `now` replaced, until its way out has been shown. Undefined the rest of the time.
 * `now` has to be the same value between renders, not a new object every time.
 */
export function useLeaving<T>(now: T, calm: boolean, ms = LEAVE_MS): T | undefined {
  const [state, setState] = useState<{ now: T; gone?: T }>({ now })
  if (state.now !== now) setState({ now, gone: calm ? undefined : state.now })
  const { gone } = state
  useEffect(() => {
    if (gone === undefined) return
    const timer = setTimeout(() => setState((s) => ({ now: s.now })), ms)
    return () => clearTimeout(timer)
  }, [now, gone, ms])
  return state.now === now ? gone : undefined
}
