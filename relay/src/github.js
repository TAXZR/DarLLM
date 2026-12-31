/** Signs in as the GitHub App and opens one issue. */
import { limit } from './count.js'

const API = 'https://api.github.com'
const WAIT_MS = 8000
/** GitHub gives no more at once. All of a day are among them. */
const PAGE = 100

const base64url = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const json = (value) => base64url(new TextEncoder().encode(JSON.stringify(value)))

/** One value of DER: its kind, its length and its bytes. */
function der(kind, ...parts) {
  const size = parts.reduce((sum, part) => sum + part.length, 0)
  const length = size < 128 ? [size] : size < 256 ? [0x81, size] : [0x82, size >> 8, size & 255]
  return [kind, ...length, ...parts.flatMap((part) => [...part])]
}

/** GitHub gives the key as PKCS#1. The crypto here reads only PKCS#8, which is the same key inside a small wrapper. */
function pkcs8(pem) {
  const bytes = Uint8Array.from(atob(pem.replace(/-----[^-]+-----|\\n|\s/g, '')), (letter) => letter.charCodeAt(0))
  if (!pem.includes('BEGIN RSA PRIVATE KEY')) return bytes
  const rsaEncryption = [0x30, 13, 6, 9, 0x2a, 0x86, 0x48, 0x86, 0xf7, 13, 1, 1, 1, 5, 0]
  return new Uint8Array(der(0x30, [2, 1, 0], rsaEncryption, der(4, bytes)))
}

async function appToken(id, pem) {
  const algorithm = { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }
  const key = await crypto.subtle.importKey('pkcs8', pkcs8(pem), algorithm, false, ['sign'])
  const now = Math.floor(Date.now() / 1000)
  const text = `${json({ alg: 'RS256', typ: 'JWT' })}.${json({ iat: now - 60, exp: now + 300, iss: id.trim() })}`
  const signature = await crypto.subtle.sign(algorithm, key, new TextEncoder().encode(text))
  return `${text}.${base64url(new Uint8Array(signature))}`
}

async function ask(env, token, path, body) {
  const reply = await fetch(API + path, {
    method: body ? 'POST' : 'GET',
    headers: {
      Accept: 'application/vnd.github+json',
      Authorization: `Bearer ${token}`,
      'User-Agent': 'darllm-reports',
      'X-GitHub-Api-Version': '2026-03-10',
      ...(body && { 'Content-Type': 'application/json' }),
    },
    body: body && JSON.stringify(body),
    redirect: 'manual',
    signal: AbortSignal.timeout(limit(env.GITHUB_WAIT_MS, WAIT_MS)),
  })
  // After a fault of its own GitHub may still have done it.
  if (!reply.ok) throw Object.assign(new Error(`GitHub answered ${reply.status} to ${path}`), { refused: reply.status < 500 })
  return reply.json()
}

/** Not shown on the page. By it a report is found again. */
const mark = (id) => `\n\n<!-- ${id} -->`

/** Answers its number. With `look` an earlier try may have opened it, so it is looked for first. */
export async function openIssue(env, { id: report, title, body }, look) {
  const app = await appToken(env.GITHUB_APP_ID, env.GITHUB_APP_KEY)
  const { id } = await ask(env, app, `/repos/${env.REPOSITORY}/installation`)
  // Asks for no more than this, also if somebody gives the app more later.
  const { token } = await ask(env, app, `/app/installations/${id}/access_tokens`, {
    repositories: [env.REPOSITORY.split('/')[1]],
    permissions: { issues: 'write' },
  })
  const issues = `/repos/${env.REPOSITORY}/issues`
  if (look) {
    const last = await ask(env, token, `${issues}?state=all&sort=created&direction=desc&per_page=${PAGE}`)
    const there = last.find((issue) => issue.body?.endsWith(mark(report)))
    if (there) return there.number
  }
  try {
    const { number } = await ask(env, token, issues, { title, body: body + mark(report) })
    if (!Number.isInteger(number)) throw new Error('GitHub gave no number')
    return number
  } catch (error) {
    throw Object.assign(error instanceof Error ? error : new Error(String(error)), { unsure: !error.refused })
  }
}
