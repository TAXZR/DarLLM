import type { IncomingMessage } from 'node:http'
import type { Plugin } from 'vite'
import { CORE_METHODS } from '../src/core/client.ts'

const ORIGIN = 'http://127.0.0.1:1420'
const allowed = new Set<unknown>([...CORE_METHODS, 'chat_stream'])

/**
 * Any site open in the same browser can send requests to this address. Only this
 * page can send its own Origin, so everything else is turned away.
 */
export function refusal(request: Pick<IncomingMessage, 'method' | 'headers'>): number | null {
  if (request.method !== 'POST') return 405
  if (request.headers.origin !== ORIGIN) return 403
  if (request.headers['content-type'] !== 'application/json') return 415
  return null
}

/** Reads the call, or returns null when the page may not make it. */
export function readCall(body: string): { method: string; params: object } | null {
  try {
    const { method, params } = JSON.parse(body)
    return allowed.has(method) ? { method, params: params ?? {} } : null
  } catch {
    return null
  }
}

/**
 * Lets `npm run dev` talk to a running Core from an ordinary browser.
 * The token stays in this Node process; the page never sees it.
 * Only used by the dev server. The real app goes through src-tauri.
 */
export function coreDevProxy(): Plugin {
  return {
    name: 'core-dev-proxy',
    apply: 'serve',
    configureServer(server) {
      const url = process.env.DARLLM_CORE_URL
      const token = process.env.DARLLM_CORE_TOKEN
      const session = process.env.DARLLM_CORE_SESSION_ID ?? 'dev-browser'
      server.middlewares.use('/__core', async (req, res) => {
        const refuse = (status: number, code: string, error: string) => {
          res.statusCode = status
          res.end(JSON.stringify({ code, error }))
        }
        const status = refusal(req)
        if (status) return refuse(status, 'forbidden', 'Only the DarLLM page can use this address.')
        if (!url || !token) return refuse(503, 'core_down', 'Set DARLLM_CORE_URL and DARLLM_CORE_TOKEN.')
        const abort = new AbortController()
        res.on('close', () => abort.abort())
        try {
          const parts: Buffer[] = []
          for await (const part of req) parts.push(part as Buffer)
          const call = readCall(Buffer.concat(parts).toString('utf8'))
          if (!call) return refuse(403, 'forbidden', 'This call is not available to the page.')
          const reply = await fetch(`${url}/api`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
            body: JSON.stringify({ method: call.method, params: { ...call.params, session_id: session } }),
            signal: abort.signal,
          })
          res.statusCode = reply.status
          res.setHeader('Content-Type', reply.headers.get('content-type') ?? 'application/json')
          for await (const chunk of reply.body!) res.write(chunk)
          res.end()
        } catch (error) {
          if (!res.headersSent) res.statusCode = 503
          res.end(JSON.stringify({ code: 'core_down', error: String(error) }))
        }
      })
    },
  }
}
