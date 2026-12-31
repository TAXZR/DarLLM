import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { open } from '../dev/standin.js'
import { claim, endOf, limit, ofToday } from '../src/count.js'
import { read } from '../src/report.js'

const report = (more) => ({ id: crypto.randomUUID(), kind: 'problem', text: 'المودل يوقف عند ثالث كلمة', version: '1.0.1', system: 'Windows build 26100', ...more })

let relay
before(async () => void (relay = await open({ DAILY_EACH: '3', DAILY_ALL: '6' })))
after(() => relay.close())

async function send(body, { ip = '1.1.1.1', to = relay, ...headers } = {}) {
  const reply = await fetch(to.url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'CF-Connecting-IP': ip, ...headers },
    body: typeof body === 'string' ? body : JSON.stringify(body),
  })
  const { code, number } = await reply.json()
  return [reply.status, code ?? number]
}

test('a report becomes one issue, also when it is sent again', async () => {
  assert.deepEqual(await (await fetch(relay.url)).json(), { open: true })
  const first = report()
  assert.deepEqual(await send(first), [201, 1])
  assert.deepEqual(await send(first), [200, 1])
  assert.equal(relay.github.issues.length, 1)
  assert.equal(relay.github.issues[0].title, '[مشكلة] المودل يوقف عند ثالث كلمة')
  assert.match(relay.github.issues[0].body, /^<pre dir="auto">\nالمودل يوقف عند ثالث كلمة\n<\/pre>\n\nDarLLM 1\.0\.1، Windows build 26100\. أُرسل من داخل التطبيق\.\n\n<!-- [0-9a-f-]{36} -->$/)
})

test('the same report twice at once is one issue', async () => {
  const twice = report()
  let let_go
  relay.github.onIssue = () => new Promise((resolve) => (let_go = resolve))
  const first = send(twice, { ip: '2.2.2.2' })
  while (!let_go) await new Promise((resolve) => setTimeout(resolve, 5))
  assert.deepEqual(await send(twice, { ip: '2.2.2.2' }), [409, 'busy'])
  let_go()
  relay.github.onIssue = () => {}
  assert.deepEqual(await first, [201, 2])
})

test('what did not reach GitHub does not count, and can be sent again', async () => {
  relay.github.broken = true
  const one = report()
  for (let i = 0; i < 5; i++) assert.deepEqual(await send(one, { ip: '3.3.3.3' }), [502, 'failed'])
  relay.github.broken = false
  assert.deepEqual(await send(one, { ip: '3.3.3.3' }), [201, 3])
})

test('what GitHub took without saying so is found again, and not written twice', async () => {
  for (const slow of [false, true]) {
    const other = await open({ GITHUB_WAIT_MS: '300' })
    if (slow) other.github.onIssue = () => new Promise((resolve) => setTimeout(resolve, 600))
    else other.github.silent = true
    const one = report()
    assert.deepEqual(await send(one, { to: other }), [502, 'failed'])
    assert.equal(other.github.issues.length, 1)
    other.github.silent = false
    other.github.onIssue = () => {}
    assert.deepEqual(await send(report(), { to: other }), [201, 2])
    assert.deepEqual(await send(one, { to: other }), [201, 1])
    assert.deepEqual(await send(one, { to: other }), [200, 1])
    assert.equal(other.github.issues.length, 2)
    await other.close()
  }
})

const limits = { each: 4, eachHour: 2, wide: 6, hour: 5, all: 9 }
const MINUTE = 60_000
/** Sends one after the other, and gives the codes. */
const counted = (today, people, now) => people.map(([who, wide]) => claim(today, { id: crypto.randomUUID(), who, wide }, limits, now).code ?? 'ok')

test('an hour, a wide network and a day have their limits', () => {
  const today = { reports: {} }
  assert.deepEqual(counted(today, [['a'], ['a'], ['a'], ['b']], 0), ['ok', 'ok', 'later', 'ok'])
  assert.deepEqual(counted(today, [['a'], ['a'], ['a']], 61 * MINUTE), ['ok', 'ok', 'too_many'])
  // One who has a whole /48 is a new connection each time, and still one person.
  const wide = { reports: {} }
  for (let hour = 0; hour < 3; hour++) assert.deepEqual(counted(wide, [[`${hour}x`, 'w'], [`${hour}y`, 'w']], hour * 61 * MINUTE), ['ok', 'ok'])
  assert.deepEqual(counted(wide, [['z', 'w'], ['z', 'v'], ['v4', '']], 200 * MINUTE), ['too_many', 'ok', 'ok'])
  const crowd = { reports: {} }
  assert.deepEqual(counted(crowd, 'abcdef'.split('').map((who) => [who]), 0), ['ok', 'ok', 'ok', 'ok', 'ok', 'later'])
  assert.deepEqual(counted(crowd, 'ghijk'.split('').map((who) => [who]), 61 * MINUTE), ['ok', 'ok', 'ok', 'ok', 'full'])
})

test('a try that ended without an answer keeps its place and is looked for', () => {
  const today = { reports: {} }
  const one = { id: 'x', who: 'a' }
  assert.deepEqual(claim(today, one, limits, 0), {})
  assert.deepEqual(claim(today, one, limits, MINUTE - 1), { code: 'busy' })
  assert.deepEqual(claim(today, one, limits, MINUTE), { look: true })
  today.reports.x.unsure = true
  assert.deepEqual(claim(today, one, limits, MINUTE + 1), { look: true })
  assert.deepEqual(claim(today, one, limits, MINUTE + 2), { code: 'busy' })
  assert.equal(Object.keys(today.reports).length, 1)
})

test('at midnight UTC everything is forgotten', () => {
  const late = Date.parse('2026-12-31T23:59:59Z')
  const kept = ofToday(undefined, late)
  assert.equal(kept.day, '2026-12-31')
  kept.reports.x = { who: 'a', at: late, number: 5 }
  assert.equal(ofToday(kept, late), kept)
  assert.equal(new Date(endOf(kept.day)).toISOString(), '2027-01-01T00:00:00.000Z')
  const next = ofToday(kept, late + 1000)
  assert.deepEqual([next.day, next.reports], ['2027-01-01', {}])
  assert.notEqual(next.salt, kept.salt)
})

test('a setting that is missing does not switch a limit off', async () => {
  assert.deepEqual([undefined, '', 'x', '0', '-1', '7'].map((value) => limit(value, 5)), [5, 5, 5, 5, 5, 7])
  const other = await open({ HOURLY_EACH: 'x' })
  for (let i = 1; i <= 5; i++) assert.deepEqual(await send(report(), { to: other }), [201, i])
  assert.deepEqual(await send(report(), { to: other }), [429, 'later'])
  await other.close()
})

test('one connection has a limit, and so has the day', async () => {
  // Two addresses of one home.
  assert.deepEqual(await send(report(), { ip: '2001:db8:1:2::5' }), [201, 4])
  assert.deepEqual(await send(report(), { ip: '2001:db8:1:2:9:9:9:9' }), [201, 5])
  assert.deepEqual(await send(report(), { ip: '2001:0db8:0001:0002::7' }), [201, 6])
  // The day is full, for everybody.
  assert.deepEqual(await send(report(), { ip: '9.9.9.9' }), [429, 'full'])
  const small = await open({ DAILY_EACH: '1' })
  assert.deepEqual(await send(report(), { to: small }), [201, 1])
  assert.deepEqual(await send(report(), { to: small }), [429, 'too_many'])
  assert.deepEqual(await send(report(), { to: small, ip: '9.9.9.9' }), [201, 2])
  await small.close()
})

test('off, or without its key, it takes nothing', async () => {
  for (const settings of [{ REPORTS: 'off' }, { GITHUB_APP_KEY: '' }]) {
    const closed = await open(settings)
    assert.deepEqual(await (await fetch(closed.url)).json(), { open: false })
    assert.deepEqual(await send(report(), { to: closed }), [503, 'closed'])
    assert.deepEqual(closed.github.asked, [])
    await closed.close()
  }
})

test('a key in the other form works too', async () => {
  const other = await open({ form: 'pkcs8' })
  assert.deepEqual(await send(report(), { to: other }), [201, 1])
  await other.close()
})

test('web pages and what is not a report are turned away', async () => {
  const asked = relay.github.asked.length
  assert.deepEqual(await send(report(), { Origin: 'https://example.com' }), [403, 'invalid'])
  assert.deepEqual(await send(report(), { 'Content-Type': 'text/plain' }), [403, 'invalid'])
  assert.deepEqual(await send(report({ text: 'ا'.repeat(40_000) })), [413, 'invalid'])
  assert.deepEqual(await send('{'), [400, 'invalid'])
  for (const wrong of [{ id: 'x' }, { kind: 'toString' }, { kind: ['problem'] }, { text: 'قصير' }, { text: ' '.repeat(50) }, { text: 'ا'.repeat(4001) }, { text: 5 }, { text: '\u3164'.repeat(50) }, { text: '\u{E0041}'.repeat(50) }, { text: '\u2800\u115F!؟ .'.repeat(20) }, { version: '1.0.1 @x' }, { system: 'Windows\n@x' }]) {
    assert.deepEqual(await send(report(wrong)), [400, 'invalid'], JSON.stringify(wrong))
  }
  assert.equal((await fetch(relay.url, { method: 'DELETE' })).status, 405)
  assert.equal((await fetch(`${relay.url}x`)).status, 404)
  assert.equal(relay.github.asked.length, asked)
})

test('the text can do nothing on the page', () => {
  const { title, body } = read(report({ text: 'x</pre>\n\n@someone #1 ![p](https://x/y.png) <img src=x>\u202E\u0000 &lt;' }))
  assert.equal(body.match(/<(?!pre dir="auto">|\/pre>)/), null)
  assert.equal(body.match(/<\/pre>/g).length, 1)
  assert.ok(body.includes('x&lt;/pre&gt;\n\n@someone #1'))
  assert.ok(body.includes('&amp;lt;'))
  assert.ok(!/[\u202E\u0000]/.test(body))
  assert.equal(title, '[مشكلة] x</pre>')
})

test('long lines are broken between words, and nothing is lost', () => {
  const words = Array.from({ length: 300 }, (_, i) => `كلمة${i}`).join(' ')
  const lines = (text) => read(report({ text })).body.split('</pre>')[0].split('\n').slice(1, -1)
  assert.ok(lines(words).every((line) => line.length <= 100))
  assert.equal(lines(words).join(' '), words)
  assert.equal(lines(`${'x'.repeat(250)}\n\n  ثاني سطر`).join('|'), `${'x'.repeat(250)}||  ثاني سطر`)
  assert.equal([...read(report({ text: `${'😀'.repeat(90)}\nالمودل يوقف عند ثالث كلمة` })).title].length, '[مشكلة] '.length + 71)
})
