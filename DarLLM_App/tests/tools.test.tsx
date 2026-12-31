// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Attachment, EditStep } from '../src/core/client'
import { fileKind } from '../src/files'

const fake = vi.hoisted(() => ({ saved: [] as string[], answer: true as boolean | Error, opened: 0 }))
vi.mock('../src/core', async (original) => ({
  ...(await original<typeof import('../src/core')>()),
  core: {
    canOpen: true,
    canAttach: true,
    call: async () => ({ kind: 'image', image: 'data:image/png;base64,eA==' }),
    onDrop: () => () => {},
    pickAttachments: async () => (fake.opened++, [{ path: '/w/1/أ.pdf', name: 'أ.pdf' }]),
    discardAttachments: async () => {},
    saveAttachment: async (path: string) => {
      fake.saved.push(path)
      if (fake.answer instanceof Error) throw fake.answer
      return fake.answer
    },
  },
}))

const { Tools } = await import('../src/chat/Tools')
const { Composer } = await import('../src/chat/Composer')
const { Message } = await import('../src/chat/Message')

const file = (name: string): Attachment => ({ path: `/w/${name}`, name })
const button = (name: string | RegExp) => screen.getByRole('button', { name })
let ran: [EditStep[], string][] = []
const show = (files: Attachment[], onOrder = vi.fn()) => {
  render(<Tools files={files} busy={false} onOrder={onOrder} onRun={(steps, message) => ran.push([steps, message])} />)
  return onOrder
}

beforeEach(() => {
  ran = []
  Object.assign(fake, { saved: [], answer: true, opened: 0 })
})
afterEach(cleanup)

test('only the tools that fit the attached files are offered', () => {
  show([file('درس.MP4')])
  expect(screen.queryByRole('button', { name: 'قسم الملف' })).toBeNull()
  fireEvent.click(button('قص المقطع'))
  expect(button('نفذ')).toHaveProperty('disabled', true)
  fireEvent.change(screen.getByLabelText('إلى'), { target: { value: '1:30' } })
  fireEvent.click(button('نفذ'))
  expect(ran).toEqual([[[{ tool: 'video', start: undefined, end: '1:30' }], 'قص المقطع من البداية إلى 1:30']])
})

test('files without tools say what to attach', () => {
  show([file('notes.txt')])
  expect(screen.getByText(/أرفق PDF/)).toBeTruthy()
  expect(['a.pdf', 'a.HEIC', 'a.opus', 'a.docx', 'pdf.exe'].map(fileKind)).toEqual(['pdf', 'picture', 'recording', null, null])
})

test('the order of merged files can be changed', () => {
  const [first, second] = [file('أول.pdf'), file('ثاني.pdf')]
  const order = show([first!, second!])
  fireEvent.click(button('ادمج في PDF'))
  fireEvent.click(button('قدم ثاني.pdf'))
  expect(order).toHaveBeenCalledWith([second, first])
  fireEvent.click(button('نفذ'))
  expect(ran[0]).toEqual([[{ tool: 'merge' }], 'ادمج الملفات في PDF واحد'])
})

test('choices start with the first one, and an empty size is left out', () => {
  show([file('a.pdf')])
  fireEvent.click(button('صغر الحجم'))
  fireEvent.click(screen.getByLabelText('قوي'))
  fireEvent.click(button('نفذ'))
  expect(ran[0]![0]).toEqual([{ tool: 'compress', level: 'strong', size_mb: undefined }])
})

test('a part of a picture is marked with the mouse', async () => {
  show([file('a.png')])
  fireEvent.click(button('قص الصورة'))
  const area = (await screen.findByAltText('الصورة اللي تنقص')).parentElement!
  area.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 }) as DOMRect
  area.setPointerCapture = () => {}
  // jsdom has no pointer events with places.
  const point = (type: string, x: number, y: number) =>
    fireEvent(area, new MouseEvent(type, { bubbles: true, clientX: x, clientY: y }))
  point('pointerdown', 150, 80)
  point('pointermove', 50, 20)
  point('pointerup', 50, 20)
  fireEvent.click(button('نفذ'))
  expect(ran[0]![0]).toEqual([{ tool: 'picture', crop: [0.25, 0.2, 0.75, 0.8] }])
  fireEvent.click(screen.getByLabelText('مربع'))
  fireEvent.click(button('نفذ'))
  expect(ran[1]![0]).toEqual([{ tool: 'picture', crop: '1:1' }])
})

test('the button asks for a file first, and a refused order gives the files back', async () => {
  const sent = vi.fn(async (..._: unknown[]) => false)
  render(<Composer suggest={{ current: () => {} }} draft={{ current: '' }} busy={false} streaming={false} canDraw={false} onWeb={async () => {}} onSend={sent} onNeedDrawing={() => {}} onStop={() => {}} onView={() => {}} />)
  fireEvent.click(button('أدوات الملفات'))
  fireEvent.click(await screen.findByRole('button', { name: 'دور الصفحات' }))
  expect(fake.opened).toBe(1)
  fireEvent.click(button('نفذ'))
  expect(sent).toHaveBeenCalledWith('دور كل الصفحات يمين', [{ path: '/w/1/أ.pdf', name: 'أ.pdf' }], 'edit', [
    { tool: 'rotate_pages', turn: 90, pages: undefined },
  ])
  expect(await screen.findByRole('button', { name: 'أ.pdf' })).toBeTruthy()
})

test('a new file can be saved, and a save that was cancelled does not claim otherwise', async () => {
  fake.answer = false
  render(
    <Message
      message={{ id: 1, role: 'assistant', text: 'دمجت ملفين.', status: 'done', attachments: [file('كتاب - مدموج.pdf')] }}
      calm onAnswer={() => {}} onView={() => {}} onSteps={() => {}} onSpeak={() => {}} busy={false} onEditing={() => {}} onEdit={() => {}} onVersion={() => {}}
    />,
  )
  fireEvent.click(button('احفظه عندك'))
  await vi.waitFor(() => expect(fake.saved).toEqual(['/w/كتاب - مدموج.pdf']))
  expect(button('احفظه عندك')).toBeTruthy()
  fake.answer = true
  fireEvent.click(button('احفظه عندك'))
  expect(await screen.findByRole('button', { name: 'انحفظ' })).toBeTruthy()
})

test('pages and times that Core would refuse are explained before anything is sent', () => {
  show([file('a.pdf'), file('a.mp4')])
  const says = (tool: string, field: string, value: string) => {
    fireEvent.click(button(tool))
    fireEvent.change(screen.getByLabelText(new RegExp(`^${field}`)), { target: { value } })
    const refused = screen.queryByRole('alert') !== null
    expect(button('نفذ')).toHaveProperty('disabled', refused)
    return refused
  }
  const page = (value: string) => says('احذف صفحات', 'الصفحات', value)
  expect(['3', '1-3,5', '١-٣، ٥', '5-', '-2', 'last', '9-1', '1 , 2,', '1–3'].filter(page)).toEqual([])
  expect(['الأولى', '1 إلى 3', '1-2-3', 'abc', '1;2', '1 2', '1234567', '-', ','].filter((value) => !page(value))).toEqual([])
  const time = (value: string) => says('قص المقطع', 'إلى', value)
  expect(['90', '1:30', '0:01:30.5', '٠:٣٠'].filter(time)).toEqual([])
  expect(['دقيقة', '1.30.5', '1:2:3:4', '1-2'].filter((value) => !time(value))).toEqual([])
})

test('a part of a picture is marked with the keyboard too', async () => {
  show([file('a.png')])
  fireEvent.click(button('قص الصورة'))
  const area = (await screen.findByAltText('الصورة اللي تنقص')).parentElement!
  const press = (key: string, shiftKey = false) => fireEvent.keyDown(area, { key, shiftKey })
  press('ArrowRight') // The first press marks a part.
  press('ArrowLeft')
  press('ArrowUp', true)
  for (let i = 0; i < 10; i++) press('ArrowDown')
  fireEvent.click(button('نفذ'))
  expect(ran[0]![0]).toEqual([{ tool: 'picture', crop: [0.08, 0.22, 0.88, 1] }])
})

test('the tools for recordings say what they download first', () => {
  show([file('a.mp4')])
  fireEvent.click(button('شيل الصوت'))
  expect(screen.getByText(/39 MB/)).toBeTruthy()
  cleanup()
  show([file('a.pdf')])
  fireEvent.click(button('صغر الحجم'))
  expect(screen.queryByText(/39 MB/)).toBeNull()
})
