// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { Markdown } from '../src/chat/Markdown'

afterEach(cleanup)

test.each([true, false])('maths is drawn, not shown as raw signs (live: %s)', (live) => {
  const { container } = render(<Markdown text={'الوصول $O(1)$ سريع'} live={live} />)
  expect(container.querySelector('.katex')).not.toBeNull()
  expect(container.querySelector('.katex .w')).toBeNull()
  expect(container.textContent).not.toContain('$')
})

test('an unfinished formula does not break the answer while it is written', () => {
  const { container } = render(<Markdown text={'الوصول $\\frac{1'} live />)
  expect(container.textContent).toContain('الوصول')
})

test('a table that does not fit a phone turns into cards that name each value, and one that fits stays a table', () => {
  const text = '| النوع | الوصول | الإضافة |\n|---|---|---|\n| ArrayList | سريع | بطيئة |'
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  const width = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(343)
  const wanted = vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(507)
  const { container, rerender } = render(<Markdown text={text} live />)
  expect(container.querySelector('.table.cards')).not.toBeNull()
  expect([...container.querySelectorAll('td')].map((td) => td.dataset.name)).toEqual(['النوع', 'الوصول', 'الإضافة'])
  wanted.mockReturnValue(343)
  rerender(<Markdown text={text + '\n| LinkedList | بطيء | سريعة |'} live />)
  expect(container.querySelector('.table.cards')).toBeNull()
  // A wide window has room to slide it.
  width.mockReturnValue(700)
  wanted.mockReturnValue(900)
  rerender(<Markdown text={text} live />)
  expect(container.querySelector('.table.cards')).toBeNull()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
