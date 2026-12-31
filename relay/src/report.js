/** What the app sends, and what is written on the page from it. */

const KINDS = { problem: 'مشكلة', idea: 'ملاحظة' }
/** The app has the same two numbers (DarLLM_App/src/useReport.ts). */
const LEAST = 10
const MOST = 4000
const TITLE = 70
const LINE = 100

/** Characters that are invisible or reorder text. Letters are joined by U+200C and U+200D, so these stay. */
const HIDDEN = /[\u0000-\u0008\u000B-\u001F\u007F-\u009F\u00AD\u034F\u061C\u115F\u1160\u17B4\u17B5\u180B-\u180F\u200B\u200E\u200F\u2028-\u202E\u2060-\u206F\u2800\u3164\uFEFF\uFFA0\u{E0000}-\u{E0FFF}]/gu
const LETTER = /[\p{L}\p{N}]/gu

const escape = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

/** GitHub does not break the lines of a <pre>, so long ones are broken here, between words. */
function wrap(line) {
  const lines = []
  while (line.length > LINE) {
    const space = line.lastIndexOf(' ', LINE)
    const cut = space > 0 ? space : line.indexOf(' ', LINE)
    if (cut < 0) break
    lines.push(line.slice(0, cut))
    line = line.slice(cut + 1)
  }
  return [...lines, line].join('\n')
}

function titleOf(text) {
  const letters = [...text.split('\n')[0]]
  return letters.length > TITLE ? `${letters.slice(0, TITLE).join('').trim()}…` : letters.join('')
}

/** Null when it is not a whole report. */
export function read(sent) {
  const { id, kind, text, version, system } = sent ?? {}
  if (typeof id !== 'string' || !/^[0-9a-f-]{36}$/.test(id)) return null
  if (typeof kind !== 'string' || !Object.hasOwn(KINDS, kind) || typeof text !== 'string') return null
  if (typeof version !== 'string' || !/^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(version)) return null
  if (typeof system !== 'string' || !/^[A-Za-z][A-Za-z0-9 .]{0,40}$/.test(system)) return null
  const clean = text.toWellFormed().replace(/\r\n?/g, '\n').replace(HIDDEN, '').trim()
  if ((clean.match(LETTER)?.length ?? 0) < LEAST || clean.length > MOST) return null
  return {
    id,
    title: `[${KINDS[kind]}] ${titleOf(clean)}`,
    // Inside <pre> GitHub makes no links, pictures or mentions, so a stranger's text can call nobody.
    body: `<pre dir="auto">\n${escape(clean.split('\n').map(wrap).join('\n'))}\n</pre>\n\nDarLLM ${version}، ${system}. أُرسل من داخل التطبيق.`,
  }
}
