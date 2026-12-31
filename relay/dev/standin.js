/**
 * The relay on this computer, with a small GitHub made here instead of the real one. Nothing leaves
 * the computer. `npm run try` opens it on http://127.0.0.1:8787 and prints the issues; the tests use it too.
 */
import { createVerify, generateKeyPairSync } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { convertV4MiniflareOptions, Miniflare, Response } from 'miniflare'

const source = fileURLToPath(new URL('../src/', import.meta.url))
const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 })

/** `form` is how the key is written: pkcs1 as GitHub gives it. */
export async function open({ port = 0, form = 'pkcs1', onIssue = (_issue) => {}, ...bindings } = {}) {
  const github = { issues: [], broken: false, asked: [], onIssue }
  const signed = (header) => {
    const [head, claims, signature] = header.replace('Bearer ', '').split('.')
    const { iss, iat, exp } = JSON.parse(Buffer.from(claims, 'base64url'))
    const now = Date.now() / 1000
    return iss === '42' && iat < now && exp > now && exp - iat <= 600 && createVerify('sha256').update(`${head}.${claims}`).verify(publicKey, signature, 'base64url')
  }
  const relay = new Miniflare(convertV4MiniflareOptions({
    port,
    host: '127.0.0.1',
    modulesRoot: source,
    modules: ['index.js', 'count.js', 'report.js', 'github.js'].map((name) => ({ type: 'ESModule', path: source + name })),
    compatibilityDate: '2026-12-17',
    durableObjects: { COUNTER: { className: 'Counter', useSQLite: true } },
    bindings: {
      ...JSON.parse(readFileSync(new URL('../wrangler.jsonc', import.meta.url), 'utf8').replace(/^\s*\/\/.*$/gm, '')).vars,
      GITHUB_APP_ID: '42',
      GITHUB_APP_KEY: privateKey.export({ type: form, format: 'pem' }),
      ...bindings,
    },
    async outboundService(request) {
      const { host, pathname } = new URL(request.url)
      const token = request.headers.get('Authorization') ?? ''
      github.asked.push(`${request.method} ${host}${pathname}`)
      if (host !== 'api.github.com' || !request.headers.get('User-Agent')) return new Response('', { status: 403 })
      if (github.broken) return new Response('', { status: 500 })
      if (pathname === '/repos/TAXZR/DarLLM/installation' && signed(token)) return Response.json({ id: 7 })
      if (pathname === '/app/installations/7/access_tokens' && signed(token)) {
        const { repositories, permissions } = await request.json()
        const narrow = `${repositories}` === 'DarLLM' && JSON.stringify(permissions) === '{"issues":"write"}'
        return narrow ? Response.json({ token: 'only-issues' }, { status: 201 }) : new Response('', { status: 422 })
      }
      if (pathname === '/repos/TAXZR/DarLLM/issues' && token === 'Bearer only-issues') {
        if (request.method === 'GET') return Response.json(github.issues.map((issue, index) => ({ ...issue, number: index + 1 })).reverse())
        const issue = await request.json()
        github.issues.push(issue)
        await github.onIssue(issue)
        if (github.silent) return new Response('', { status: 502 })
        return Response.json({ number: github.issues.length }, { status: 201 })
      }
      return new Response('', { status: 401 })
    },
  }))
  const url = (await relay.ready).href
  return { url, github, close: () => relay.dispose() }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { url } = await open({ port: 8787, REPORTS: process.argv[2] ?? 'on', onIssue: (issue) => console.log(`\n${issue.title}\n${issue.body}`) })
  console.log(`${url} (nothing is sent to GitHub)`)
}
