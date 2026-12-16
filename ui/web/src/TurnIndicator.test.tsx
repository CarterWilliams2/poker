import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { nextToAct, pauseAfter } from './events.ts'
import { sockets, useFakeSockets } from './fakeSocket.ts'
import { PlayGame } from './Play.tsx'
import { YOU, type TableMessage } from './protocol.ts'
import Table from './Table.tsx'
import PLAYING from '../../fixtures/playing.json'

// Every recorded match, as the server sent it.
const SAMPLES = Object.values(
  import.meta.glob<TableMessage[]>('../../fixtures/*.json', { eager: true, import: 'default' }),
)
// The game recorded from your seat, and the first turn you get in it.
const GAME = PLAYING as TableMessage[]
const TURN = GAME.findIndex((message) => message.type === 'your_turn')
// The first message that a bot acts after.
const BOT_NEXT = GAME.findIndex((_, index) => {
  const next = GAME[index + 1]
  return next?.type === 'action' && next.name !== YOU
})

beforeEach(useFakeSockets)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function playing() {
  render(
    <PlayGame
      settings={{
        opponents: ['random', 'calling'],
        seat: 1,
        chips: 20,
        small_blind: 1,
        big_blind: 2,
        seed: 104,
      }}
    />,
  )
  sockets[0].connect()
}

const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms))
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const receive = (from: number, to: number) =>
  GAME.slice(from, to).forEach((message) => sockets[0].receive(message))
// Plays from the first message, which shows at once, until GAME[index] is on screen.
const playTo = (index: number) =>
  GAME.slice(0, index).forEach((message) => wait(pauseAfter(message)))

// The seats marked as the one to act, each with what its label says.
const marked = () =>
  screen
    .getAllByRole('region')
    .filter((region) => region.getAttribute('aria-current') === 'true')
    .map((region) => [region.getAttribute('aria-label'), region.querySelector('.turn')!.textContent])
const announced = () => screen.getByRole('status').textContent

test('in every recorded match, whoever is named can act and nobody is named between rounds', () => {
  for (const messages of SAMPLES) {
    messages.forEach((message, index) => {
      const name = nextToAct(messages, index)
      const next = messages[index + 1]
      if (name === null) {
        expect(next?.type).not.toBe('action')
        expect(next?.type).not.toBe('your_turn')
        return
      }
      const seat = message.table.seats.find((seat) => seat.name === name)!
      expect(seat.folded).toBe(false)
      expect(seat.chips).toBeGreaterThan(0)
    })
  }
})

test('nobody is named until the next message has arrived, unless it is your turn', () => {
  expect(nextToAct(GAME.slice(0, BOT_NEXT + 1), BOT_NEXT)).toBeNull()
  expect(nextToAct(GAME.slice(0, TURN + 1), TURN)).toBe(YOU)
})

test('the table marks only the seat to act, and no seat without one', () => {
  const { table } = GAME[BOT_NEXT]
  const bot = nextToAct(GAME, BOT_NEXT)!
  const { rerender } = render(<Table table={table} toAct={bot} />)
  expect(marked()).toEqual([[bot, 'To act']])
  rerender(<Table table={table} toAct={YOU} />)
  expect(marked()).toEqual([[YOU, 'Your turn']])
  rerender(<Table table={table} />)
  expect(marked()).toEqual([])
})

test('the mark follows the message on screen, not the ones waiting to be shown', () => {
  playing()
  const end = BOT_NEXT + 2
  receive(0, end + 1)
  for (let index = 0; index < end; index++) {
    // Your turn gives way at once here, since the move after it has already arrived.
    if (GAME[index].type === 'your_turn') continue
    const name = nextToAct(GAME, index)
    expect(marked()).toEqual(name ? [[name, name === YOU ? 'Your turn' : 'To act']] : [])
    wait(pauseAfter(GAME[index]))
  }
})

test("marking a bot doesn't show its cards or what it's about to do", () => {
  playing()
  receive(0, BOT_NEXT + 2)
  playTo(BOT_NEXT)
  const name = nextToAct(GAME, BOT_NEXT)!
  expect(marked()).toEqual([[name, 'To act']])
  const bot = screen.getByRole('region', { name })
  expect(bot.querySelectorAll('[aria-label="Face-down card"]')).toHaveLength(2)
  expect(bot.querySelectorAll('[aria-label*=" of "]')).toHaveLength(0)
  expect(bot.querySelector('.bubble')).toBeNull()
})

test('pausing holds the mark where it is and its dots still', () => {
  playing()
  receive(0, BOT_NEXT + 2)
  playTo(BOT_NEXT)
  const before = marked()
  expect(document.querySelector('.dots')!.className).toBe('dots')
  click('Pause')
  wait(60_000)
  expect(marked()).toEqual(before)
  expect(document.querySelector('.dots')!.className).toBe('dots paused')
})

test('your turn is marked and announced until you move, and again if the move is refused', () => {
  playing()
  receive(0, TURN + 1)
  playTo(TURN - 1)
  expect(announced()).toBe('')
  wait(pauseAfter(GAME[TURN - 1]))
  expect(marked()).toEqual([[YOU, 'Your turn']])
  expect(announced()).toBe('Your turn.')
  click('Fold')
  expect(marked()).toEqual([])
  expect(announced()).toBe('')
  sockets[0].receive({ type: 'error', message: 'Not now.' })
  expect(marked()).toEqual([[YOU, 'Your turn']])
  expect(announced()).toBe('Your turn.')
})

test("losing the server on your turn means it isn't your turn any more", () => {
  playing()
  receive(0, TURN + 1)
  playTo(TURN)
  expect(marked()).toEqual([[YOU, 'Your turn']])
  sockets[0].drop()
  expect(marked()).toEqual([])
  expect(announced()).toBe('')
})
