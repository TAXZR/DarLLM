import { textDirection } from './direction'

export interface Branch {
  text: string
  children: Branch[]
}

/** Reads the list that the chat model wrote. Small models change the indent or the bullet, so both are free. */
export function readMap(source: string): Branch | null {
  const root: Branch = { text: '', children: [] }
  const open: { indent: number; branch: Branch }[] = []
  for (const line of source.split('\n')) {
    const [, space = '', mark = '', rest = ''] = /^(\s*)(#+\s|(?:[-*+•]|\d+[.)])\s+)?(.*)$/.exec(line) ?? []
    // The mark keeps the brackets of "total()" on its right in an Arabic line.
    const text = rest.replace(/\*\*|`/g, '').trim().replace(/(\w\([^)]*\))/g, '$1\u200e')
    if (!text) continue
    if (!root.text && !open.length && !mark.trim().match(/^[-*+•\d]/)) {
      root.text = text
      continue
    }
    // Headings below the title are main parts, and their lists belong to them.
    const heading = mark.startsWith('#')
    const indent = heading ? -1 : space.replace(/\t/g, '  ').length
    while (open.length && open[open.length - 1]!.indent >= indent) open.pop()
    const branch = { text, children: [] }
    ;(open[open.length - 1]?.branch ?? root).children.push(branch)
    open.push({ indent, branch })
  }
  if (root.text) return root
  // Without a title, a single first part is the subject.
  return root.children.length === 1 ? root.children[0]! : root.children.length ? { ...root, text: 'خريطة ذهنية' } : null
}

export interface Box {
  x: number
  y: number
  width: number
  height: number
  lines: string[]
  dir: 'rtl' | 'ltr' | 'auto'
  level: number
  /** Which main part it belongs to. It decides the color; -1 is the subject. */
  part: number
}

export interface Drawing {
  width: number
  height: number
  boxes: Box[]
  links: { path: string; part: number }[]
}

export type Measure = (text: string, level: number) => number

export const styles = [
  { size: 19, weight: 600, wide: 170, padX: 20, padY: 14 },
  { size: 16, weight: 500, wide: 170, padX: 16, padY: 9 },
  { size: 15, weight: 400, wide: 210, padX: 12, padY: 6 },
]
export const styleOf = (level: number) => styles[Math.min(level, 2)]!
export const lineHeight = (level: number) => Math.round(styleOf(level).size * 1.6)

const GAP_X = 44
const GAP_Y = 10
const MARGIN = 16

function wrap(text: string, level: number, measure: Measure): string[] {
  const lines: string[] = []
  for (const word of text.split(/\s+/)) {
    const longer = lines.length ? `${lines[lines.length - 1]} ${word}` : word
    if (lines.length && measure(longer, level) <= styleOf(level).wide) lines[lines.length - 1] = longer
    else lines.push(word)
  }
  return lines
}

interface Placed {
  box: Box
  children: Placed[]
  /** Height of this part with everything below it. */
  room: number
}

/** Places every part: the subject first, then its parts beside it, on one side or on both. */
export function layOut(map: Branch, measure: Measure, bothSides: boolean): Drawing {
  const rtl = textDirection([map.text, ...map.children.map((part) => part.text)].join(' ')) !== 'ltr'

  const prepare = (branch: Branch, level: number, part: number): Placed => {
    const lines = wrap(branch.text, level, measure)
    const { padX, padY } = styleOf(level)
    const box: Box = {
      x: 0, y: 0, level, part, lines, dir: textDirection(branch.text),
      width: Math.ceil(Math.max(...lines.map((line) => measure(line, level)))) + padX * 2,
      height: lines.length * lineHeight(level) + padY * 2,
    }
    const children = branch.children.map((child, i) => prepare(child, level + 1, level ? part : i))
    return { box, children, room: Math.max(box.height, stack(children)) }
  }
  const gap = (level: number) => (level === 1 ? GAP_Y * 2 : GAP_Y)
  const stack = (items: Placed[]) =>
    items.reduce((sum, item) => sum + item.room, 0) + Math.max(0, items.length - 1) * gap(items[0]?.box.level ?? 1)

  const root = prepare(map, 0, -1)
  const first = [...root.children]
  const second: Placed[] = []
  if (bothSides) {
    // The first half stays on the side where reading begins.
    const all = stack(first)
    while (first.length > 1 && stack(first) - first[first.length - 1]!.room / 2 > all / 2) second.unshift(first.pop()!)
  }

  const boxes: Box[] = [root.box]
  const links: Drawing['links'] = []
  const place = (items: Placed[], parent: Box, middle: number, side: 1 | -1) => {
    // Boxes of one level under one parent begin on the same line.
    let top = middle - stack(items) / 2
    for (const item of items) {
      const { box } = item
      box.x = side === 1 ? parent.x + parent.width + GAP_X : parent.x - GAP_X - box.width
      const center = top + item.room / 2
      box.y = center - box.height / 2
      const [x1, x2] = side === 1 ? [parent.x + parent.width, box.x] : [parent.x, box.x + box.width]
      const bend = (x1 + x2) / 2
      const from = parent.y + parent.height / 2
      links.push({ path: `M${x1} ${from}C${bend} ${from} ${bend} ${center} ${x2} ${center}`, part: box.part })
      boxes.push(box)
      place(item.children, box, center, side)
      top += item.room + gap(box.level)
    }
  }
  root.box.y = -root.box.height / 2
  const start = rtl ? -1 : 1
  place(first, root.box, 0, start)
  place(second, root.box, 0, start === 1 ? -1 : 1)

  const left = Math.min(...boxes.map((box) => box.x)) - MARGIN
  const top = Math.min(...boxes.map((box) => box.y)) - MARGIN
  for (const box of boxes) {
    box.x -= left
    box.y -= top
  }
  return {
    boxes,
    links: links.map((link) => ({ ...link, path: shift(link.path, left, top) })),
    width: Math.ceil(Math.max(...boxes.map((box) => box.x + box.width)) + MARGIN),
    height: Math.ceil(Math.max(...boxes.map((box) => box.y + box.height)) + MARGIN),
  }
}

function shift(path: string, left: number, top: number): string {
  let across = false
  return path.replace(/-?[\d.]+(?:e-?\d+)?/g, (number) => {
    across = !across
    return String(Math.round((Number(number) - (across ? left : top)) * 10) / 10)
  })
}
