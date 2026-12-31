// @vitest-environment jsdom
import { readFileSync } from 'node:fs'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { CoreError, DESKTOP_ONLY, type CoreMethod } from '../src/core/client'
import { NEWS_VERSION } from '../src/news'
import { TERMS_VERSION } from '../src/terms'

const fake = vi.hoisted(() => ({ back: null as null | (() => void), list: {}, sent: [] as string[], asked: [] as string[] }))
vi.mock('../src/core', async (original) => ({
  ...(await original<typeof import('../src/core')>()),
  core: {
    phone: true,
    canAttach: false,
    canOpen: false,
    start: async () => {},
    call: async (method: string) => {
      fake.asked.push(method)
      if (method === 'engine_status') return { state: 'ready', model: 'm' }
      if (method === 'models') return { models: [] }
      if (method === 'main_model') return { model: null }
      if (method === 'model_list') return { allowed: null, device: null, disk_free: 9e9, too_big: 0, models: [], job: null, ...fake.list }
      if (method === 'memory') return { memory: { enabled: true, profile: { name: '', university: '', major: '', language: '', notes: '' } } }
      if (method === 'storage') return { storage: { data_bytes: 2e6, disk_free_bytes: 50e9 } }
      if (method === 'conversations') return { conversations: [] }
      return { conversation_id: 'c1' }
    },
    stream: async ({ message }: { message: string }) => {
      fake.sent.push(message)
      throw new CoreError('engine_stopped', 'x')
    },
    setWindowTheme: () => {},
    appIcon: async () => null,
    onDrop: () => () => {},
    onBack: (listener: () => void) => {
      fake.back = listener
      return () => void (fake.back = null)
    },
  },
}))

beforeEach(async () => {
  localStorage.setItem('terms.agreed', TERMS_VERSION)
  localStorage.setItem('news.seen', NEWS_VERSION)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  fake.sent.length = 0
  fake.list = {}
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
})
afterEach(cleanup)

test('only what works on a phone is offered', async () => {
  expect(screen.queryByText('الإضافات')).toBeNull()
  expect(screen.queryByLabelText('أرفق ملف')).toBeNull()
  for (const name of ['ارسم صورة', 'أدوات الملفات', 'اقرأه بصوت']) expect(screen.queryByLabelText(name)).toBeNull()
  await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
  expect(screen.queryByText('التعليمات الأساسية')).toBeNull()
  await act(async () => void fireEvent.click(screen.getByText('المودلات')))
  expect(screen.getByText(/أقرا حجم الذاكرة ونوع المعالج والكرت المدمج، وأقيس سرعة المعالج في أقل من ثانية، عشان/)).toBeTruthy()
  expect(screen.queryByText('حدث القائمة')).toBeNull()
  // A screen that asks the phone for something it does not have would only show an error.
  expect(fake.asked.filter((method) => DESKTOP_ONLY.includes(method as CoreMethod))).toEqual([])
})

test('the phone says which chip it has, and what the list goes by', async () => {
  const show = async (device: object) => {
    fake.list = { allowed: true, too_big: 2, device: { ram: 12 * 2 ** 30, chip: null, gpu: null, gpu_memory: 0, measured: false, ...device } }
    await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
    await act(async () => void fireEvent.click(screen.getByText('المودلات')))
    return screen.getByText(/^جهازك/).textContent
  }
  expect(await show({ chip: 'Snapdragon 8 Gen 2', gpu: 'Adreno 740', measured: true })).toMatch(
    /^جهازك: ذاكرة 12 GB، ومعالج Snapdragon 8 Gen 2، وكرت مدمج Adreno 740، والفاضي في التخزين .* ما عرضت 2 مودلات أثقل على جهازك\. رتبتها على/
  )
  await act(async () => fake.back!())
  // What the phone does not say is left out.
  const plain = await show({})
  expect(plain).toMatch(/^جهازك: ذاكرة 12 GB، والفاضي/)
  expect(plain).not.toContain('رتبتها')
})

test('back returns to the chat, and closes the app only from there', async () => {
  expect(fake.back).toBeNull()
  await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
  await act(async () => fake.back!())
  expect(screen.queryByRole('heading', { name: 'الإعدادات' })).toBeNull()
  expect(fake.back).toBeNull()
})

test('Enter is a new line, and errors speak of the phone', async () => {
  const field = screen.getByLabelText('رسالتك')
  await act(async () => void fireEvent.change(field, { target: { value: 'هلا' } }))
  await act(async () => void fireEvent.keyDown(field, { key: 'Enter' }))
  expect(fake.sent).toEqual([])
  await act(async () => void fireEvent.click(screen.getByLabelText('أرسل')))
  expect(fake.sent).toEqual(['هلا'])
  expect(screen.getByRole('alert').textContent).toContain('ذاكرة الجوال')
})

test('a screen that slides away can no longer be used, and then goes', async () => {
  await act(async () => void fireEvent.click(screen.getByLabelText('القائمة')))
  await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
  const talk = screen.getByLabelText('رسالتك').closest<HTMLElement>('.talk')!
  expect(talk.hasAttribute('inert')).toBe(true)
  await vi.waitFor(() => expect(talk.hidden).toBe(true))
  await act(async () => void fireEvent.click(screen.getByText('ارجع للمحادثة')))
  expect(document.querySelector('.page')!.hasAttribute('inert')).toBe(true)
  expect([talk.hidden, talk.hasAttribute('inert')]).toEqual([false, false])
  await vi.waitFor(() => expect(document.querySelector('.page, .scrim')).toBeNull())
})

test('without motion a screen goes at once', async () => {
  cleanup()
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduced-motion'), addEventListener: () => {}, removeEventListener: () => {} }))
  vi.resetModules()
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
  await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
  await act(async () => fake.back!())
  expect(document.querySelector('.page')).toBeNull()
})

test('Android paints no blue square over what is pressed', () => {
  expect(readFileSync('src/styles.css', 'utf8')).toMatch(/html \{[^}]*-webkit-tap-highlight-color: transparent/)
})

test('the privacy text leaves out what a phone does not have, and back closes only the text', async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
  const backOfPage = fake.back!
  await act(async () => void fireEvent.click(screen.getByText('سياسة الخصوصية')))
  expect(screen.getByRole('dialog').textContent).not.toMatch(/Ollama|Windows|Python/)
  const backOfText = fake.back!
  // Android tells both.
  await act(async () => (backOfPage(), backOfText()))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(screen.getByRole('heading', { name: 'الإعدادات' })).toBeTruthy()
})

test('back closes what is new, and it does not come again', async () => {
  cleanup()
  localStorage.removeItem('news.seen')
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
  expect(screen.getByRole('dialog', { name: 'وش الجديد' }).textContent).toContain('صورة التنبيهات')
  await act(async () => fake.back!())
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(localStorage.getItem('news.seen')).toBe(NEWS_VERSION)
  expect(fake.back).toBeNull()
})
