/** Decides whether one more report may go on. `today` holds the reports of one day, by their ids. */

/** While a report is on its way, the same one is not sent again. GitHub answers long before this. */
const ON_ITS_WAY_MS = 60_000
const HOUR_MS = 60 * 60 * 1000

const dayOf = (now) => new Date(now).toISOString().slice(0, 10)

/** What was kept, if it is of today. Yesterday's is not carried over, also when the alarm that deletes it is late. */
export const ofToday = (kept, now) => (kept?.day === dayOf(now) ? kept : { day: dayOf(now), salt: crypto.randomUUID(), reports: {} })

/** The midnight (UTC) after that day, when all of it is deleted. */
export const endOf = (day) => Date.parse(day) + 24 * HOUR_MS

/** A setting that is missing or no number must not switch a limit off. */
export const limit = (value, otherwise) => (Number(value) > 0 ? Number(value) : otherwise)

/**
 * Answers {} when it may go on, {look: true} when GitHub may have it already, its number when that is known,
 * or the code of a refusal. `who` and `wide` are marks of the connection and of the larger network around it.
 */
export function claim(today, { id, who, wide }, limits, now) {
  const known = today.reports[id]
  if (known?.number) return { number: known.number }
  if (known && !known.unsure && now - known.at < ON_ITS_WAY_MS) return { code: 'busy' }
  // It has its place already. Its first try may have reached GitHub without an answer.
  if (known) {
    today.reports[id] = { ...known, at: now, unsure: false }
    return { look: true }
  }
  const reports = Object.values(today.reports)
  const lately = reports.filter((report) => now - (report.first ?? report.at) < HOUR_MS)
  const of = (all, name, mark) => all.filter((report) => report[name] === mark).length
  if (reports.length >= limits.all) return { code: 'full' }
  if (of(reports, 'who', who) >= limits.each || (wide && of(reports, 'wide', wide) >= limits.wide)) return { code: 'too_many' }
  if (lately.length >= limits.hour || of(lately, 'who', who) >= limits.eachHour) return { code: 'later' }
  today.reports[id] = { who, wide, at: now, first: now }
  return {}
}
