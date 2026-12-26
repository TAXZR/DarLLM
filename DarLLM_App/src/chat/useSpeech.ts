import { useCallback, useEffect, useRef, useState } from 'react'
import type { CoreClient, CoreError } from '../core/client'

export interface Speech {
  /** The message that is read, or that could not be. */
  id: number
  state: 'loading' | 'playing' | 'failed'
  error?: CoreError
}

function bytes(base64: string): ArrayBuffer {
  return Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0)).buffer
}

/** Reads one message aloud, piece by piece. The next piece is made while the present one is heard. */
export function useSpeech(core: CoreClient) {
  const [speech, setSpeech] = useState<Speech | null>(null)
  const turn = useRef(0)
  const sound = useRef<AudioContext | null>(null)

  const stop = useCallback(() => {
    turn.current++
    void sound.current?.close().catch(() => {})
    sound.current = null
    setSpeech(null)
  }, [])
  useEffect(() => stop, [stop])

  const read = useCallback(
    async (id: number, text: string) => {
      stop()
      const mine = turn.current
      const context = new AudioContext()
      sound.current = context
      const make = async (part: number) => {
        const reply = await core.call<{ audio: string; parts: number }>('speak', { text, part })
        return { parts: reply.parts, audio: await context.decodeAudioData(bytes(reply.audio)) }
      }
      setSpeech({ id, state: 'loading' })
      try {
        let next: ReturnType<typeof make> | null = make(0)
        for (let part = 1; next; part++) {
          const { parts, audio }: Awaited<ReturnType<typeof make>> = await next
          if (mine !== turn.current) return
          next = part < parts ? make(part) : null
          // A failure is told when its piece is due, not before.
          next?.catch(() => {})
          setSpeech({ id, state: 'playing' })
          const source = context.createBufferSource()
          source.buffer = audio
          source.connect(context.destination)
          await new Promise<void>((done) => {
            source.onended = () => done()
            source.start()
          })
          if (mine !== turn.current) return
        }
        stop()
      } catch (error) {
        if (mine !== turn.current) return
        stop()
        setSpeech({ id, state: 'failed', error: error as CoreError })
      }
    },
    [core, stop],
  )

  return { speech, read, stop }
}
