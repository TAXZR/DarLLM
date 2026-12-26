// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import { Markdown } from '../src/chat/Markdown'
import { layOut, readMap, type Box, type Measure } from '../src/chat/mapLayout'

afterEach(cleanup)

const source = `# CarRentalProject
- واجهة رئيسية
  - CarRentalProject.java
  - main method
- منطق الأعمال
  - Agency.java
  - إضافة سيارات
    - عن طريق المعرف
- **أنواع السيارات**
  - \`SUV\``
const measure: Measure = (text) => text.length * 9
const apart = (a: Box, b: Box) =>
  a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y

test('the list becomes a tree, without markdown signs', () => {
  const map = readMap(source)!
  expect(map.text).toBe('CarRentalProject')
  expect(map.children.map((part) => part.text)).toEqual(['واجهة رئيسية', 'منطق الأعمال', 'أنواع السيارات'])
  expect(map.children[1]!.children[1]!.children[0]!.text).toBe('عن طريق المعرف')
  expect(map.children[2]!.children[0]!.text).toBe('SUV')
})

test.each([
  ['headings as parts', '# درس\n## أول\n- أ\n- ب\n## ثاني\n- ج', ['أول', 'ثاني']],
  ['numbers and tabs', 'درس\n1. أول\n\t- أ\n2. ثاني', ['أول', 'ثاني']],
  ['no title', '- درس\n  - أول\n  - ثاني', ['أول', 'ثاني']],
])('other ways to write it work: %s', (_, text, parts) => {
  const map = readMap(text)!
  expect(map.text).toBe('درس')
  expect(map.children.map((part) => part.text)).toEqual(parts)
})

test('brackets of code stay beside their name in an Arabic line', () => {
  expect(readMap('# درس\n- الحساب عبر rentalCost()')!.children[0]!.text).toBe('الحساب عبر rentalCost()\u200e')
})

test('an empty or barely begun map does not fail', () => {
  expect(readMap('')).toBeNull()
  expect(readMap('# ')).toBeNull()
  expect(readMap('# درس')).toEqual({ text: 'درس', children: [] })
})

test.each([true, false])('no two boxes overlap, and all are inside (both sides: %s)', (both) => {
  const { boxes, links, width, height } = layOut(readMap(source)!, measure, both)
  expect(boxes).toHaveLength(10)
  expect(links).toHaveLength(9)
  for (const [i, box] of boxes.entries()) {
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    expect(box.y + box.height).toBeLessThanOrEqual(height)
    for (const other of boxes.slice(i + 1)) expect(apart(box, other)).toBe(true)
  }
})

test('an Arabic map opens to the left, an English one to the right', () => {
  const arabic = layOut(readMap('# درس\n- أول')!, measure, false).boxes
  const english = layOut(readMap('# Lesson\n- First')!, measure, false).boxes
  expect(arabic[1]!.x).toBeLessThan(arabic[0]!.x)
  expect(english[1]!.x).toBeGreaterThan(english[0]!.x)
})

test('a map in an answer is drawn, and other code stays code', () => {
  const { container } = render(<Markdown text={`تفضل:\n\n\`\`\`mindmap\n${source}\n\`\`\`\n\n\`\`\`java\nint a;\n\`\`\``} live={false} />)
  expect(screen.getByRole('img', { name: 'خريطة ذهنية: CarRentalProject' }).textContent).toContain('منطق الأعمال')
  expect(container.querySelectorAll('.code')).toHaveLength(1)
})
