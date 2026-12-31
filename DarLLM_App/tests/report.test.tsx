// @vitest-environment jsdom
import { NEWS_VERSION } from '../src/news'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { CoreError, type ReportStatus, type Reports } from '../src/core/client'
import { points, summary, TERMS_VERSION } from '../src/terms'

// A build that knows the address of the service.
vi.mock('../src-tauri/src/report_source.json', () => ({ relay: 'https://reports.example/' }))

const fake = vi.hoisted(() => ({
  phone: false,
  back: null as null | (() => void),
  links: [] as string[],
  fail: '',
  sent: [] as { id: string; kind: string; text: string }[],
  reports: undefined as Reports | undefined,
}))
vi.mock('../src/core', async (original) => ({
  ...(await original<typeof import('../src/core')>()),
  core: {
    get phone() {
      return fake.phone
    },
    get reports() {
      return fake.reports
    },
    canAttach: false,
    canOpen: false,
    // Core does not start, which is when a report matters most.
    start: async () => {
      throw new CoreError('core_start_failed', 'x')
    },
    call: async () => {
      throw new CoreError('core_down', 'x')
    },
    setWindowTheme: () => {},
    appIcon: async () => null,
    onDrop: () => () => {},
    onBack: (listener: () => void) => {
      fake.back = listener
      return () => void (fake.back = null)
    },
    openLink: (url: string) => void fake.links.push(url),
  },
}))

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  // jsdom has no dialogs.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  localStorage.setItem('terms.agreed', TERMS_VERSION)
  localStorage.setItem('news.seen', NEWS_VERSION)
  Object.assign(fake, { phone: false, back: null, links: [], fail: '', sent: [] })
  fake.reports = {
    status: async (): Promise<ReportStatus> => ({ version: '1.0.1', system: 'Windows build 26100', page: 'https://github.com/a/b/issues' }),
    send: async (report) => {
      fake.sent.push(report)
      if (fake.fail) throw new CoreError(fake.fail, 'x')
      return 12
    },
  }
})
afterEach(cleanup)

const open = async () => {
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
}
const press = (name: string | RegExp) => act(async () => void fireEvent.click(screen.getByRole('button', { name })))
const box = () => screen.getByLabelText<HTMLTextAreaElement>('بلاغك')
const type = (text: string) => act(async () => void fireEvent.change(box(), { target: { value: text } }))
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })

test('a build without the service has no button', async () => {
  fake.reports = undefined
  await open()
  expect(screen.queryByRole('button', { name: 'بلغ عن مشكلة' })).toBeNull()
})

test('a report says that it is public and what goes with it, and is sent with one press', async () => {
  await open()
  await press('بلغ عن مشكلة')
  const said = screen.getByRole('dialog').textContent
  expect(said).toContain('البلاغ عام')
  expect(said).toContain('DarLLM 1.0.1')
  expect(said).toContain('Windows build 26100')
  for (const empty of ['   قصير   ', '؟'.repeat(20), '\u3164'.repeat(20)]) {
    await type(empty)
    expect(button('أرسل البلاغ').disabled).toBe(true)
  }
  await act(async () => void fireEvent.click(screen.getByLabelText('ملاحظة أو اقتراح')))
  await type('أبي زر ينسخ الرد كامل')
  await press('أرسل البلاغ')
  expect(fake.sent).toHaveLength(1)
  expect(fake.sent[0]).toMatchObject({ kind: 'idea', text: 'أبي زر ينسخ الرد كامل' })
  expect(screen.getByRole('dialog').textContent).toContain('ورقمه 12')
  await press('شوفه في GitHub')
  expect(fake.links).toEqual(['https://github.com/a/b/issues/12'])
  await press('اكتب بلاغ ثاني')
  expect(box().value).toBe('')
})

test('what did not arrive stays, and trying again is the same report until its words change', async () => {
  fake.fail = 'report_offline'
  await open()
  await press('بلغ عن مشكلة')
  await type('المودل يوقف عند ثالث كلمة')
  await press('أرسل البلاغ')
  expect(screen.getByRole('dialog').textContent).toContain('ما قدرت أرسل البلاغ')
  await press('سكر')
  expect(screen.queryByRole('dialog')).toBeNull()
  await press('بلغ عن مشكلة')
  expect(box().value).toBe('المودل يوقف عند ثالث كلمة')
  await press('أرسل البلاغ')
  await type('المودل يوقف عند رابع كلمة')
  fake.fail = ''
  await press('أرسل البلاغ')
  const [first, second, third] = fake.sent
  expect(second!.id).toBe(first!.id)
  expect(third!.id).not.toBe(first!.id)
})

test('while the service is off, the page on GitHub is offered instead', async () => {
  fake.fail = 'report_closed'
  await open()
  await press('بلغ عن مشكلة')
  expect(screen.queryByRole('button', { name: 'صفحة البلاغات في GitHub' })).toBeNull()
  await type('المودل يوقف عند ثالث كلمة')
  await press('أرسل البلاغ')
  expect(box().value).toBe('المودل يوقف عند ثالث كلمة')
  await press('صفحة البلاغات في GitHub')
  expect(fake.links).toEqual(['https://github.com/a/b/issues'])
})

test("Android's back button closes the window", async () => {
  fake.phone = true
  await open()
  await press('بلغ عن مشكلة')
  await act(async () => fake.back!())
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the privacy text says where a report goes, and everybody is asked again', () => {
  expect(TERMS_VERSION).toBe('3')
  for (const phone of [false, true]) {
    const all = points('privacy', phone).map((point) => point.text).join('\n')
    expect(all).toContain('Cloudflare')
    expect(all).not.toContain('ما عندنا سيرفر')
    expect(summary(phone).map((point) => point.text).join('\n')).toContain('صفحة عامة على GitHub')
  }
})
