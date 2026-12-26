import { useEffect, useMemo, useState } from 'react'
import { core, type Attachment } from '../core'
import { Dialog } from '../Dialog'
import { Icon } from '../Icon'
import { useAction } from '../panel'
import { layOut, lineHeight, readMap, styleOf, type Box, type Drawing, type Measure } from './mapLayout'

const FAMILY = "'Readex Pro Variable', 'Segoe UI', Tahoma, sans-serif"
/** There are this many part colors in styles.css. */
const COLORS = 6
/** Beside this much room, the parts go on both sides of the subject. */
const WIDE = 900

const font = (level: number) => `${styleOf(level).weight} ${styleOf(level).size}px ${FAMILY}`

let pen: CanvasRenderingContext2D | null | undefined
const measure: Measure = (text, level) => {
  if (pen === undefined) pen = document.createElement('canvas').getContext('2d')
  if (!pen) return text.length * styleOf(level).size * 0.6
  pen.font = font(level)
  return pen.measureText(text).width
}

const tone = (part: number) => (part < 0 ? 'root' : `m${(part % COLORS) + 1}`)
const baseline = (box: Box, line: number) =>
  box.y + styleOf(box.level).padY + lineHeight(box.level) * (line + 0.5)
const corner = (box: Box) => (box.level === 0 ? 18 : 12)

function Picture({ drawing, title, fit }: { drawing: Drawing; title: string; fit: boolean }) {
  const { width, height, boxes, links } = drawing
  return (
    <svg
      className="mind"
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={fit ? undefined : height}
      role="img"
      aria-label={`خريطة ذهنية: ${title}`}
    >
      {links.map((link, i) => (
        <path key={i} className={tone(link.part)} d={link.path} />
      ))}
      {boxes.map((box, i) => (
        <g key={i} className={`${tone(box.part)} l${Math.min(box.level, 2)}`}>
          <rect x={box.x} y={box.y} width={box.width} height={box.height} rx={corner(box)} />
          <text x={box.x + box.width / 2} direction={box.dir === 'auto' ? undefined : box.dir} style={{ font: font(box.level) }}>
            {box.lines.map((line, j) => (
              <tspan key={j} x={box.x + box.width / 2} y={baseline(box, j)}>
                {line}
              </tspan>
            ))}
          </text>
        </g>
      ))}
    </svg>
  )
}

/** Draws the map again on a canvas: a saved SVG would lose the app's font. */
export function toPng({ width, height, boxes, links }: Drawing): string {
  const canvas = document.createElement('canvas')
  // Large enough to print, and small enough for one request to Core.
  const scale = Math.min(2, 5000 / Math.max(width, height))
  canvas.width = width * scale
  canvas.height = height * scale
  const to = canvas.getContext('2d')!
  const look = getComputedStyle(document.documentElement)
  const color = (name: string) => look.getPropertyValue(`--${name}`).trim()
  to.scale(scale, scale)
  to.fillStyle = color('sheet')
  to.fillRect(0, 0, width, height)
  to.lineWidth = 2
  for (const link of links) {
    to.strokeStyle = color(`${tone(link.part)}l`)
    to.stroke(new Path2D(link.path))
  }
  to.textAlign = 'center'
  to.textBaseline = 'middle'
  for (const box of boxes) {
    to.beginPath()
    to.roundRect(box.x, box.y, box.width, box.height, corner(box))
    to.fillStyle = box.part < 0 ? color('ac') : color(box.level === 1 ? tone(box.part) : 'sheet')
    to.fill()
    if (box.part >= 0) {
      to.strokeStyle = color(`${tone(box.part)}l`)
      to.lineWidth = 1.5
      to.stroke()
    }
    to.fillStyle = color(box.part < 0 ? 'on' : 'ink')
    to.font = font(box.level)
    to.direction = box.dir === 'auto' ? 'inherit' : box.dir
    box.lines.forEach((line, i) => to.fillText(line, box.x + box.width / 2, baseline(box, i)))
  }
  return canvas.toDataURL('image/png').split(',')[1]!
}

function Large({ drawing, title, onClose }: { drawing: Drawing; title: string; onClose: () => void }) {
  return (
    <Dialog label={title} wide onClose={onClose}>
      {(close) => (
      <div className="vbox">
        <header>
          <b>
            <bdi>{title}</bdi>
          </b>
          <button type="button" className="sec" onClick={close}>
            سكر
          </button>
        </header>
        <div className="vscr mapped" tabIndex={0}>
          <Picture drawing={drawing} title={title} fit={false} />
        </div>
      </div>
      )}
    </Dialog>
  )
}

/** A mind map from the list that the chat model wrote. The letters are real text, unlike those of a drawn picture. */
export function MindMap({ source }: { source: string }) {
  const [fonts, setFonts] = useState(0)
  const [large, setLarge] = useState(false)
  const { act, busy, result } = useAction()
  // Sizes are wrong until the font is there.
  useEffect(() => {
    let open = true
    void document.fonts?.ready.then(() => open && setFonts((n) => n + 1))
    return () => {
      open = false
    }
  }, [])
  const map = useMemo(() => readMap(source), [source])
  const small = useMemo(() => map && layOut(map, measure, false), [map, fonts])
  if (!map || !small) return null
  const full = () => layOut(map, measure, window.innerWidth >= WIDE)

  const save = () =>
    act(async () => {
      const image = toPng(layOut(map, measure, true))
      // Core keeps only the last one, so each save brings its own.
      const file = await core.call<Attachment>('keep_picture', { image, title: map.text })
      await core.saveAttachment(file.path)
    })

  return (
    <figure className="map">
      <button type="button" onClick={() => setLarge(true)} aria-label="كبر الخريطة" title="كبر الخريطة">
        <Picture drawing={small} title={map.text} fit />
      </button>
      {core.canOpen && (
        <div className="chip">
          <button type="button" className="keep" disabled={busy} onClick={() => void save()}>
            <Icon name="save" />
            احفظها صورة
          </button>
        </div>
      )}
      {result}
      {large && <Large drawing={full()} title={map.text} onClose={() => setLarge(false)} />}
    </figure>
  )
}
