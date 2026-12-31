import { version } from '../package.json'
// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { type EngineStatus, CoreError, type MediaModel, type ModelList, type ModelWeight, type OfferedModel, type Placement, type PluginInfo, type WebStatus } from '../src/core/client'
import { NEWS_VERSION } from '../src/news'
import { TERMS_VERSION } from '../src/terms'
import logo from '../src/logo.json'

const fake = vi.hoisted(() => ({ calls: [] as [string, unknown][], sent: [] as unknown[], drop: (_: unknown) => {}, fail: {} as Record<string, string>, wait: {} as Record<string, Promise<void>>, profile: {} as Record<string, string>, discarded: [] as string[], offers: {} as ModelList, found: [] as OfferedModel[], plugin: {} as PluginInfo, links: [] as string[], media: {} as Record<string, string>, chats: [] as { id: string; title: string; asked?: string[] }[], mediaModels: [] as MediaModel[], icon: 'night', restarts: [] as unknown[], engine: {} as EngineStatus, placement: null as Placement | null, weight: null as ModelWeight | null, web: { enabled: false, has_key: false } as WebStatus }))
vi.mock('../src/core', async (original) => ({
  ...(await original<typeof import('../src/core')>()),
  core: {
    start: async () => void fake.calls.push(['start', null]),
    call: async (method: string, params: unknown) => {
      fake.calls.push([method, params])
      await fake.wait[method]
      if (fake.fail[method]) throw new CoreError(fake.fail[method], 'x')
      if (method === 'engine_status') return fake.engine
      if (method === 'engine_placement') return { placement: fake.placement && { ...fake.placement } }
      if (method === 'model_weight') return { weight: fake.weight }
      if (method === 'retry_card') fake.placement = null
      const model = (id: string) => ({ id, name: `${id} • Local`, capabilities: ['chat'], source: id === 'other' ? 'models-folder' : 'ollama-store' })
      if (method === 'models') return { models: [model('m'), model('other'), { ...model('far'), name: 'far:cloud', provider: 'local-runtime', source: 'local-runtime', metadata: { installed_size_gb: 0.1, cloud: true } }] }
      if (method === 'main_model') return { model: model('m') }
      if (method === 'memory') {
        return { memory: { enabled: true, profile: { name: '', university: '', major: '', language: '', notes: '', ...fake.profile } } }
      }
      if (method === 'model_list') return structuredClone(fake.offers)
      if (method === 'search_models') return { models: structuredClone(fake.found) }
      if (method === 'media_status') return { images: null, listening: null, voices: null, ...fake.media }
      if (method === 'media_list') return { models: structuredClone(fake.mediaModels), job: null }
      if (method === 'speak') return { audio: btoa('x'), parts: 2 }
      if (method === 'model_job') return { job: fake.offers.job }
      if (method === 'allow_device_specs') fake.offers.allowed = (params as { allowed: boolean }).allowed
      if (method === 'download_model') {
        fake.offers.job = { id: 'gemma', kind: 'download', total: 4e9, done: 1e9, state: 'running', error: null, speed: 1e7 }
      }
      if (method === 'plugin_action') {
        const { action, source } = params as { action: string; source?: string }
        if (action === 'sign_in') {
          fake.plugin.sign_in = { state: 'waiting', account: null, code: 'ABCD-1234', url: 'https://github.com/login/device', error: null }
        }
        for (const item of fake.plugin.sources) if (item.id === source) item.allowed = action === 'allow'
      }
      if (method === 'plugins' || method === 'plugin_action') return { plugins: [structuredClone(fake.plugin)] }
      if (method === 'attachment_preview') return { kind: 'text', text: 'محتوى الملف' }
      if (method === 'set_web_search') {
        const { enabled, key } = params as { enabled?: boolean; key?: string }
        fake.web = { enabled: enabled ?? fake.web.enabled, has_key: key === undefined ? fake.web.has_key : key !== '' }
      }
      if (method === 'web_search' || method === 'set_web_search') return { web: fake.web }
      if (method === 'storage') return { storage: { data_bytes: 2e6, disk_free_bytes: 50e9 } }
      if (method === 'delete_chat') fake.chats = fake.chats.filter((c) => c.id !== (params as { conversation_id: string }).conversation_id)
      if (method === 'conversations') {
        return { conversations: fake.chats.map((c) => ({ asked: [], ...c, updated_at: new Date().toISOString(), message_count: 1, current: false })) }
      }
      if (method === 'current_chat') return { conversation: { messages: [{ role: 'user', content: 'كلام قديم' }] } }
      if (method === 'new_chat') return { conversation_id: 'c1' }
      return { ok: true }
    },
    stream: async (request: unknown) => {
      fake.sent.push(request)
      throw new CoreError(fake.fail.chat_stream ?? 'core_down', 'gone')
    },
    discardAttachments: async (paths: string[]) => void fake.discarded.push(...paths),
    keepAttachments: async () => {},
    setWindowTheme: () => {},
    appIcon: async () => fake.icon,
    restartWithIcon: async (colour: string, kept: Record<string, string>) => {
      fake.restarts.push([colour, kept])
      for (const [key, value] of Object.entries(kept)) localStorage.setItem(key, value)
    },
    openLink: (url: string) => void fake.links.push(url),
    updates: {
      status: async () => ({ version: '0.4.0', page: '', installs: true, offer: null }),
      check: async () => {
        fake.calls.push(['update_check', null])
        return { version: '0.4.0', page: '', installs: true, offer: null }
      },
    },
    onBack: () => () => {},
    onDrop: (listener: (files: unknown) => void) => {
      fake.drop = listener
      return () => {}
    },
  },
}))

const memoryBox = 'اللي تبي المودل يعرفه عنك'

beforeEach(() => {
  // jsdom has no dialogs.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  fake.calls.length = fake.sent.length = fake.discarded.length = 0
  fake.fail = {}
  fake.engine = { state: 'ready', model: 'm • Local' }
  fake.placement = null
  fake.weight = null
  localStorage.removeItem('weight.closed')
  fake.wait = {}
  fake.links.length = 0
  fake.media = {}
  fake.chats = []
  fake.mediaModels = []
  fake.plugin = {
    id: 'github',
    name: 'GitHub',
    sign_in: { state: 'signed_out', account: null, code: null, url: null, error: null },
    sources: [],
    choose_url: 'https://github.com/apps/darllm/installations/new',
  }
  fake.profile = {}
  fake.found = []
  fake.offers = {
    allowed: null,
    device: { ram: 16 * 2 ** 30, gpu: 'Card', gpu_memory: 8 * 2 ** 30 },
    disk_free: 9e10,
    too_big: 2,
    models: [
      {
        id: 'gemma', name: 'Gemma', maker: 'Google', about: 'للاستخدام اليومي', license: 'Apache 2.0', license_url: 'https://x',
        size: 4e9, vision: true, fast: true, best: true, tested: true, done: 0, model_id: null,
      },
    ],
    job: null,
  }
  localStorage.setItem('terms.agreed', TERMS_VERSION)
  localStorage.setItem('news.seen', NEWS_VERSION)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
})
afterEach(cleanup)

test('the lost connection notice leaves after a restart, though the failed message stays', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  const box = screen.getByRole('textbox', { name: /رسالت/ })
  fireEvent.change(box, { target: { value: 'هلا' } })
  fireEvent.keyDown(box, { key: 'Enter' })
  fireEvent.click(await screen.findByRole('button', { name: 'شغله من جديد' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'شغله من جديد' })).toBeNull())
  await screen.findByText('m')
  expect(screen.getAllByText(/انقطع الاتصال/)).toHaveLength(1)
})

test('a file can be sent without typing a message', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  act(() => fake.drop([{ path: '/w/a.pdf', name: 'a.pdf' }]))
  // It can be looked at before it is sent, and from the conversation after.
  fireEvent.click(screen.getByRole('button', { name: 'a.pdf' }))
  await screen.findByText('محتوى الملف')
  expect(fake.calls).toContainEqual(['attachment_preview', { path: '/w/a.pdf', page: 0 }])
  fireEvent.click(screen.getByRole('button', { name: 'سكر' }))
  await waitFor(() => expect(screen.queryByText('محتوى الملف')).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'أرسل' }))
  await waitFor(() => expect(fake.sent).toEqual([{ conversationId: 'c1', message: 'وش في هذا الملف؟', attachments: ['/w/a.pdf'], confirmed: [], mode: 'auto' }]))
  fireEvent.click(screen.getByRole('button', { name: 'a.pdf' }))
  await screen.findByText('محتوى الملف')
})

test('a message whose conversation cannot start goes back to the box', async () => {
  fake.fail.new_chat = 'disk_full'
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  act(() => fake.drop([{ path: '/w/a.pdf', name: 'a.pdf' }]))
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: /رسالت/ })
  fireEvent.change(box, { target: { value: 'سؤال طويل' } })
  await act(async () => void fireEvent.keyDown(box, { key: 'Enter' }))
  expect(screen.getByRole('alert').textContent).toContain('ما فيه مساحة كافية')
  expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: /رسالت/ }).value).toBe('سؤال طويل')
  expect(screen.getByRole('button', { name: 'a.pdf' })).toBeTruthy()
  expect(fake.sent).toEqual([])
  fake.fail = {}
  await act(async () => void fireEvent.keyDown(screen.getByRole('textbox', { name: /رسالت/ }), { key: 'Enter' }))
  expect(fake.sent).toHaveLength(1)
})

test('settings change the memory, and keep an unsent draft', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  const box = screen.getByRole('textbox', { name: 'رسالتك' })
  fireEvent.change(box, { target: { value: 'مسودة' } })
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  fireEvent.change(await screen.findByRole('textbox', { name: memoryBox }), { target: { value: 'أدرس علوم الحاسب' } })
  fireEvent.click(screen.getByRole('button', { name: 'احفظ' }))
  await screen.findByText('انحفظت.')
  const saved = fake.calls.find(([method]) => method === 'save_memory')
  expect(saved?.[1]).toMatchObject({ notes: 'أدرس علوم الحاسب', enabled: true })
  fireEvent.click(screen.getByRole('radio', { name: 'نخيل' }))
  expect(document.documentElement.dataset).toMatchObject({ theme: 'dark', colour: 'palm' })
  fireEvent.click(screen.getByRole('button', { name: 'ارجع للمحادثة' }))
  expect((box as HTMLTextAreaElement).value).toBe('مسودة')
})

test('the note about having no model closes for good, and comes back after a model was there and went', async () => {
  const { App } = await import('../src/App')
  const text = /ما فيه مودل شات على جهازك/
  fake.engine = { state: 'no_model', model: null }
  const first = render(<App />)
  await screen.findByText(text)
  fireEvent.click(screen.getByRole('button', { name: 'سكر التنبيه' }))
  // It folds away first, and cannot be used meanwhile.
  expect(screen.getByText(text).closest('.fold')!.hasAttribute('inert')).toBe(true)
  await waitFor(() => expect(screen.queryByText(text)).toBeNull())
  first.unmount()
  const second = render(<App />)
  await waitFor(() => expect((screen.getByRole('textbox', { name: 'رسالتك' }) as HTMLTextAreaElement).disabled).toBe(false))
  await act(async () => {})
  expect(screen.queryByText(text)).toBeNull()
  second.unmount()
  fake.engine = { state: 'ready', model: 'm • Local' }
  const third = render(<App />)
  await screen.findByText('m')
  third.unmount()
  fake.engine = { state: 'no_model', model: null }
  render(<App />)
  await screen.findByText(text)
})

test('an engine that is missing is said, and that note does not close', async () => {
  const { App } = await import('../src/App')
  const { explain } = await import('../src/text')
  fake.engine = { state: 'no_engine', model: null }
  render(<App />)
  await screen.findByText(explain({ code: 'runtime_unavailable', message: '' }))
  expect(screen.queryByRole('button', { name: 'سكر التنبيه' })).toBeNull()
})

test('a colour changes the page at once, and the icon with a restart that keeps the draft', async () => {
  const { App } = await import('../src/App')
  const { unmount } = render(<App />)
  await screen.findByText('m')
  fireEvent.change(screen.getByRole('textbox', { name: 'رسالتك' }), { target: { value: 'مسودة' } })
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  const pick = async (name: string) => fireEvent.click(await screen.findByRole('radio', { name }))
  for (const { label, dark } of Object.values(logo.colours)) {
    await pick(label)
    expect(document.documentElement.dataset.theme).toBe(dark ? 'dark' : 'light')
  }
  // The icon has this one already.
  await pick('ليل')
  expect(screen.queryByRole('button', { name: 'أعد التشغيل' })).toBeNull()
  await pick('خزامى')
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'أعد التشغيل' })))
  expect(fake.restarts).toEqual([['lavender', { theme: 'lavender', 'updates.off': '', 'updates.closed': '', 'suggestions.off': '', 'no_model.closed': '', 'weight.closed': '', 'terms.agreed': TERMS_VERSION, 'news.seen': NEWS_VERSION, draft: 'مسودة' }]])
  unmount()
  render(<App />)
  expect(((await screen.findByRole('textbox', { name: 'رسالتك' })) as HTMLTextAreaElement).value).toBe('مسودة')
  expect(localStorage.getItem('draft')).toBeNull()
})

test.each([['light', 'cloud'], ['dark', 'night'], ['snow', 'snow'], ['?', 'cloud']])('the saved theme %s shows %s', async (saved, colour) => {
  localStorage.setItem('theme', saved)
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  expect(document.documentElement.dataset.colour).toBe(colour)
})

test('the user agrees, downloads a model, sees it arrive and uses it', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  fireEvent.click(await screen.findByRole('radio', { name: 'other' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['set_main_model', { model_id: 'other' }]))
  // Nothing about the device or the list shows before the answer.
  expect(screen.queryByText('Gemma')).toBeNull()
  fireEvent.click(await screen.findByRole('button', { name: 'اسمح' }))
  await screen.findByText('Gemma')
  expect(fake.calls).toContainEqual(['allow_device_specs', { allowed: true }])
  screen.getByText('الأنسب لجهازك')
  fireEvent.click(screen.getByRole('button', { name: 'نزله' }))
  await screen.findByRole('button', { name: 'وقف مؤقتًا' })
  expect(fake.calls).toContainEqual(['download_model', { model_id: 'gemma' }])
  expect(screen.getByRole('progressbar').getAttribute('value')).toBe('1000000000')
  fake.offers.job = { ...fake.offers.job!, state: 'done' }
  Object.assign(fake.offers.models[0]!, { done: 4e9, model_id: 'gguf:gemma/Gemma' })
  fireEvent.click(await screen.findByRole('button', { name: 'استخدمه' }, { timeout: 3000 }))
  await waitFor(() => expect(fake.calls).toContainEqual(['set_main_model', { model_id: 'gguf:gemma/Gemma' }]))
})

test('a heavy model asks first while the specs are not read', async () => {
  const { App } = await import('../src/App')
  fake.offers.allowed = false
  fake.offers.device = null
  Object.assign(fake.offers.models[0]!, { fast: null, best: false, heavy: true, memory: 19.9e9 })
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  const calls = (name: string) => fake.calls.filter(([method]) => method === name)
  fireEvent.click(await screen.findByRole('button', { name: 'نزله' }))
  screen.getByRole('group', { name: 'المودل ثقيل' })
  fireEvent.click(screen.getByRole('button', { name: 'خلاص' }))
  expect(screen.queryByRole('group', { name: 'المودل ثقيل' })).toBeNull()
  expect(calls('download_model')).toHaveLength(0)
  fireEvent.click(screen.getByRole('button', { name: 'نزله' }))
  fireEvent.click(screen.getByRole('button', { name: 'نزله على كل حال' }))
  await waitFor(() => expect(calls('download_model')).toHaveLength(1))
  expect(calls('allow_device_specs')).toHaveLength(0)
})

test('from a heavy model the user can let the specs be read', async () => {
  const { App } = await import('../src/App')
  fake.offers.allowed = false
  fake.offers.device = null
  Object.assign(fake.offers.models[0]!, { fast: null, best: false, heavy: true, memory: 19.9e9 })
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  fireEvent.click(await screen.findByRole('button', { name: 'نزله' }))
  fireEvent.click(screen.getByRole('button', { name: 'اسمح وشف اللي يناسبني' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['allow_device_specs', { allowed: true }]))
  expect(fake.calls.some(([method]) => method === 'download_model')).toBe(false)
})

test('a download that failed says why and can go on', async () => {
  const { App } = await import('../src/App')
  fake.offers.allowed = true
  fake.offers.models[0]!.done = 1e9
  fake.offers.job = { id: 'gemma', kind: 'download', total: 4e9, done: 1e9, state: 'failed', error: 'offline', speed: 0 }
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  await screen.findByText(/انقطع الاتصال بالإنترنت/)
  fake.fail.download_model = 'disk_full'
  fireEvent.click(screen.getByRole('button', { name: 'كمل التنزيل' }))
  await screen.findByText(/ما فيه مساحة كافية/)
  fireEvent.click(screen.getByRole('button', { name: 'احذف اللي نزل' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['discard_download', { model_id: 'gemma' }]))
})

test('deleting a model asks first, and only models in the models folder can be deleted', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  fireEvent.click(await screen.findByRole('button', { name: 'احذف other' }))
  expect(screen.queryByRole('button', { name: 'احذف m' })).toBeNull()
  expect(fake.calls.some(([method]) => method === 'remove_model_file')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'احذفه من الجهاز' }))
  await screen.findByText('انحذف المودل.')
  expect(fake.calls).toContainEqual(['remove_model_file', { model_id: 'other' }])
})

test('an engine that closed is noticed when a question fails', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  const asked = () => fake.calls.filter(([method]) => method === 'engine_status').length
  const before = asked()
  fake.fail.chat_stream = 'runtime_unavailable'
  const box = screen.getByRole('textbox', { name: 'رسالتك' })
  fireEvent.change(box, { target: { value: 'هلا' } })
  fireEvent.keyDown(box, { key: 'Enter' })
  await screen.findByText(/محرك المودل هذا ما هو شغال/)
  await waitFor(() => expect(asked()).toBe(before + 1))
})

test('files past the limit are turned away at once', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  const files = Array.from({ length: 34 }, (_, i) => ({ path: `/w/${i}`, name: `f${i}` }))
  act(() => fake.drop(files.slice(0, 30)))
  act(() => fake.drop(files.slice(30)))
  await screen.findByText(/32 ملف/)
  expect(screen.getAllByRole('button', { name: /^شيل/ })).toHaveLength(32)
  expect(fake.discarded).toEqual(['/w/32', '/w/33'])
})

test('a file that is gone says so in the viewer', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  fake.fail.attachment_preview = 'not_found'
  act(() => fake.drop([{ path: '/w/a.pdf', name: 'a.pdf' }]))
  fireEvent.click(screen.getByRole('button', { name: 'a.pdf' }))
  await screen.findByText(/ما لقيت نسخة الملف/)
})

test('settings show a failed save and keep what was typed', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  const notes = await screen.findByRole('textbox', { name: memoryBox })
  fireEvent.change(notes, { target: { value: 'ملاحظة' } })
  fake.fail.save_memory = 'memory_too_long'
  fireEvent.click(screen.getByRole('button', { name: 'احفظ' }))
  await screen.findByText(/ما انحفظ شي/)
  expect((notes as HTMLTextAreaElement).value).toBe('ملاحظة')
  expect(screen.queryByText('انحفظت.')).toBeNull()
})

test('what the old memory fields held moves into the one box', async () => {
  const { App } = await import('../src/App')
  fake.profile = { name: 'سارة', major: 'علوم حاسب', notes: 'أحب الأمثلة' }
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  const box = (await screen.findByRole('textbox', { name: memoryBox })) as HTMLTextAreaElement
  expect(box.value).toBe('اسمي: سارة\nالتخصص: علوم حاسب\nأحب الأمثلة')
  fireEvent.click(screen.getByRole('button', { name: 'احفظ' }))
  await screen.findByText('انحفظت.')
  const saved = fake.calls.find(([method]) => method === 'save_memory')
  expect(saved?.[1]).toEqual({ name: '', university: '', major: '', language: '', notes: box.value, enabled: true })
})

test('the user signs in with a code, allows a repository, and adds a public one', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'الإضافات' }))
  fireEvent.click(await screen.findByRole('button', { name: 'سجل دخول GitHub' }))
  await screen.findByText('ABCD-1234')
  fireEvent.click(screen.getByRole('button', { name: 'انسخ الرمز وافتح الصفحة' }))
  expect(fake.links).toEqual(['https://github.com/login/device'])

  // GitHub says yes while the user is there, and the screen notices by itself.
  fake.plugin.sign_in = { state: 'signed_in', account: 'me', code: null, url: null, error: null }
  fake.plugin.sources = [{ id: 'me/shop', private: true, allowed: false, added: false }]
  const shop = await screen.findByRole('switch', { name: /me\/shop/ }, { timeout: 4000 })
  expect((shop as HTMLInputElement).checked).toBe(false)
  fireEvent.click(shop)
  await screen.findByText('لخص لي مشروع shop')
  expect(fake.calls).toContainEqual(['plugin_action', { plugin_id: 'github', action: 'allow', source: 'me/shop' }])

  // What the user chose on GitHub shows up on coming back.
  fake.plugin.sources.push({ id: 'me/notes', private: true, allowed: false, added: false })
  act(() => void window.dispatchEvent(new Event('focus')))
  await screen.findByRole('switch', { name: /me\/notes/ })

  const box = screen.getByRole('textbox', { name: 'أضف مستودع عام' })
  fake.fail.plugin_action = 'plugin_not_found'
  fireEvent.change(box, { target: { value: 'them/open' } })
  fireEvent.submit(box)
  await screen.findByText(/يا الاسم غلط/)
  expect((box as HTMLInputElement).value).toBe('them/open')
})

test('without a sign-in, public repositories still work', async () => {
  fake.plugin.sign_in.state = 'unavailable'
  fake.plugin.sources = [{ id: 'them/open', private: false, allowed: true, added: true }]
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  fireEvent.click(screen.getByRole('button', { name: 'الإضافات' }))
  fireEvent.click(await screen.findByRole('button', { name: 'شيل them/open' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['plugin_action', { plugin_id: 'github', action: 'remove', source: 'them/open' }]))
  expect(screen.queryByRole('button', { name: /سجل دخول/ })).toBeNull()
})

const online = (changes: Partial<OfferedModel> = {}): OfferedModel => ({
  id: 'maker-nova-1', name: 'Nova', maker: 'maker', about: 'maker/Nova-GGUF', license: 'MIT', license_url: 'https://y',
  size: 5e9, vision: false, fast: true, best: false, tested: false, done: 0, model_id: null, ...changes,
})

test('the internet is searched by itself, but only after the question about the device', async () => {
  fake.found = [online()]
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  await screen.findByText('تسمح لي أقرا مواصفات جهازك؟')
  expect(fake.calls.some(([method]) => method === 'search_models')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'اسمح' }))
  await screen.findByText('Nova')
  expect(screen.getByText(/ما جربناه/).textContent).toContain('maker')
  expect(fake.calls.filter(([method]) => method === 'search_models')).toEqual([['search_models', { text: '' }]])

  fake.found = []
  fireEvent.change(screen.getByLabelText('اسم المودل'), { target: { value: ' coder ' } })
  fireEvent.click(screen.getByRole('button', { name: 'ابحث' }))
  await screen.findByText('ما لقيت مودل بهذا الاسم يناسب جهازك.')
  expect(fake.calls.at(-1)).toEqual(['search_models', { text: 'coder' }])
})

test('a found model that is on its way shows once, with its progress', async () => {
  fake.offers.allowed = true
  fake.found = [online()]
  fake.offers.models.push(online({ done: 1e9 }))
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  await waitFor(() => expect(fake.calls.some(([method]) => method === 'search_models')).toBe(true))
  await waitFor(() => expect(screen.queryByText('أبحث في الإنترنت…')).toBeNull())
  expect(screen.getAllByText('Nova')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'كمل التنزيل' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['download_model', { model_id: 'maker-nova-1' }]))
})

test('without internet the tested models stay, and the search can be tried again', async () => {
  fake.offers.allowed = true
  fake.fail.search_models = 'no_connection'
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  await screen.findByText(/ما وصلت لموقع Hugging Face/)
  screen.getByText('Gemma')
  fake.fail = {}
  fake.found = [online()]
  fireEvent.click(screen.getByRole('button', { name: 'جرب مرة ثانية' }))
  await screen.findByText('Nova')
})

const drawer: MediaModel = {
  id: 'klein', kind: 'images', name: 'FLUX.2 klein', maker: 'BFL', about: 'يرسم', license: 'Apache 2.0', license_url: 'https://example.com',
  size: 5e9, vision: false, fast: false, best: true, tested: true, done: 0, model_id: null, used: false,
}

test('the drawing button leads to the models that draw, until one is here', async () => {
  fake.mediaModels = [drawer]
  const { App } = await import('../src/App')
  render(<App />)
  const button = await screen.findByRole('button', { name: 'ارسم صورة' })
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(button)
  await screen.findByRole('heading', { name: 'الرسم' })
  await screen.findByText(/الصورة ممكن تاخذ دقايق/)
  const list = screen.getByText('FLUX.2 klein').closest('li')!
  fireEvent.click(within(list).getByRole('button', { name: 'نزله' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['download_media', { model_id: 'klein' }]))
})

test('a drawing request carries its shape, and needs words', async () => {
  fake.media = { images: 'FLUX.2 klein' }
  const { App } = await import('../src/App')
  render(<App />)
  await waitFor(() => expect(fake.calls).toContainEqual(['media_status', undefined]))
  await act(async () => {})
  fireEvent.click(screen.getByRole('button', { name: 'ارسم صورة' }))
  fireEvent.click(screen.getByLabelText('بالعرض'))
  act(() => fake.drop([{ path: '/w/cat.png', name: 'cat.png' }]))
  const send = screen.getByRole('button', { name: 'أرسل' }) as HTMLButtonElement
  expect(send.disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('رسالتك'), { target: { value: 'خلها سوداء' } })
  fireEvent.click(send)
  await waitFor(() => expect(fake.sent).toEqual([
    { conversationId: 'c1', message: 'خلها سوداء', attachments: ['/w/cat.png'], confirmed: [], mode: 'image:wide' },
  ]))
})

test('a media model is removed after a second press, and another can be chosen', async () => {
  const here = { ...drawer, done: 5e9, model_id: 'klein', used: true }
  fake.mediaModels = [here, { ...here, id: 'sdxs', name: 'SDXS', used: false, model_id: 'sdxs' }]
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'ارسم صورة' }))
  await screen.findByText('هذا اللي يرسم لك.')
  fireEvent.click(within(screen.getByText('SDXS').closest('li')!).getByRole('button', { name: 'استخدمه' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['choose_media', { model_id: 'sdxs' }]))
  await waitFor(() => expect((screen.getByRole('button', { name: 'احذف FLUX.2 klein' }) as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByRole('button', { name: 'احذف FLUX.2 klein' }))
  expect(fake.calls.some(([name]) => name === 'remove_media')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'احذفه من الجهاز' }))
  await waitFor(() => expect(fake.calls).toContainEqual(['remove_media', { model_id: 'klein' }]))
})

test('a conversation is deleted only after a second press', async () => {
  fake.chats = [
    { id: 'a', title: 'الأولى' },
    { id: 'b', title: 'الثانية' },
  ]
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'الأولى' }))
  await screen.findByText('كلام قديم')
  const deleted = () => fake.calls.filter(([method]) => method === 'delete_chat')

  fireEvent.click(screen.getByRole('button', { name: 'احذف محادثة الأولى' }))
  fireEvent.click(screen.getByRole('button', { name: 'لا' }))
  expect(deleted()).toEqual([])
  expect(screen.getByRole('button', { name: 'الأولى' })).toBeTruthy()

  // While it is being answered it stays, and the reason is shown.
  const press = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'احذف محادثة الأولى' }))
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'احذف' })))
  }
  fake.fail.delete_chat = 'chat_busy'
  await press()
  expect((await screen.findByRole('alert')).textContent).toContain('ترد عليك الحين')
  expect(screen.getByText('كلام قديم')).toBeTruthy()

  fake.fail = {}
  await press()
  expect(deleted().at(-1)).toEqual(['delete_chat', { conversation_id: 'a' }])
  await waitFor(() => expect(screen.queryByRole('button', { name: 'الأولى' })).toBeNull())
  expect(screen.queryByText('كلام قديم')).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByRole('button', { name: 'الثانية' })).toBeTruthy()
})

test('the terms of the programs inside are in the settings', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  fireEvent.click(screen.getByRole('button', { name: 'اعرض الرخص' }))
  const text = (await screen.findByLabelText('نص الرخص')).textContent!
  for (const name of ['Copyright (C) 2026 طلال الشهري', 'GNU GENERAL PUBLIC LICENSE', 'github.com/TAXZR/DarLLM', 'whisper.cpp', 'tesseract', 'llama.cpp', 'react ', 'tauri ', '@fontsource', 'Apache License']) expect(text).toContain(name)
})

test('a model that runs on the servers of Ollama says so', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await waitFor(() => expect(fake.calls.length).toBeGreaterThan(0))
  fireEvent.click(screen.getByRole('button', { name: 'المودلات' }))
  const far = (await screen.findByText('far:cloud')).closest('label')!
  expect(far.textContent).toContain('سحابي: كلامك يروح لسيرفرات Ollama')
  expect(far.textContent).not.toContain('GB')
})

test('nothing starts before the user agrees, who can read everything first, and is asked once', async () => {
  localStorage.setItem('terms.agreed', 'an older version')
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
  // Neither the engine nor the question to GitHub, also when the window comes back.
  await act(async () => {
    window.dispatchEvent(new Event('online'))
    document.dispatchEvent(new Event('visibilitychange'))
    await new Promise((resolve) => setTimeout(resolve, 20))
  })
  expect(fake.calls).toEqual([])
  fireEvent.click(screen.getByRole('button', { name: 'سياسة الخصوصية' }))
  expect(within(screen.getByRole('dialog')).getByText('إذا ربطت GitHub')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'سكر' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'موافق، ابدأ' }))
  await waitFor(() => {
    for (const first of ['start', 'update_check']) expect(fake.calls.map(([name]) => name)).toContain(first)
  })
  cleanup()
  render(<App />)
  expect(screen.queryByRole('button', { name: 'موافق، ابدأ' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  fireEvent.click(screen.getByRole('button', { name: 'شروط الاستخدام' }))
  expect(within(screen.getByRole('dialog')).getByText('بدون ضمان')).toBeTruthy()
})

test('old conversations show and open before the engine has answered', async () => {
  const { App } = await import('../src/App')
  fake.chats = [{ id: 'old', title: 'محادثة أمس' }]
  let answer = () => {}
  fake.wait.engine_status = new Promise((done) => (answer = done))
  render(<App />)
  expect(screen.queryByText('محادثاتك بتطلع هنا.')).toBeNull()
  fireEvent.click(await screen.findByTitle('محادثة أمس'))
  await screen.findByText('كلام قديم')
  await act(async () => answer())
  await waitFor(() => expect(document.querySelector('.model')?.textContent).toBe('m'))
})

test('web search is off, says what it sends before it is turned on, and is the same in the settings', async () => {
  fake.web = { enabled: false, has_key: false }
  localStorage.removeItem('web.known')
  cleanup()
  const { App } = await import('../src/App')
  await act(async () => void render(<App />))
  const globe = () => screen.getByRole('button', { name: 'البحث في النت' })
  expect(globe().getAttribute('aria-pressed')).toBe('false')
  fireEvent.click(globe())
  expect(screen.getByText(/ويرسلها لخدمة Tavily/)).toBeTruthy()
  expect(fake.web.enabled).toBe(false)
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'شغل البحث' })))
  expect(globe().getAttribute('aria-pressed')).toBe('true')
  // It was explained once, so the button now works at once.
  await act(async () => void fireEvent.click(globe()))
  await act(async () => void fireEvent.click(globe()))
  expect(fake.web.enabled).toBe(true)
  await act(async () => void fireEvent.click(screen.getByText('الإعدادات')))
  const choice = screen.getByRole('switch', { name: 'خل DarLLM يبحث إذا احتاج' }) as HTMLInputElement
  expect(choice.checked).toBe(true)
  fireEvent.change(screen.getByLabelText('مفتاح Tavily'), { target: { value: ' tvly-1 ' } })
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'احفظ المفتاح' })))
  expect(fake.calls.at(-1)).toEqual(['set_web_search', { key: 'tvly-1' }])
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'احذف المفتاح' })))
  expect(fake.web).toEqual({ enabled: true, has_key: false })
})

test('the start screen suggests by the conversations, fills the box without losing what was typed, and can be turned off', async () => {
  fake.chats = [{ id: 'a', title: 'هلا', asked: ['ساعدني في java'] }]
  const { App } = await import('../src/App')
  render(<App />)
  const box = await screen.findByRole<HTMLTextAreaElement>('textbox', { name: /رسالت/ })
  const offers = () => within(screen.getByRole('list', { name: 'اقتراحات' })).getAllByRole('button')
  await screen.findByRole('list', { name: 'اقتراحات' })
  const [first, second] = offers().map((button) => button.textContent!)
  fireEvent.click(offers()[0]!)
  expect(box.value).toBe(first)
  fireEvent.click(offers()[1]!)
  expect(box.value).toBe(second)
  fireEvent.change(box, { target: { value: 'كلامي' } })
  fireEvent.click(offers()[0]!)
  expect(box.value).toBe(`كلامي\n${first}`)
  expect(fake.sent).toEqual([])

  // Another new chat brings others.
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: /محادثة جديدة/ })))
  expect(offers()[0]!.textContent).not.toBe(first)

  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  fireEvent.click(await screen.findByRole('switch', { name: 'اقترح علي أشياء أسأل عنها' }))
  expect(screen.queryByRole('list', { name: 'اقتراحات' })).toBeNull()
  expect(localStorage.getItem('suggestions.off')).toBe('1')
  localStorage.clear()
})

const placed = (now: Partial<Placement>): Placement => ({ state: 'card', reason: null, card: 'RX 9070 XT', card_bytes: 8e9, ram_bytes: 0, spilled_bytes: 0, held_bytes: 0, pictures_on_card: false, ...now })

test('the models screen says how much of the model is on the graphics card', async () => {
  fake.placement = placed({ state: 'split', reason: 'no_room', card_bytes: 8e9, ram_bytes: 12e9 })
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: '40% على كرت الشاشة' }))
  const said = (await screen.findByText(/شغال الحين على الاثنين/)).textContent
  expect(said).toMatch(/8\.0 GB على كرت الشاشة RX 9070 XT، و12\.0 GB على الرام.*فالرد أبطأ/)
  expect(screen.getByRole('img', { name: /40% على كرت الشاشة/ })).toBeTruthy()
})

test('a full card whose memory Windows moved to the RAM is not called all on the card', async () => {
  fake.placement = placed({ spilled_bytes: 2.5e9 })
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'على الكرت والرام' }))
  expect((await screen.findByText(/نقل ويندوز/)).textContent).toContain('2.5 GB')
  expect(screen.queryByText(/كله على كرت الشاشة/)).toBeNull()
  expect(screen.getByRole('button', { name: 'جرب الكرت من جديد' })).toBeTruthy()
})

test('a slow answer says where the model is before its first word', async () => {
  let answered = () => {}
  const { core } = await import('../src/core')
  vi.spyOn(core, 'stream').mockImplementationOnce(() => new Promise<void>((done) => (answered = done)))
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  const box = screen.getByRole('textbox', { name: /رسالت/ })
  fireEvent.change(box, { target: { value: 'هلا' } })
  fireEvent.keyDown(box, { key: 'Enter' })
  await screen.findByRole('button', { name: 'وقف الرد' })
  fake.placement = placed({ state: 'cpu', reason: 'failed', card_bytes: 0, ram_bytes: 8e9 })
  await screen.findByRole('button', { name: 'على المعالج' }, { timeout: 4000 })
  await act(async () => answered())
})

test('nothing is said about the card before the model is loaded', async () => {
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText('m')
  await waitFor(() => expect(fake.calls.map(([method]) => method)).toContain('engine_placement'))
  expect(screen.queryByText(/كرت الشاشة|على المعالج/)).toBeNull()
})

test('a model that fell back to the processor is told, and the card can be tried again', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
  fake.placement = placed({ state: 'cpu', reason: 'failed', card_bytes: 0, ram_bytes: 8e9 })
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText(/ما اشتغل المودل على كرت الشاشة/)
  expect(screen.getByRole('button', { name: 'على المعالج' })).toBeTruthy()
  fake.fail.retry_card = 'model_busy'
  fireEvent.click(screen.getByRole('button', { name: 'جرب الكرت من جديد' }))
  await screen.findByText(/المودل مشغول الحين/)
  fake.fail = {}
  fireEvent.click(screen.getByRole('button', { name: 'جرب الكرت من جديد' }))
  await waitFor(() => expect(screen.queryByText(/ما اشتغل المودل على كرت الشاشة/)).toBeNull())
  expect(screen.queryByRole('button', { name: 'على المعالج' })).toBeNull()
})

test('the note about the card can be closed, and a computer without a card gets none', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
  fake.placement = placed({ state: 'cpu', reason: 'no_room', card_bytes: 0, ram_bytes: 8e9 })
  const { App } = await import('../src/App')
  const first = render(<App />)
  await screen.findByText(/ما فيها مكان للمودل/)
  fireEvent.click(screen.getByRole('button', { name: 'سكر تنبيه كرت الشاشة' }))
  await waitFor(() => expect(screen.queryByText(/ما فيها مكان للمودل/)).toBeNull())
  first.unmount()
  fake.placement = placed({ state: 'cpu', reason: 'no_card', card: null, card_bytes: 0, ram_bytes: 8e9 })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'على المعالج' }))
  await screen.findByText(/ما لقى كرت شاشة/)
  expect(screen.queryByRole('button', { name: 'جرب الكرت من جديد' })).toBeNull()
})

test('a model on the processor says what the engine still keeps on the card', async () => {
  fake.placement = placed({ state: 'cpu', reason: 'no_room', card_bytes: 0, ram_bytes: 8e9, held_bytes: 1.34e9, pictures_on_card: true })
  const { App } = await import('../src/App')
  const first = render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'على المعالج' }))
  expect((await screen.findByText(/لسا ماخذ/)).textContent).toMatch(/1\.3 GB من ذاكرة الكرت، عشان يشوف الصور ويقرا/)
  first.unmount()
  fake.placement = placed({ state: 'cpu', reason: 'no_room', card_bytes: 0, ram_bytes: 8e9, held_bytes: 3e8 })
  const second = render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'على المعالج' }))
  expect((await screen.findByText(/لسا ماخذ/)).textContent).toMatch(/300\.0 MB من ذاكرة الكرت، عشان يقرا/)
  second.unmount()
  fake.placement = placed({ state: 'cpu', reason: 'no_room', card_bytes: 0, ram_bytes: 8e9, held_bytes: 1e6 })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'على المعالج' }))
  await screen.findByText(/ما فيها مكان للمودل/)
  expect(screen.queryByText(/لسا ماخذ/)).toBeNull()
})

const heavy = (now: Partial<ModelWeight> = {}): ModelWeight => ({ model_id: 'm', state: 'too_big', memory: 19.9e9, room: 11.9e9, ...now })
const still = () => vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))

test('a model too big for the computer is told in the chat, once for each model', async () => {
  still()
  fake.weight = heavy()
  const { App } = await import('../src/App')
  const first = render(<App />)
  expect((await screen.findByText(/أكبر من جهازك/)).textContent).toMatch(/19\.9 GB، وجهازك يقدر يعطيه حوالي 11\.9 GB/)
  fireEvent.click(screen.getByRole('button', { name: 'اختر مودل أخف' }))
  await screen.findByRole('heading', { name: 'المودلات' })
  await waitFor(() => expect(screen.queryByText(/وجهازك يقدر يعطيه/)).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: /ارجع للمحادثة/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'سكر تنبيه المودل الثقيل' }))
  await waitFor(() => expect(screen.queryByText(/أكبر من جهازك/)).toBeNull())
  first.unmount()
  const again = render(<App />)
  await screen.findByText('m')
  await waitFor(() => expect(fake.calls.filter(([method]) => method === 'model_weight').length).toBeGreaterThan(2))
  expect(screen.queryByText(/أكبر من جهازك/)).toBeNull()
  again.unmount()
  fake.weight = heavy({ model_id: 'other', state: 'slow' })
  render(<App />)
  await screen.findByText(/الذاكرة تكفيه، بس الرد بيكون بطيء/)
})

test('a model that is all on the card is not called heavy, but one that Windows moved is', async () => {
  still()
  fake.weight = heavy()
  fake.placement = placed({})
  const { App } = await import('../src/App')
  const first = render(<App />)
  await screen.findByRole('button', { name: 'على كرت الشاشة' })
  await waitFor(() => expect(screen.queryByText(/أكبر من جهازك/)).toBeNull())
  first.unmount()
  fake.placement = placed({ spilled_bytes: 2.5e9 })
  render(<App />)
  await screen.findByText(/أكبر من جهازك/)
})

test('closing "I do not know your device" does not hide "too big for it"', async () => {
  still()
  fake.weight = heavy({ state: 'maybe', room: null })
  const { App } = await import('../src/App')
  const first = render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'سكر تنبيه المودل الثقيل' }))
  await waitFor(() => expect(screen.queryByText(/ما أدري عن جهازك/)).toBeNull())
  first.unmount()
  fake.weight = heavy()
  render(<App />)
  await screen.findByText(/أكبر من جهازك/)
})

test('without the specs the card has no name, and the sentence is still whole', async () => {
  fake.placement = placed({ card: null })
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'على كرت الشاشة' }))
  expect((await screen.findByText(/شغال الحين كله/)).textContent).toBe('المودل شغال الحين كله على كرت الشاشة.')
})

test('without the specs a heavy model offers to read them, and then says how it is', async () => {
  still()
  fake.weight = heavy({ state: 'maybe', room: null })
  const { App } = await import('../src/App')
  render(<App />)
  await screen.findByText(/ما أدري عن جهازك/)
  fake.weight = heavy({ state: 'fine' })
  fireEvent.click(screen.getByRole('button', { name: 'اسمح وتأكد' }))
  await waitFor(() => expect(screen.queryByText(/ما أدري عن جهازك/)).toBeNull())
  expect(fake.calls).toContainEqual(['allow_device_specs', { allowed: true }])
})

test('after an update what is new shows until it is closed, and stays in the settings', async () => {
  localStorage.setItem('terms.agreed', 'an older version')
  localStorage.removeItem('news.seen')
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'موافق، ابدأ' }))
  expect(within(await screen.findByRole('dialog', { name: 'وش الجديد' })).getByText('بلغ عن مشكلة')).toBeTruthy()
  cleanup()
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'تمام' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  cleanup()
  render(<App />)
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'الإعدادات' }))
  fireEvent.click(await screen.findByRole('button', { name: 'وش الجديد في نسختك' }))
  expect(screen.getByRole('dialog', { name: 'وش الجديد' })).toBeTruthy()
})

test('who starts with this version is not told what is new', async () => {
  localStorage.removeItem('terms.agreed')
  localStorage.removeItem('news.seen')
  const { App } = await import('../src/App')
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'موافق، ابدأ' }))
  await screen.findByRole('button', { name: 'الإعدادات' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the news are about this version', () => expect(NEWS_VERSION).toBe(version))
