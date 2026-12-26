import { expect, test } from 'vitest'
import { subjects, suggest, words } from '../src/suggestions'
import { greeting } from '../src/text'

const chat = (title: string, ...asked: string[]) => ({ title, asked })
const of = (offer: string) => Object.keys(subjects).find((name) => subjects[name]!.offers.includes(offer))
const about = (turn: number, ...chats: ReturnType<typeof chat>[]) => suggest(chats, turn).map(of)

test('nothing is suggested without conversations, or when they are about nothing known', () => {
  expect(suggest([], 0)).toEqual([])
  expect(suggest([chat('هلا', 'كيف الحال')], 0)).toEqual([])
  // Others may see the screen, so private matters never show on it.
  expect(suggest([chat('عندي صداع ووش علاج القلق'), chat('راتبي والديون'), chat('مشكلة مع زوجتي')], 0)).toEqual([])
})

test('the subjects come from the conversations, also from later messages', () => {
  expect(new Set(about(0, chat('هلا', 'اشرح لي الوراثة في جافا')))).toEqual(new Set(['java']))
  expect(about(0, chat('وش أحسن كرت شاشة'), chat('وصفات سريعة'))).toEqual(['hardware', 'cooking', 'hardware'])
  // The newest and the most frequent come first.
  expect(about(0, chat('طبخ'), chat('linux'), chat('ubuntu'), chat('docker'))[0]).toBe('linux')
})

test('a word counts however it is written, and only as a whole word', () => {
  expect([...words('والأَكوادُ')]).toContain('اكواد')
  expect([...words('للجامعة')]).toContain('جامعه')
  expect([...words('C++ وC#')]).toEqual(expect.arrayContaining(['c++', 'c#']))
  expect(suggest([chat('javanese'), chat('استكمال الاستمارة')], 0)).toEqual([])
})

test('three different offers each time, and over time all of them', () => {
  const chats = ['java', 'linux', 'رياضيات', 'سفر', 'طبخ', 'figma'].map((title) => chat(title))
  for (let count = 1; count <= chats.length; count++) {
    const seen = new Set<string>()
    for (let turn = 0; turn < 70; turn++) {
      const offers = suggest(chats.slice(0, count), turn)
      expect(new Set(offers).size).toBe(3)
      expect(offers).not.toEqual(suggest(chats.slice(0, count), turn + 1))
      offers.forEach((offer) => seen.add(offer))
    }
    expect(seen.size).toBe(Math.min(count, 5) * 7)
  }
})

test('every subject has seven offers and can be found by each of its words', () => {
  const all = Object.values(subjects).flatMap(({ offers }) => offers)
  expect(new Set(all).size).toBe(all.length)
  for (const [name, { words, offers }] of Object.entries(subjects)) {
    expect(offers, name).toHaveLength(7)
    for (const word of words.split(' ')) expect(about(0, chat(word.replace('*', ''))), word).toContain(name)
  }
})

test('the greeting follows the clock and changes each turn', () => {
  expect(greeting(6)).toContain('صباح')
  expect(greeting(19)).toContain('مساء')
  for (let hour = 0; hour < 24; hour++) {
    const said = [0, 1, 2, 3].map((turn) => greeting(hour, turn))
    expect(new Set(said).size).toBe(4)
    expect(said.join().includes('صباح')).toBe(hour >= 4 && hour < 12)
    expect(said.join().includes('الليلة')).toBe(hour < 4 || hour >= 17)
  }
})
