import { useCallback, useEffect, useState } from 'react'
import { core, type WebStatus } from './core'

/** Whether DarLLM may search the web. The message box and the settings show the same choice. */
export interface Web {
  /** null until Core answers. */
  status: WebStatus | null
  turn: (enabled: boolean) => Promise<void>
  /** An empty key removes the one that is stored. */
  saveKey: (key: string) => Promise<void>
}

export function useWeb(ready: boolean): Web {
  const [status, setStatus] = useState<WebStatus | null>(null)
  useEffect(() => {
    if (ready) void core.call<{ web: WebStatus }>('web_search').then((reply) => setStatus(reply.web ?? null), () => {}) // Without it there is no button.
  }, [ready])
  const save = useCallback(
    async (change: { enabled?: boolean; key?: string }) =>
      setStatus((await core.call<{ web: WebStatus }>('set_web_search', change)).web),
    [],
  )
  const turn = useCallback((enabled: boolean) => save({ enabled }), [save])
  const saveKey = useCallback((key: string) => save({ key }), [save])
  return { status, turn, saveKey }
}
