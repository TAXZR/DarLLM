import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useCalm } from './theme'
import { LEAVE_MS } from './useLeaving'

interface Props {
  label: string
  wide?: boolean
  onClose: () => void
  children: (close: () => void) => ReactNode
}

/** A window over the page. It closes by its button, by Escape or by a press beside it. */
export function Dialog({ label, wide, onClose, children }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const calm = useCalm()
  const [leaving, setLeaving] = useState(false)
  useEffect(() => dialog.current!.showModal(), [])
  useEffect(() => {
    if (!leaving) return
    const timer = setTimeout(() => dialog.current?.close(), LEAVE_MS)
    return () => clearTimeout(timer)
  }, [leaving])
  const close = () => (calm ? dialog.current!.close() : setLeaving(true))
  return (
    <dialog
      ref={dialog}
      className={`view${wide ? ' wide' : ''}${leaving ? ' out' : ''}`}
      aria-label={label}
      onClose={onClose}
      onCancel={(event) => {
        if (event.target !== dialog.current) return
        event.preventDefault()
        close()
      }}
      onClick={(event) => event.target === dialog.current && close()}
    >
      {children(close)}
    </dialog>
  )
}
