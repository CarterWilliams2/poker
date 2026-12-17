import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { parseCard, SUITS } from './cards.ts'
import { pauseAfter } from './events.ts'
import { sockets, useFakeSockets } from './fakeSocket.ts'
import HandHistory, { lastFinished, pastHands } from './HandHistory.tsx'
import { handResult } from './log.ts'
import Play from './Play.tsx'
import { YOU, type TableMessage } from './protocol.ts'
import PLAYING from '../../fixtures/playing.json'

// The game recorded from your seat.
const GAME = PLAYING as TableMessage[]
const OVER = GAME.length - 1
// The index of each hand's first message, and of its last, in order.
const STARTS = GAME.flatMap(({ type }, index) => (type === 'hand_start' ? [index] : []))
const ENDS = [...STARTS.slice(1), OVER].map((next) => next - 1)

beforeEach(useFakeSockets)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const numbers = (hands: { hand: number }[]) => hands.map(({ hand }) => hand)
// 1 to count, newest first.
const newestFirst = (count: number) => Array.from({ length: count }, (_, index) => count - index)
const short = (cards: string[]) =>
  cards.map(parseCard).map(({ rank, suit }) => rank + SUITS[suit].symbol).join('')

// What the list says, a row for each hand and a string for each cell.
const rows = () =>
  [...document.querySelectorAll('.hand-history tbody tr')].map((row) =>
    [...row.children].map((cell) => cell.textContent),
  )
const listed = () => rows().map(([hand]) => Number(hand))
const count = () => document.querySelector('.history-count')!.textContent

test('a hand only counts once the next one or the end of the game has shown', () => {
  expect(STARTS.length).toBeGreaterThan(2)
  GAME.forEach((_, shown) => {
    const over = shown === OVER ? STARTS.length : STARTS.filter((start) => start <= shown).length - 1
    const hands = pastHands(GAME, lastFinished(GAME, shown, false))
    expect(numbers(hands)).toEqual(newestFirst(Math.max(0, over)))
  })
})

test('a hand counts while playing has stopped to show its result', () => {
  ENDS.forEach((end, index) => {
    expect(numbers(pastHands(GAME, lastFinished(GAME, end, true)))).toEqual(newestFirst(index + 1))
  })
})

test('messages that have arrived but not shown make no difference', () => {
  GAME.forEach((_, shown) => {
    const all = pastHands(GAME, lastFinished(GAME, shown, false))
    const soFar = GAME.slice(0, shown + 1)
    expect(all).toEqual(pastHands(soFar, lastFinished(soFar, shown, false)))
  })
})

test('each hand has your cards, the board it ended with and the result shown over the table', () => {
  const hands = pastHands(GAME, ENDS.at(-1)!).reverse()
  hands.forEach((hand, index) => {
    const dealt = GAME[STARTS[index]].table.seats.find((seat) => seat.name === YOU)!.cards!
    expect(dealt).toHaveLength(2)
    expect(hand).toEqual({
      ...handResult(GAME, ENDS[index]),
      cards: dealt,
      board: GAME[ENDS[index]].table.board,
    })
  })
})

test('each row shows a hand, with its cards named for screen readers', () => {
  render(<HandHistory messages={GAME} shown={OVER} held={false} />)
  const hands = pastHands(GAME, ENDS.at(-1)!)
  expect(rows()).toEqual(
    hands.map(({ hand, cards, board, lines, you }) => [
      String(hand),
      short(cards),
      short(board) || 'No flop',
      lines.join(''),
      you!.net > 0 ? `+${you!.net}` : you!.net < 0 ? `−${-you!.net}` : '0',
    ]),
  )
  const cards = document.querySelectorAll('.hand-history [role="img"]')
  expect(cards).toHaveLength(hands.flatMap(({ cards, board }) => [...cards, ...board]).length)
  for (const card of cards) expect(card.getAttribute('aria-label')).toMatch(/ of /)
  expect(count()).toBe(`${hands.length} hands`)
})

test('it starts folded away, and says so when no hand is over', () => {
  render(<HandHistory messages={GAME} shown={STARTS[0]} held={false} />)
  expect(document.querySelector('details')!.open).toBe(false)
  expect(count()).toBe('0 hands')
  expect(screen.getByText("Hands show here once they're over.")).toBeTruthy()
  expect(rows()).toEqual([])
})

test('playing adds each hand with its result, and a rematch starts an empty list', async () => {
  const bots = ['random', 'calling'].map((name) => ({ name, description: `${name}.` }))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => bots }))
  render(<Play />)
  await act(async () => {})
  const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
  click('Start the game')
  sockets[0].connect()
  // The whole game arrives at once, well ahead of what's on screen.
  for (const message of GAME) sockets[0].receive(message)
  let finished = 0
  for (const message of GAME.slice(0, OVER)) {
    expect(listed()).toEqual(newestFirst(finished))
    act(() => vi.advanceTimersByTime(pauseAfter(message)))
    if (!screen.queryByRole('button', { name: 'Next hand' })) continue
    finished++
    expect(listed()).toEqual(newestFirst(finished))
    click('Next hand')
  }
  expect(listed()).toEqual(newestFirst(STARTS.length))

  click('Rematch')
  sockets[1].connect()
  sockets[1].receive(GAME[0])
  expect(listed()).toEqual([])
  expect(count()).toBe('0 hands')
})
