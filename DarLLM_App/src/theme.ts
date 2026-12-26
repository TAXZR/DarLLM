import { useCallback, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { flushSync } from 'react-dom'
import { core } from './core'
import logo from './logo.json'

/** Each has its variables in styles.css, and its icon for Windows and Android (scripts/icons.py). */
export type Colour = keyof typeof logo.colours
/** "auto" is cloud by day and night by night, as the system says. */
export type ColourChoice = 'auto' | Colour

export const colours = Object.keys(logo.colours) as Colour[]
export const isDark = (colour: Colour) => logo.colours[colour].dark
/** The icon has no day and night, so "auto" keeps the first one. */
export const iconOf = (choice: ColourChoice): Colour => (choice === 'auto' ? 'night' : choice)

const calmQuery = matchMedia('(prefers-reduced-motion: reduce)')
const darkQuery = matchMedia('(prefers-color-scheme: dark)')

function useMedia(query: MediaQueryList): boolean {
  return useSyncExternalStore(
    (notify) => {
      query.addEventListener('change', notify)
      return () => query.removeEventListener('change', notify)
    },
    () => query.matches,
  )
}

export const useCalm = () => useMedia(calmQuery)

function asColour(saved: string | null): Colour | null {
  // What versions before 0.2.7 saved.
  if (saved === 'light') return 'cloud'
  if (saved === 'dark') return 'night'
  return colours.find((colour) => colour === saved) ?? null
}

const byDay = (dark: boolean): Colour => (dark ? 'night' : 'cloud')
const shownFor = (choice: ColourChoice, systemDark: boolean) => (choice === 'auto' ? byDay(systemDark) : choice)
const read = (): ColourChoice => asColour(localStorage.getItem('theme')) ?? 'auto'

function paint(colour: Colour) {
  const { dataset } = document.documentElement
  dataset.colour = colour
  dataset.theme = isDark(colour) ? 'dark' : 'light'
}
// Before the first drawing, so the window does not open in another colour.
paint(shownFor(read(), darkQuery.matches))

/** Fades the whole page from one colour to the other. Older systems have only the fading of styles.css. */
function smoothly(change: () => void) {
  if (calmQuery.matches || !document.startViewTransition) return change()
  const { dataset } = document.documentElement
  dataset.fading = ''
  const fade = document.startViewTransition(() => flushSync(change))
  const end = () => delete dataset.fading
  fade.finished.then(end, end)
}

export function useTheme() {
  const [choice, setChoice] = useState(read)
  const systemDark = useMedia(darkQuery)
  const colour = shownFor(choice, systemDark)
  const theme = isDark(colour) ? 'dark' : 'light'
  useLayoutEffect(() => {
    paint(colour)
    // "null" hands the window back to the system, so "auto" can follow it.
    core.setWindowTheme(choice === 'auto' ? null : theme, theme, getComputedStyle(document.documentElement).getPropertyValue('--sheet').trim())
  }, [choice, colour, theme])
  const choose = useCallback((next: ColourChoice) => {
    localStorage.setItem('theme', next)
    smoothly(() => setChoice(next))
  }, [])
  return { choice, choose }
}
