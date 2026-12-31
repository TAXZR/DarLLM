import { useCallback, useState } from 'react'
import { core, type CoreError, type ReportKind, type ReportStatus } from './core'

/** The service refuses what is shorter or longer (relay/src/report.js). */
const LEAST = 10
export const MOST = 4000

/** Only letters and digits count. These four are letters to Unicode, and show nothing. */
export const enough = (text: string) => (text.replace(/[\u115F\u1160\u3164\uFFA0]/g, '').match(/[\p{L}\p{N}]/gu)?.length ?? 0) >= LEAST

interface Draft {
  /** The same as long as the words are, so trying again never makes a second report. */
  id: string
  kind: ReportKind
  text: string
}
const fresh = (kind: ReportKind = 'problem', text = ''): Draft => ({ id: crypto.randomUUID(), kind, text })

export type Report = ReturnType<typeof useReport>

/** What is written stays while the window is closed, until it was sent. */
export function useReport() {
  const [draft, setDraft] = useState(fresh)
  const [status, setStatus] = useState<ReportStatus | null>(null)
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState<number | null>(null)
  const [error, setError] = useState<CoreError | null>(null)

  const look = useCallback(async () => {
    setStatus(await core.reports!.status().catch(() => null))
  }, [])
  const write = useCallback((kind: ReportKind, text: string) => {
    setError(null)
    setDraft(fresh(kind, text))
  }, [])
  const send = useCallback(async () => {
    setError(null)
    setSending(true)
    try {
      setSent(await core.reports!.send(draft))
      setDraft(fresh())
    } catch (reason) {
      setError(reason as CoreError)
    }
    setSending(false)
  }, [draft])
  const again = useCallback(() => setSent(null), [])

  return { ...draft, status, sending, sent, error, look, write, send, again }
}
