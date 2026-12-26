import { useCallback, useEffect, useState } from 'react'
import { modelName } from './text'
import type { CoreClient, CoreError, EngineStatus } from './core'

export type CoreStatus =
  | { state: 'starting' }
  | { state: 'failed'; error: CoreError }
  | { state: 'ready'; engine: EngineStatus['state']; model: string | null }

export function useCoreStatus(core: CoreClient) {
  const [status, setStatus] = useState<CoreStatus>({ state: 'starting' })
  /** Core answers. The look at the engines comes after it and can take seconds, and the conversations need no engine. */
  const [running, setRunning] = useState(false)

  const check = useCallback(async () => {
    const ask = () => core.call<EngineStatus>('engine_status')
    let engine = await ask()
    if (engine.state === 'no_model') {
      // One may have been installed a moment ago, so look before saying there is none.
      await core.call('refresh_models')
      engine = await ask()
    }
    setStatus({ state: 'ready', engine: engine.state, model: engine.model ? modelName(engine.model) : null })
  }, [core])

  const start = useCallback(async () => {
    setRunning(false)
    setStatus({ state: 'starting' })
    try {
      await core.start()
      setRunning(true)
      await check()
    } catch (error) {
      setStatus({ state: 'failed', error: error as CoreError })
    }
  }, [core, check])

  useEffect(() => void start(), [start])

  // An engine may be opened after DarLLM, so keep looking until a model shows up.
  const missing = status.state === 'ready' && status.engine !== 'ready'
  useEffect(() => {
    if (!missing) return
    const timer = setInterval(() => void check().catch(() => {}), 5000)
    return () => clearInterval(timer)
  }, [missing, check])

  const markLost = useCallback((error: CoreError) => {
    setRunning(false)
    setStatus({ state: 'failed', error })
  }, [])

  return { status, running, restart: start, recheck: check, markLost }
}
