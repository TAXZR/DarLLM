import { useCallback, useEffect, useLayoutEffect, useRef } from 'react'

/** Glides to the newest text, and lets go as soon as the reader scrolls up. The start screen is read from its top, so there it stays. */
export function useFollowScroll(calm: boolean, start: boolean) {
  const box = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const following = useRef(true)
  const frame = useRef(0)
  const still = useRef(start)
  useLayoutEffect(() => {
    still.current = start
  }, [start])

  const glide = useCallback(() => {
    if (frame.current || still.current || !following.current) return
    const step = () => {
      frame.current = 0
      const el = box.current
      if (!el || !following.current) return
      const left = el.scrollHeight - el.clientHeight - el.scrollTop
      if (left < 1) return
      el.scrollTop += calm ? left : Math.max(1, left * 0.14)
      frame.current = requestAnimationFrame(step)
    }
    frame.current = requestAnimationFrame(step)
  }, [calm])

  useEffect(() => {
    const el = box.current
    if (!el || !content.current) return
    const atEnd = () => el.scrollHeight - el.clientHeight - el.scrollTop < 48
    const onWheel = (e: WheelEvent) => {
      if (e.deltaY < 0) following.current = false
    }
    const onTouch = () => (following.current = false)
    const onKey = (e: KeyboardEvent) => {
      if (['PageUp', 'Home', 'ArrowUp'].includes(e.key)) following.current = false
    }
    let previous = el.scrollTop
    const onScroll = () => {
      // Dragging the scrollbar up also counts as leaving the end.
      if (el.scrollTop < previous - 2 && !atEnd()) following.current = false
      else if (el.scrollTop > previous && atEnd()) following.current = true
      previous = el.scrollTop
    }
    el.addEventListener('wheel', onWheel, { passive: true })
    el.addEventListener('touchmove', onTouch, { passive: true })
    el.addEventListener('keydown', onKey)
    el.addEventListener('scroll', onScroll, { passive: true })
    const observer = new ResizeObserver(glide)
    observer.observe(content.current)
    observer.observe(el)
    return () => {
      observer.disconnect()
      cancelAnimationFrame(frame.current)
      frame.current = 0
      el.removeEventListener('wheel', onWheel)
      el.removeEventListener('touchmove', onTouch)
      el.removeEventListener('keydown', onKey)
      el.removeEventListener('scroll', onScroll)
    }
  }, [glide])

  const follow = useCallback(() => {
    following.current = true
    glide()
  }, [glide])

  /** Leaves the reader where they are. */
  const stay = useCallback(() => void (following.current = false), [])

  return { box, content, follow, stay }
}
