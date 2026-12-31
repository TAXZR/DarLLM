// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { CoreError, type UpdateStatus } from '../src/core/client'
import { NEWS_VERSION } from '../src/news'
import { TERMS_VERSION } from '../src/terms'

const fake = vi.hoisted(() => ({
  phone: false,
  back: null as null | (() => void),
  checks: 0,
  installed: [] as Record<string, string>[],
  links: [] as string[],
  fail: '' as string,
  now: {} as UpdateStatus,
  published: null as UpdateStatus['offer'],
}))
vi.mock('../src/core', async (original) => {
  const failing = () => {
    if (fake.fail) throw new CoreError(fake.fail, 'x')
  }
  return {
    ...(await original<typeof import('../src/core')>()),
    core: {
      get phone() {
        return fake.phone
      },
      canAttach: false,
      canOpen: false,
      start: async () => {},
      call: async (method: string) => {
        if (method === 'engine_status') return { state: 'ready', model: 'm' }
        if (method === 'memory') return { memory: { enabled: true, profile: { name: '', university: '', major: '', language: '', notes: '' } } }
        if (method === 'storage') return { storage: { data_bytes: 2e6, disk_free_bytes: 50e9 } }
        if (method === 'conversations') return { conversations: [] }
        return { conversation_id: 'c1' }
      },
      setWindowTheme: () => {},
      appIcon: async () => null,
      onDrop: () => () => {},
      onBack: (listener: () => void) => {
        fake.back = listener
        return () => void (fake.back = null)
      },
      openLink: (url: string) => void fake.links.push(url),
      updates: {
        status: async () => structuredClone(fake.now),
        check: async () => {
          fake.checks++
          failing()
          fake.now.offer = fake.published
          return structuredClone(fake.now)
        },
        download: async () => {
          failing()
          fake.now.offer = { ...fake.now.offer!, state: 'ready', done: fake.now.offer!.size }
        },
        stop: async () => {},
        install: async (kept: Record<string, string>) => {
          failing()
          fake.installed.push(kept)
        },
      },
    },
  }
})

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
  localStorage.clear()
  localStorage.setItem('terms.agreed', TERMS_VERSION)
  localStorage.setItem('news.seen', NEWS_VERSION)
  Object.assign(fake, { phone: false, checks: 0, installed: [], links: [], fail: '' })
  fake.now = { version: '0.3.0', page: 'https://github.com/a/b', installs: true, offer: null }
  fake.published = { version: '0.4.0', notes: '- **بحث** في الويب', size: 54e6, runs: true, done: 0, state: 'waiting' }
})
afterEach(cleanup)

const open = async () => {
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
}
const press = (name: string | RegExp) => act(async () => void fireEvent.click(screen.getByRole('button', { name })))

test('a new version is told with its notes, and comes in two steps that the user takes', async () => {
  await open()
  expect(screen.getByText(/فيه تحديث جديد/).textContent).toContain('DarLLM 0.4.0')
  await act(async () => void fireEvent.change(screen.getByLabelText('رسالتك'), { target: { value: 'مسودة' } }))
  await press('شوف وش الجديد')
  expect(screen.getByText('بحث').tagName).toBe('STRONG')
  expect(fake.now.offer!.state).toBe('waiting')
  await press(/نزله/)
  expect(fake.installed).toEqual([])
  await press('ثبته الحين')
  expect(fake.installed).toHaveLength(1)
  expect(fake.installed[0]!.draft).toBe('مسودة')
  await press('صفحته في GitHub')
  expect(fake.links).toEqual(['https://github.com/a/b/releases/tag/v0.4.0'])
})

test('without internet, or a page, nothing is said until the user asks', async () => {
  fake.fail = 'update_offline'
  await open()
  expect(fake.checks).toBe(1)
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.queryByText(/تحديث جديد/)).toBeNull()
  // The internet is back.
  fake.fail = ''
  await act(async () => void window.dispatchEvent(new Event('online')))
  expect(screen.getByText(/فيه تحديث جديد/)).toBeTruthy()
  // Not again a moment later.
  await act(async () => void window.dispatchEvent(new Event('online')))
  expect(fake.checks).toBe(2)
})

test('a refused signature is explained when the user asks', async () => {
  fake.fail = 'update_refused'
  await open()
  expect(screen.queryByRole('alert')).toBeNull()
  await press('الإعدادات')
  await press('شيك الحين')
  expect(screen.getByRole('alert').textContent).toContain('توقيعه')
})

test('looking can be switched off, and the user can still look', async () => {
  localStorage.setItem('updates.off', '1')
  fake.published = null
  await open()
  await act(async () => void window.dispatchEvent(new Event('online')))
  expect(fake.checks).toBe(0)
  await press('الإعدادات')
  expect(screen.getByRole<HTMLInputElement>('switch', { name: /دور على التحديثات/ }).checked).toBe(false)
  await press('شيك الحين')
  expect(fake.checks).toBe(1)
  expect(screen.getByText('ما فيه نسخة أجدد من نسختك.')).toBeTruthy()
  await act(async () => void fireEvent.click(screen.getByRole('switch', { name: /دور على التحديثات/ })))
  expect(localStorage.getItem('updates.off')).toBe('')
})

test('a closed note stays closed for that version only', async () => {
  await open()
  await press('سكر تنبيه التحديث')
  cleanup()
  await open()
  expect(screen.queryByText(/فيه تحديث جديد/)).toBeNull()
  cleanup()
  fake.published = { ...fake.published!, version: '0.5.0' }
  await open()
  expect(screen.getByText(/فيه تحديث جديد/).textContent).toContain('0.5.0')
})

test('a copy from the project folder is told, and led to the page', async () => {
  fake.now.installs = false
  await open()
  await press('شوف وش الجديد')
  expect(screen.queryByRole('button', { name: /نزله/ })).toBeNull()
  expect(screen.getByText(/من مجلد المشروع/)).toBeTruthy()
})

test('a system that is too old is told, and offered no download', async () => {
  for (const state of ['waiting', 'ready'] as const) {
    fake.published = { ...fake.published!, runs: false, state }
    await open()
    await press('شوف وش الجديد')
    expect(screen.getByText(/يحتاج Windows أحدث/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /نزله|ثبته/ })).toBeNull()
    cleanup()
  }
})

test('a phone keeps the draft only for as long as Android asks', async () => {
  fake.phone = true
  fake.published = { ...fake.published!, state: 'ready' }
  await open()
  await act(async () => void fireEvent.change(screen.getByLabelText('رسالتك'), { target: { value: 'مسودة' } }))
  await press('شوف وش الجديد')
  await press('ثبته الحين')
  expect(localStorage.getItem('draft')).toBe('مسودة')
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
  expect(localStorage.getItem('draft')).toBeNull()
  // The back button closes this window, not the app.
  await act(async () => fake.back!())
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(fake.back).toBeNull()
})
