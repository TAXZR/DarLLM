// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { Message } from '../src/chat/Message'
import type { ChatMessage } from '../src/chat/useChat'

afterEach(cleanup)
const show = (message: Partial<ChatMessage>, onAnswer = vi.fn()) => {
  render(<Message message={{ id: 1, role: 'assistant', text: '', status: 'done', ...message }} calm onAnswer={onAnswer} onView={vi.fn()} onSteps={vi.fn()} onSpeak={vi.fn()} />)
  return onAnswer
}

test('an approval shows what will run, with its real id and nothing hidden', () => {
  const answer = show({
    status: 'confirm',
    confirm: {
      capability_id: 'user:file_ingest',
      confirmation_id: 'abc',
      description: 'Deletes things',
      arguments: { path: 'a\u202Efdp.exe', count: 2 },
    },
  })
  const card = screen.getByRole('group', { name: 'طلب موافقة' })
  expect(card.textContent).toContain('user:file_ingest')
  expect(card.textContent).not.toContain('إضافة ملف')
  expect(card.textContent).toContain('Deletes things')
  expect(card.textContent).toContain('a[U+202E]fdp.exe')
  fireEvent.click(screen.getByRole('button', { name: 'موافق' }))
  expect(answer).toHaveBeenCalledWith(true)
})

test('an answer that ran out of room offers to go on', () => {
  show({ text: 'نص', cut: true })
  screen.getByText(/اكتب «كمل»/)
})

test('reading a scan shows how far it is, until the answer starts', () => {
  const progress = { stage: 'scan', done: 12, total: 80 }
  show({ status: 'thinking', progress })
  expect(screen.getByText('أقرأ الصفحات المصورة: 12 من 80')).toBeTruthy()
  cleanup()
  show({ status: 'streaming', text: 'الجواب', progress })
  expect(screen.queryByText(/أقرأ الصفحات/)).toBeNull()
})

test('an approval for something of our own speaks Arabic', () => {
  show({
    status: 'confirm',
    confirm: { capability_id: 'file:ingest', confirmation_id: 'a', description: 'Copy a file.', arguments: { path: 'C:/x.pdf', other: 1 } },
  })
  const card = screen.getByRole('group', { name: 'طلب موافقة' })
  expect(card.textContent).toContain('ينسخ الملف')
  expect(card.textContent).not.toContain('Copy a file')
  expect([...card.querySelectorAll('dt')].map((name) => name.textContent)).toEqual(['العملية', 'الملف', 'other'])
  expect(card.textContent).toContain('C:/x.pdf')
})

test('sources come from Core with their real site, after the answer', () => {
  const web = { state: 'found' as const, queries: ['تأسيس الجامعة'], single: false, sources: [{ url: 'https://www.ksu.edu.sa/ar', title: 'bank.com' }] }
  show({ status: 'streaming', text: 'سنة 1957', web })
  expect(screen.queryByRole('link')).toBeNull()
  cleanup()
  show({ text: 'سنة 1957', web })
  expect(screen.getByRole('link').textContent).toBe('ksu.edu.sabank.com')
  expect(screen.getByText(/كلمات البحث/).textContent).toContain('«تأسيس الجامعة»')
  cleanup()
  show({ text: 'سنة 1957', web: { ...web, single: true } })
  expect(screen.getByText(/موقع واحد بس/)).toBeTruthy()
  cleanup()
  show({ text: 'من عندي', web: { state: 'offline', queries: [], single: false, sources: [] } })
  expect(screen.getByText(/بدون بحث/)).toBeTruthy()
})

test('what is searched for is visible while it runs', () => {
  show({ status: 'thinking', progress: { stage: 'web', done: 1, total: 0, words: 'سعر الذهب' } })
  expect(screen.getByText('أبحث في النت: «سعر الذهب»')).toBeTruthy()
})
