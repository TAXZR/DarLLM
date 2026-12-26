import logo from './logo.json'
import type { Colour } from './theme'

const { dal, alef, ra } = logo.strokes

/** The word "dar". Alone it takes the colours of the page, and with `tile` it is the icon of the app in that colour. */
export function Logo({ tile }: { tile?: Colour }) {
  const colours = tile && logo.colours[tile]
  return (
    <svg className={tile ? 'logo tile' : 'logo'} viewBox={tile ? '-36 -36 328 328' : '0 0 256 256'} aria-hidden="true" style={colours && { background: colours.tile, color: colours.letters }}>
      <path d={dal} />
      <path className="alef" d={alef} style={colours && { fill: colours.alef }} />
      <path d={ra} />
    </svg>
  )
}
