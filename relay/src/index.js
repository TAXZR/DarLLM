/**
 * Takes a report from DarLLM and opens an issue for it, so nobody needs a GitHub account.
 *
 * It alone holds the key, which can only write issues in one repository. The app is open source, so
 * nothing in it could prove that a report comes from it: whoever finds this address can send. So
 * the number and the size are limited, the text can do nothing on the page, and there is an off switch.
 */
import { DurableObject } from 'cloudflare:workers'
import { claim, endOf, limit, ofToday } from './count.js'
import { openIssue } from './github.js'
import { read } from './report.js'

const MOST_BYTES = 32 * 1024

const answer = (status, body) => Response.json(body, { status, headers: { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' } })
const refuse = (status, code) => answer(status, { code })

const isOpen = (env) => env.REPORTS !== 'off' && !!env.GITHUB_APP_ID && !!env.GITHUB_APP_KEY

/** One home has very many IPv6 addresses, which all start with the same four groups. Some get three, and so 65536 homes. */
export function connection(ip, length = 4) {
  if (!ip.includes(':')) return length < 4 ? '' : ip
  const [start, end] = ip.split('::')
  const groups = start.split(':').filter(Boolean)
  if (end !== undefined) {
    const last = end.split(':').filter(Boolean)
    while (groups.length + last.length < 8) groups.push('0')
    groups.push(...last)
  }
  return groups.slice(0, length).map((group) => parseInt(group, 16).toString(16)).join(':')
}

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== '/') return refuse(404, 'not_found')
    if (request.method === 'GET') return answer(200, { open: isOpen(env) })
    if (request.method !== 'POST') return refuse(405, 'invalid')
    // A web page would send its Origin. The app has none, so no page can make its visitors report.
    if (request.headers.has('Origin') || request.headers.get('Content-Type') !== 'application/json') return refuse(403, 'invalid')
    if (!isOpen(env)) return refuse(503, 'closed')
    const length = Number(request.headers.get('Content-Length'))
    if (!(length > 0 && length <= MOST_BYTES)) return refuse(413, 'invalid')
    const report = read(await request.json().catch(() => null))
    if (!report) return refuse(400, 'invalid')

    const counter = env.COUNTER.get(env.COUNTER.idFromName('all'))
    const ip = request.headers.get('CF-Connecting-IP') ?? ''
    const place = await counter.claim(report.id, connection(ip), connection(ip, 3), {
      each: limit(env.DAILY_EACH, 20),
      eachHour: limit(env.HOURLY_EACH, 5),
      wide: limit(env.DAILY_WIDE, 40),
      hour: limit(env.HOURLY_ALL, 30),
      all: limit(env.DAILY_ALL, 100),
    })
    if (place.number) return answer(200, { number: place.number })
    if (place.code) return refuse(place.code === 'busy' ? 409 : 429, place.code)
    try {
      const number = await openIssue(env, report, place.look)
      await counter.finish(report.id, number)
      return answer(201, { number })
    } catch (error) {
      // Only what GitHub said, never the report.
      console.error(String(error))
      await counter.release(report.id, !!(error.unsure || place.look))
      return refuse(502, 'failed')
    }
  },
}

/** Counts the reports of today. It keeps no addresses, only marks that cannot be read, and forgets all of it at midnight UTC. */
export class Counter extends DurableObject {
  async #today() {
    return ofToday(await this.ctx.storage.get('today'), Date.now())
  }

  async #keep(today) {
    await this.ctx.storage.put('today', today)
    await this.ctx.storage.setAlarm(endOf(today.day))
  }

  async alarm() {
    await this.ctx.storage.deleteAll()
  }

  /** See count.js. */
  async claim(id, from, around, limits) {
    return this.ctx.blockConcurrencyWhile(async () => {
      const today = await this.#today()
      const mark = async (text) => {
        const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`${today.salt} ${text}`))
        return btoa(String.fromCharCode(...new Uint8Array(hash)))
      }
      const place = claim(today, { id, who: await mark(from), wide: around && (await mark(around)) }, limits, Date.now())
      if (!place.code && !place.number) await this.#keep(today)
      return place
    })
  }

  async finish(id, number) {
    const today = await this.#today()
    if (!today.reports[id]) return // Midnight came in between.
    today.reports[id].number = number
    await this.#keep(today)
  }

  /** It did not get there, so it does not count. When that is not sure it does, and is looked for the next time. */
  async release(id, unsure) {
    const today = await this.#today()
    if (!today.reports[id]) return
    if (unsure) today.reports[id].unsure = true
    else delete today.reports[id]
    await this.#keep(today)
  }
}
