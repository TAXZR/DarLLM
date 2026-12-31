// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { parseStreamLine, type StreamEvent } from '../src/core/client'
import { NEWS_VERSION } from '../src/news'
import { TERMS_VERSION } from '../src/terms'

/** Answers wait here until the test sends their events and ends them. */
const fake = vi.hoisted(() => ({ emit: (_: StreamEvent) => {}, end: () => {} }))
vi.mock('../src/core', async (original) => ({
  ...(await original<typeof import('../src/core')>()),
  core: {
    start: async () => {},
    call: async (method: string) => {
      if (method === 'engine_status') return { state: 'ready', model: 'm' }
      if (method === 'conversations') return { conversations: [] }
      if (method === 'new_chat') return { conversation_id: 'c1' }
      return { ok: true }
    },
    stream: (_: unknown, emit: (event: StreamEvent) => void, signal: AbortSignal) =>
      new Promise<void>((resolve) => {
        fake.emit = emit
        fake.end = resolve
        signal.addEventListener('abort', () => resolve())
      }),
    setWindowTheme: () => {},
    appIcon: async () => null,
    onDrop: () => () => {},
  },
}))

beforeEach(() => {
  localStorage.setItem('terms.agreed', TERMS_VERSION)
  localStorage.setItem('news.seen', NEWS_VERSION)
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
})
afterEach(cleanup)

const report = (...states: string[]) => {
  const steps = states.map((status, i) => ({ id: `s${i}`, target: ['file:search', 'skill:calculator'][i], detail: ['محاضرة', '10/2'][i], status }))
  const progress = { stage: 'agent', done: states.filter((s) => s === 'succeeded').length, total: steps.length, steps }
  act(() => fake.emit(parseStreamLine(JSON.stringify({ progress }))))
}
const panel = () => screen.getByLabelText('خطوات المهمة', { selector: 'section' })

async function ask() {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  const box = screen.getByRole('textbox', { name: /رسالت/ })
  await act(async () => {
    fireEvent.change(box, { target: { value: 'سو الخطوات' } })
    fireEvent.keyDown(box, { key: 'Enter' })
  })
}

test('the panel opens with the plan, follows it, and closes with the answer', async () => {
  await ask()
  expect(panel().hasAttribute('inert')).toBe(true)
  report('running', 'pending')
  expect(panel().hasAttribute('inert')).toBe(false)
  expect(panel().textContent).toMatch(/البحث في الملفات.*محاضرة.*شغال عليها.*الآلة الحاسبة.*10\/2.*تنتظر/)
  report('succeeded', 'running')
  expect(screen.getByText('1 من 2')).toBeTruthy()
  report('succeeded', 'succeeded')
  act(() => fake.emit({ type: 'chunk', text: 'الجواب' }))
  expect(panel().hasAttribute('inert')).toBe(false)
  await act(async () => fake.end())
  await waitFor(() => expect(panel().hasAttribute('inert')).toBe(true))
  // The message keeps its steps, and can show them again.
  fireEvent.click(screen.getByRole('button', { name: 'الخطوات' }))
  expect(panel().hasAttribute('inert')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'الخطوات' }))
  expect(panel().hasAttribute('inert')).toBe(true)
})

test('closing the panel during the work keeps it closed', async () => {
  await ask()
  report('running', 'pending')
  fireEvent.click(screen.getByRole('button', { name: 'سكر الخطوات' }))
  report('succeeded', 'running')
  expect(panel().hasAttribute('inert')).toBe(true)
})

test('after a stop no step claims to be running or waiting', async () => {
  await ask()
  report('running', 'pending')
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'وقف الرد' })))
  fireEvent.click(screen.getByRole('button', { name: 'الخطوات' }))
  expect(panel().textContent).toMatch(/وقفت.*ما بدت/)
  expect(panel().textContent).not.toMatch(/شغال|تنتظر/)
  expect(document.querySelector('.now')).toBeNull()
})

test('an answer without a plan has no panel', async () => {
  await ask()
  act(() => fake.emit({ type: 'progress', progress: { stage: 'search', done: 0, total: 0 } }))
  act(() => fake.emit({ type: 'chunk', text: 'الجواب' }))
  expect(panel().hasAttribute('inert')).toBe(true)
  expect(screen.queryByRole('button', { name: 'الخطوات' })).toBeNull()
})
