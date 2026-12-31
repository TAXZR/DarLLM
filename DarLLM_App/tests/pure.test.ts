import source from '../src-tauri/src/update_source.json'
import { relay } from '../src-tauri/src/report_source.json'
import { points, summary } from '../src/terms'
import { readdirSync, readFileSync } from 'node:fs'
import { expect, test } from 'vitest'
import { readCall, refusal } from '../dev/coreProxy'
import { textDirection } from '../src/chat/direction'
import { nextLength } from '../src/chat/smoothText'
import { CORE_METHODS, CoreError, DESKTOP_ONLY, parseStreamLine } from '../src/core/client'
import { fileKind } from '../src/files'
import { explain, groupByDay, operationName, visible } from '../src/text'

test('stream lines become events', () => {
  expect(parseStreamLine('{"chunk":"هلا"}')).toEqual({ type: 'chunk', text: 'هلا' })
  expect(parseStreamLine('{"done":true}')).toEqual({ type: 'done', cut: false })
  expect(parseStreamLine('{"done":true,"cut":true}')).toEqual({ type: 'done', cut: true })
  expect(
    parseStreamLine('{"error":{"code":"confirmation_required","capability_id":"a","confirmation_id":"b","description":"c","arguments":{"p":1}}}'),
  ).toEqual({ type: 'confirm', request: { capability_id: 'a', confirmation_id: 'b', description: 'c', arguments: { p: 1 } } })
  expect(() => parseStreamLine('{"error":{"code":"core_error","error":"x"}}')).toThrow(CoreError)
  expect(() => parseStreamLine('nope')).toThrow(CoreError)
  expect(() => parseStreamLine('null')).toThrow(CoreError)
})

test('text is revealed at word edges and always finishes', () => {
  const text = 'هذا كلام طويل شوي والباقي يجي'
  let shown = 0
  for (let i = 0; i < 1000 && shown < text.length; i++) {
    const next = nextLength(text, shown, 32, true)
    expect(next).toBeGreaterThan(shown)
    expect(next === text.length || /\s/.test(text[next]!)).toBe(true)
    shown = next
  }
  expect(shown).toBe(text.length)
})

test('a growing last word is held back', () => {
  expect(nextLength('كلمة ناقص', 0, 5000, false)).toBe(5)
  expect(nextLength('كلمة ناقص', 5, 5000, false)).toBe(5)
  expect(nextLength('كلمة ناقص', 5, 5000, true)).toBe(9)
})

test('labels', () => {
  expect(operationName('skill:file_ingest')).toBe('إضافة ملف')
  expect(operationName('skill:other')).toBe('skill:other')
  // An added operation must not borrow the name of a built-in one.
  expect(operationName('user:file_ingest')).toBe('user:file_ingest')
  expect(explain({ code: 'no_model', message: 'x' })).toContain('مودل')
  expect(explain({ code: 'new_code', message: 'details' })).toContain('غير متوقع')
  expect(explain({ code: 'constructor', message: 'details' })).toContain('غير متوقع')
  const at = (d: string) => ({ updated_at: d })
  const groups = groupByDay([at('2026-12-23T08:00:00'), at('2026-12-22T23:00:00'), at('2026-10-01T00:00:00')], new Date('2026-12-23T10:00:00'))
  expect(groups.map((g) => g.label)).toEqual(['اليوم', 'أمس', 'أقدم'])
})

test('the direction goes by the text, not only its first letter', () => {
  expect(textDirection('ArrayList في أغلب الحالات')).toBe('rtl')
  expect(textDirection('Use a LinkedList here')).toBe('ltr')
  expect(textDirection('123')).toBe('auto')
})

test('text without spaces is revealed too, while it is still arriving', () => {
  const text = 'A'.repeat(500)
  expect(nextLength(text, 0, 32, false)).toBeGreaterThan(0)
  expect(nextLength(text, 0, 32, false)).toBeLessThan(500)
  const faces = '😀'.repeat(200)
  for (let shown = 0; shown < faces.length; ) {
    shown = nextLength(faces, shown, 32, true)
    expect(/[\uD800-\uDBFF]$/.test(faces.slice(0, shown))).toBe(false)
  }
})

test('hidden and reordering characters are spelled out in an approval', () => {
  expect(visible('a\u202Efdp.exe')).toBe('a[U+202E]fdp.exe')
  expect(visible('x\u0000\u200By')).toBe('x[U+0000][U+200B]y')
  expect(visible('ملف محاضرة.pdf\nسطر')).toBe('ملف محاضرة.pdf\nسطر')
})

test('every error Core and the window can send has an Arabic text', () => {
  const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
  const server = read('../../DarLLM_Core/app/core_service/server.py')
  const plugins = ['base', 'github/account', 'github/api', 'github/plugin', 'github/snapshot'].map((name) => read(`../../DarLLM_Core/app/plugins/${name}.py`))
  // The web search of the phone names what happened to the search, which src/chat/Web.tsx explains.
  const rust = (readdirSync(new URL('../src-tauri/src/', import.meta.url), { recursive: true }) as string[])
    .map((name) => name.replaceAll('\\', '/'))
    .filter((name) => name.endsWith('.rs') && !name.endsWith('tests.rs') && name !== 'phone/web.rs')
  const codes = [
    ...plugins.flatMap((source) => [...source.matchAll(/"(plugin_\w+)"/g)].map((m) => m[1]!)),
    ...[...server.matchAll(/"code": "(\w+)"/g), ...server.matchAll(/, \d{3}, "(\w+)"\)/g)].map((m) => m[1]!),
    ...rust.flatMap((name) =>
      [...read(`../src-tauri/src/${name}`).split('#[cfg(test)]\nmod tests')[0]!.matchAll(/(?:ApiError|Self)::new\(\s*"(\w+)"/g)].map((m) => m[1]!),
    ),
  ]
  expect(codes).toContain('no_model')
  expect(codes).toContain('plugin_limit')
  expect(codes).toContain('identity_damaged')
  for (const code of ['engine_stopped', 'window_failed', 'update_too_new', 'file_too_large']) expect(codes).toContain(code)
  // Faults of the program itself, and one this screen can never cause.
  const internal = ['cloud_model', 'confirmation_required', 'invalid_request', 'automation_busy']
  const missing = codes.filter((code) => !internal.includes(code) && explain({ code, message: '?' }).includes(code))
  expect([...new Set(missing)]).toEqual([])
})

test('the window allows exactly the calls the screens make', () => {
  const source = readFileSync(new URL('../src-tauri/src/desktop.rs', import.meta.url), 'utf8')
  const list = /ALLOWED_METHODS[^=]*= \[([^\]]*)\]/.exec(source)![1]!
  expect([...list.matchAll(/"(\w+)"/g)].map((m) => m[1])).toEqual([...CORE_METHODS])
})

test('the development address answers only this page', () => {
  const good = { method: 'POST', headers: { origin: 'http://127.0.0.1:1420', 'content-type': 'application/json' } }
  expect(refusal(good)).toBeNull()
  expect(refusal({ ...good, method: 'GET' })).toBe(405)
  expect(refusal({ ...good, headers: { ...good.headers, origin: 'https://example.com' } })).toBe(403)
  expect(refusal({ ...good, headers: { 'content-type': 'application/json' } })).toBe(403)
  expect(refusal({ ...good, headers: { ...good.headers, 'content-type': 'text/plain' } })).toBe(415)
  expect(readCall('{"method":"models"}')).toEqual({ method: 'models', params: {} })
  expect(readCall('{"method":"chat_stream","params":{"message":"x"}}')).toEqual({ method: 'chat_stream', params: { message: 'x' } })
  for (const body of ['{"method":"run_skill"}', 'not json', 'null', '{}']) expect(readCall(body)).toBeNull()
})

test('the page knows the same kinds of files as Core', () => {
  const core = readFileSync(new URL('../../DarLLM_Core/app/core/file_types.py', import.meta.url), 'utf8')
  const named = (list: string) => [...core.split(`${list} = frozenset({`)[1]!.split('})')[0]!.matchAll(/"\.(\w+)"/g)].map((m) => m[1]!)
  for (const kind of named('IMAGE_EXTENSIONS')) expect(fileKind(`a.${kind}`)).toBe('picture')
  for (const kind of named('RECORDINGS')) expect(fileKind(`a.${kind}`)).toBe('recording')
})

test('the phone answers everything that it does not leave to the computer', () => {
  const core = readFileSync(new URL('../src-tauri/src/phone/mod.rs', import.meta.url), 'utf8')
  const answered = CORE_METHODS.filter((method) => core.includes(`"${method}" =>`) || core.includes(`"${method}" |`) || core.includes(`| "${method}"`))
  expect(CORE_METHODS.filter((method) => !answered.includes(method))).toEqual(CORE_METHODS.filter((method) => DESKTOP_ONLY.includes(method)))
})

test('every place names one version', () => {
  const read = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8')
  const { version } = JSON.parse(read('src-tauri/tauri.conf.json')) as { version: string }
  expect(JSON.parse(read('package.json')).version).toBe(version)
  expect(read('src-tauri/Cargo.toml')).toContain(`version = "${version}"`)
  expect(read('../DarLLM_Core/pyproject.toml')).toContain(`\nversion = "${version}"`)
  expect(read('../DarLLM_Core/app/__init__.py')).toContain(`__version__ = "${version}"`)
})

test('the first screen and the privacy text name every place that something goes to', () => {
  const all = (list: { text: string }[]) => list.map((point) => point.text).join('\n')
  expect(all(summary(false))).toMatch(/Tavily[^]*Ollama/)
  expect(all(summary(true))).toContain('Tavily')
  expect(all(summary(true))).not.toContain('Ollama')
  for (const name of ['Tavily', 'Ollama', 'Hugging Face', 'GitHub', 'Python', 'Microsoft']) expect(all(points('privacy', false))).toContain(name)
  for (const name of ['Tavily', 'Hugging Face', 'GitHub', 'Google']) expect(all(points('privacy', true))).toContain(name)
  expect(all(points('terms', true))).toContain(source.page.replace('https://', ''))
  expect(new Set(points('privacy', false).map((point) => point.title)).size).toBe(points('privacy', false).length)
})

test('the texts speak of our own service exactly when this build has one', () => {
  const readme = readFileSync(new URL('../../README.md', import.meta.url), 'utf8')
  expect(relay === '' || /^https:\/\/.+\/$/.test(relay)).toBe(true)
  for (const phone of [false, true]) {
    expect(points('privacy', phone).some((point) => point.text.includes('Cloudflare'))).toBe(relay !== '')
  }
  expect(readme.includes('Cloudflare')).toBe(relay !== '')
})
