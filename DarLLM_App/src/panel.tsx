import { useCallback, useId, useState, type ReactNode } from 'react'
import type { CoreError } from './core'
import { explain } from './text'

export function Section({ title, about, children }: { title: string; about?: ReactNode; children: ReactNode }) {
  const id = useId()
  return (
    <section className="set" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {about && <p className="muted">{about}</p>}
      {children}
    </section>
  )
}

/** Runs one action at a time and says how it went. */
export function useAction() {
  const [state, setState] = useState<{ busy: boolean; done?: string; error?: CoreError }>({ busy: false })
  const act = useCallback(async (work: () => Promise<unknown>, done?: string) => {
    setState({ busy: true })
    try {
      await work()
      setState({ busy: false, done })
    } catch (error) {
      setState({ busy: false, error: error as CoreError })
    }
  }, [])
  const result = state.error ? (
    <p className="fail" role="alert">
      {explain(state.error)}
    </p>
  ) : state.done ? (
    <p className="muted" role="status">
      {state.done}
    </p>
  ) : null
  return { act, busy: state.busy, result }
}
