import { useCallback, useEffect, useRef, useState } from 'react'
import { DRAFT } from './chat/Composer'
import { core, type CoreError, type UpdateStatus } from './core'

/** Where it is stored that the user does not want DarLLM to look for updates by itself. */
export const UPDATES_OFF = 'updates.off'
/** And the version whose note they closed. */
export const UPDATE_CLOSED = 'updates.closed'
const EVERY_MS = 6 * 60 * 60 * 1000
const LOOK_MS = 10 * 60 * 1000
const PROGRESS_MS = 500

export type Update = ReturnType<typeof useUpdate>

/** Looks on DarLLM's page at the start and every few hours. Without internet it says nothing and tries later. */
export function useUpdate(kept: () => Record<string, string>) {
  const updates = core.updates
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  const [error, setError] = useState<CoreError | null>(null)
  const [auto, setAuto] = useState(() => !localStorage.getItem(UPDATES_OFF))
  const [closed, setClosed] = useState(() => localStorage.getItem(UPDATE_CLOSED))
  const looked = useRef(0)

  const check = useCallback(async () => {
    if (!updates) return null
    const found = await updates.check()
    looked.current = Date.now()
    setError(null)
    setStatus(found)
    return found
  }, [updates])

  useEffect(() => {
    void updates?.status().then(setStatus, () => {})
  }, [updates])

  useEffect(() => {
    if (!auto) return
    const look = () => {
      if (document.visibilityState === 'visible' && Date.now() - looked.current > EVERY_MS) check().catch(() => {})
    }
    look()
    // A phone stops timers, so also when the app is on the screen again.
    const timer = setInterval(look, LOOK_MS)
    window.addEventListener('online', look)
    document.addEventListener('visibilitychange', look)
    return () => {
      clearInterval(timer)
      window.removeEventListener('online', look)
      document.removeEventListener('visibilitychange', look)
    }
  }, [auto, check])

  const running = status?.offer?.state === 'running'
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => void updates!.status().then(setStatus, () => {}), PROGRESS_MS)
    return () => clearInterval(timer)
  }, [running, updates])

  const run = useCallback(
    async (work: () => Promise<void>) => {
      setError(null)
      try {
        await work()
      } catch (reason) {
        setError(reason as CoreError)
      }
      await updates!.status().then(setStatus, () => {})
    },
    [updates],
  )
  const download = useCallback(
    () =>
      run(async () => {
        setStatus((now) => now?.offer ? { ...now, offer: { ...now.offer, state: 'running' } } : now)
        await updates!.download()
      }),
    [run, updates],
  )
  const install = useCallback(
    () =>
      run(async () => {
        const all = kept()
        if (core.phone) {
          // Android closes the app only after the user agreed. If they did not, nothing has to come back.
          localStorage.setItem(DRAFT, all[DRAFT] ?? '')
          const back = () => {
            if (document.visibilityState !== 'visible') return
            document.removeEventListener('visibilitychange', back)
            localStorage.removeItem(DRAFT)
          }
          document.addEventListener('visibilitychange', back)
        }
        await updates!.install(all)
      }),
    [run, updates, kept],
  )

  return {
    status,
    error,
    auto,
    /** Whether the note about it shows. It comes back with the next version. */
    news: !!status?.offer && status.offer.version !== closed,
    setAuto: useCallback((on: boolean) => {
      localStorage.setItem(UPDATES_OFF, on ? '' : '1')
      setAuto(on)
    }, []),
    close: useCallback(() => {
      const version = status?.offer?.version ?? ''
      localStorage.setItem(UPDATE_CLOSED, version)
      setClosed(version)
    }, [status]),
    check,
    download,
    stop: useCallback(() => updates!.stop(), [updates]),
    install,
  }
}
