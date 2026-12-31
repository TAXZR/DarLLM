// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ComputerModel } from '../src/Computer'
import { CoreError, type ComputerLink, type ComputerStatus, type PhonesStatus } from '../src/core/client'
import { PhonesSettings } from '../src/Phones'
import pairing from './pairing_code.json'

const photo = vi.hoisted(() => ({ code: null as string | null }))
vi.mock('../src/readCode', () => ({ readCode: async () => photo.code }))

const phone = { id: 'p1', name: 'جوال طلال', paired: 1767000000, seen: 1767000000, answering: false }
let now: PhonesStatus
const phones = {
  status: vi.fn(async () => now),
  turn: vi.fn(async (on: boolean) => (now = { ...now, on, listening: on })),
  invite: vi.fn(async () => {
    now = { ...now, inviting: true }
    return { size: 2, squares: '1001', seconds: 300 }
  }),
  cancel: vi.fn(async () => void (now = { ...now, inviting: false })),
  stop: vi.fn(async () => void (now = { ...now, phones: now.phones.map((one) => ({ ...one, answering: false })) })),
  remove: vi.fn(async (id: string) => (now = { ...now, phones: now.phones.filter((one) => one.id !== id) })),
}
const click = (name: string) => act(async () => void fireEvent.click(screen.getByText(name)))

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
  now = { on: false, listening: false, computer: 'PC', inviting: false, phones: [] }
  vi.clearAllMocks()
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

test('it is off at first, and says what Windows will ask', async () => {
  await act(async () => void render(<PhonesSettings phones={phones} />))
  expect(screen.getByRole<HTMLInputElement>('switch').checked).toBe(false)
  expect(screen.getByText(/جدار الحماية/)).toBeTruthy()
  expect(screen.queryByText('اربط جوال')).toBeNull()
  expect(phones.turn).not.toHaveBeenCalled()
})

test('a code is shown until a phone used it', async () => {
  await act(async () => void render(<PhonesSettings phones={phones} />))
  await act(async () => void fireEvent.click(screen.getByRole('switch')))
  await click('اربط جوال')
  expect(screen.getByRole('img', { name: 'رمز الربط' }).querySelector('path')!.getAttribute('d')).toBe('M0 0h1v1h-1zM1 1h1v1h-1z')
  await act(async () => vi.advanceTimersByTimeAsync(1000))
  expect(screen.getByRole('img')).toBeTruthy()
  now = { ...now, inviting: false, phones: [phone] }
  await act(async () => vi.advanceTimersByTimeAsync(1000))
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getByText(/انربط جوالك/)).toBeTruthy()
  // Removing asks first.
  await click('الغ الربط')
  expect(phones.remove).not.toHaveBeenCalled()
  await click('الغ ربطه')
  expect(phones.remove).toHaveBeenCalledWith('p1')
  expect(screen.queryByText('جوال طلال')).toBeNull()
})

test('a code that is over is not shown, and leaving the screen ends it', async () => {
  now = { ...now, on: true, listening: true }
  const page = await act(async () => render(<PhonesSettings phones={phones} />))
  await click('اربط جوال')
  now = { ...now, inviting: false }
  await act(async () => vi.advanceTimersByTimeAsync(1000))
  expect(screen.getByText(/انتهى وقت الرمز/)).toBeTruthy()
  await click('اربط جوال')
  phones.cancel.mockClear()
  page.unmount()
  expect(phones.cancel).toHaveBeenCalledOnce()
})

test('a port that is taken is told, and the switch goes back', async () => {
  await act(async () => void render(<PhonesSettings phones={phones} />))
  phones.turn.mockRejectedValueOnce(new CoreError('phones_port', 'x'))
  await act(async () => void fireEvent.click(screen.getByRole('switch')))
  expect(screen.getByRole('alert').textContent).toContain('برنامج ثاني')
  expect(screen.getByRole<HTMLInputElement>('switch').checked).toBe(false)
})

test('phones are shown and can be removed while it is off', async () => {
  now = { ...now, on: true, phones: [phone] } // The port is taken.
  await act(async () => void render(<PhonesSettings phones={phones} />))
  await click('الغ الربط')
  await click('الغ ربطه')
  expect(phones.remove).toHaveBeenCalledWith('p1')
})

test('the answer that a phone gets can be stopped here', async () => {
  now = { ...now, on: true, listening: true, phones: [{ ...phone, answering: true }] }
  await act(async () => void render(<PhonesSettings phones={phones} />))
  await click('وقف الرد')
  expect(phones.stop).toHaveBeenCalledOnce()
  expect(screen.queryByText('وقف الرد')).toBeNull()
  expect(screen.getByText('جوال طلال')).toBeTruthy()
})

function link(first: ComputerStatus): ComputerLink & { [name: string]: ReturnType<typeof vi.fn> } {
  let status = first
  return {
    status: vi.fn(async () => status),
    name: vi.fn(async () => 'HOME-PC'),
    pair: vi.fn(async () => (status = { computer: { name: 'HOME-PC', model: 'Qwen' }, problem: null })),
    forget: vi.fn(async () => (status = { computer: null, problem: null })),
  }
}
const choose = () => act(async () => void fireEvent.change(document.querySelector('input[capture]')!, { target: { files: [new File(['x'], 'a.jpg')] } }))

test('the phone pairs with a photo of the code', async () => {
  const [computer, changed] = [link({ computer: null, problem: null }), vi.fn(async () => {})]
  await act(async () => void render(<ComputerModel link={computer} onChange={changed} />))
  expect(computer.status).toHaveBeenCalledTimes(1) // Nobody is called without a pairing.
  photo.code = null
  await choose()
  expect(screen.getByRole('alert').textContent).toContain('ما لقيت الرمز')
  photo.code = 'DARLLM:x'
  await choose()
  // Whoever made the code would read what is written, so the user says first whose computer it is.
  expect(computer.name).toHaveBeenCalledWith('DARLLM:x')
  expect(screen.getByRole('group', { name: 'تأكيد الربط' }).textContent).toContain('HOME-PC')
  await click('لا')
  expect(screen.queryByRole('group')).toBeNull()
  expect(computer.pair).not.toHaveBeenCalled()
  expect(changed).not.toHaveBeenCalled()
  await choose()
  await click('إيه، اربطه')
  expect(computer.pair).toHaveBeenCalledWith('DARLLM:x')
  expect(changed).toHaveBeenCalledOnce()
  expect(screen.getByText('HOME-PC')).toBeTruthy()
  await click('الغ الربط')
  expect(computer.forget).not.toHaveBeenCalled()
  await click('الغه')
  expect(screen.getByText('صور رمز الكمبيوتر')).toBeTruthy()
})

test('a computer that does not answer keeps its pairing, and the reason is told', async () => {
  const computer = link({ computer: { name: 'HOME-PC', model: 'Qwen' }, problem: { code: 'computer_away', message: 'x' } })
  await act(async () => void render(<ComputerModel link={computer} onChange={async () => {}} />))
  expect(computer.status).toHaveBeenLastCalledWith(true)
  expect(screen.getByRole('alert').textContent).toContain('ما وصلت لكمبيوترك')
  expect(screen.getByText('الغ الربط')).toBeTruthy()
})

test('the camera of a phone finds in the drawn code what the computer wrote', async () => {
  now = { ...now, on: true, listening: true }
  phones.invite.mockResolvedValueOnce(pairing.picture)
  await act(async () => void render(<PhonesSettings phones={phones} />))
  await click('اربط جوال')
  // What the page draws, as the dots of a photo: 4 light squares around it, and 5 dots for each square.
  const [size, dot] = [pairing.picture.size + 8, 5]
  const data = new Uint8ClampedArray((size * dot) ** 2 * 4).fill(255)
  for (const [, x, y, length] of screen.getByLabelText('رمز الربط').querySelector('path')!.getAttribute('d')!.matchAll(/M(\d+) (\d+)h(\d+)v1h-\3z/g)) {
    for (let down = 0; down < dot; down++) {
      const start = ((Number(y) + 4) * dot + down) * size * dot + (Number(x) + 4) * dot
      for (let at = start; at < start + Number(length) * dot; at++) data.fill(0, at * 4, at * 4 + 3)
    }
  }
  vi.stubGlobal('createImageBitmap', async () => ({ width: size * dot, height: size * dot, close: () => {} }))
  const pen = { drawImage: () => {}, getImageData: (_x: number, _y: number, width: number, height: number) => ({ data, width, height }) }
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(pen as any)
  const { readCode } = await vi.importActual<typeof import('../src/readCode')>('../src/readCode')
  expect(await readCode(new Blob())).toBe(pairing.text)
})
