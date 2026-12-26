import { useEffect, useMemo, useState } from 'react'
import type { Conversation } from './core'
import { Section } from './panel'
import { suggest } from './suggestions'
import { greeting } from './text'

/** Where it is stored that the user wants no suggestions. */
export const SUGGESTIONS_OFF = 'suggestions.off'
/** And how often the start screen was shown, so that it says something else each time. */
const TURN = 'home.turn'

export function useSuggestions() {
  const [on, setOn] = useState(() => !localStorage.getItem(SUGGESTIONS_OFF))
  return {
    on,
    turn: (wanted: boolean) => {
      localStorage.setItem(SUGGESTIONS_OFF, wanted ? '' : '1')
      setOn(wanted)
    },
  }
}

/** The hour now, also when the app stays open from the evening to the morning. */
function useHour() {
  const [hour, setHour] = useState(() => new Date().getHours())
  useEffect(() => {
    const look = () => setHour(new Date().getHours())
    const timer = setInterval(look, 60_000)
    // A phone stops timers, so also when the app is on the screen again.
    document.addEventListener('visibilitychange', look)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', look)
    }
  }, [])
  return hour
}

interface Props {
  /** Null while they load, and when the user wants no suggestions. */
  conversations: Conversation[] | null
  onPick: (text: string) => void
}

/** What a new chat shows before the first message. */
export function Home({ conversations, onPick }: Props) {
  const [turn] = useState(() => Number(localStorage.getItem(TURN)) || 0)
  useEffect(() => localStorage.setItem(TURN, String(turn + 1)), [turn])
  const hour = useHour()
  const offers = useMemo(() => suggest(conversations ?? [], turn), [conversations, turn])
  return (
    <>
      <h1>{greeting(hour, turn)}</h1>
      {offers.length > 0 && (
        <ul className="offers" aria-label="اقتراحات">
          {offers.map((offer) => (
            <li key={offer}>
              <button type="button" onClick={() => onPick(offer)}>
                {offer}
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

export function HomeSettings({ on, turn }: ReturnType<typeof useSuggestions>) {
  return (
    <Section title="الصفحة الرئيسية" about="الاقتراحات عامة، وتنختار حسب مواضيع محادثاتك. كل هذا على جهازك وما يطلع منه شي.">
      <label className="opt">
        <input type="checkbox" role="switch" checked={on} onChange={(event) => turn(event.target.checked)} />
        اقترح علي أشياء أسأل عنها
      </label>
    </Section>
  )
}
