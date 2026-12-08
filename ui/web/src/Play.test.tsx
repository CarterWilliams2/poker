import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { pauseAfter } from './events.ts'
import { FakeSocket, sockets, useFakeSockets } from './fakeSocket.ts'
import Play, { PlayGame } from './Play.tsx'
import type { ActionMessage, PlaySettings, TableMessage, YourTurnMessage } from './protocol.ts'
import PLAYING from '../../fixtures/playing.json'

// A game recorded from the server, with a script making your moves, and the settings it was
// played with, from server/fixtures.py.
const GAME = PLAYING as TableMessage[]
const SETTINGS: PlaySettings = {
  opponents: ['random', 'calling'],
  seat: 1,
  chips: 20,
  small_blind: 1,
  big_blind: 2,
  seed: 104,
}
const TURNS = GAME.flatMap((message, index) => (message.type === 'your_turn' ? [index] : []))

beforeEach(useFakeSockets)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

// Opens the game and connects it to the server.
function playing() {
  const page = render(<PlayGame settings={SETTINGS} />)
  sockets[0].connect()
  return page
}

const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms))

// Sends the game's messages from `from` up to and including the next your_turn, the way the server
// does before it waits for your move, and plays them all. Returns where the next ones start.
function serveTurn(from: number) {
  const turn = TURNS.find((index) => index >= from)!
  for (const message of GAME.slice(from, turn + 1)) sockets[0].receive(message)
  for (const message of GAME.slice(from, turn)) wait(pauseAfter(message))
  return turn + 1
}

const status = () => screen.getByRole('heading', { name: 'Play' }).nextElementSibling!.textContent
const moves = () =>
  within(screen.getByRole('group', { name: 'Your move' }))
    .queryAllByRole('button')
    .map((button) => button.textContent)
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const sent = () => sockets[0].sent.slice(1).map((text) => JSON.parse(text))
const amountBox = () => screen.getByRole('spinbutton', { name: 'Amount' })

// Makes the move the script made at the turn whose message is at turn, through the page, the way
// you would: a raise has its total typed in first, unless all-in is the only one.
function answer(turn: number) {
  const { action, amount } = GAME[turn + 1] as ActionMessage
  const { legal } = GAME[turn] as YourTurnMessage
  if (action === 'raise' && legal.min_raise_to === legal.max_raise_to) {
    click(`All in ${amount}`)
  } else if (action === 'raise') {
    fireEvent.change(amountBox(), { target: { value: String(amount) } })
    click(moves().at(-1)!)
  } else {
    click(moves().find((name) => name!.toLowerCase().startsWith(action))!)
  }
}

// Plays the recorded game up to its turn at turn, answering each one before it as the script did.
function playUpTo(turn: number) {
  let next = 0
  for (const before of TURNS.filter((index) => index < turn)) {
    serveTurn(next)
    answer(before)
    next = before + 1
  }
  serveTurn(next)
}

const faceDown = (name: string) =>
  within(screen.getByRole('region', { name })).queryAllByRole('img', { name: 'Face-down card' })
    .length

test('asks this address for the game chosen, once connected', () => {
  render(<PlayGame settings={SETTINGS} />)
  expect(sockets[0].url).toBe(`ws://${location.host}/ws/play`)
  expect(sockets[0].sent).toEqual([])
  sockets[0].connect()
  expect(sockets[0].sent.map((text) => JSON.parse(text))).toEqual([{ type: 'start', ...SETTINGS }])
  expect(status()).toBe('Starting the game…')
})

test("shows the game's seed once it starts, to play it again", () => {
  playing()
  expect(screen.queryByText(/^Seed/)).toBeNull()
  sockets[0].receive(GAME[0])
  expect(screen.getByText('Seed 104')).toBeTruthy()
})

test('the page asks for your game first, then plays the one chosen', async () => {
  const bots = ['random', 'calling', 'tuned'].map((name) => ({ name, description: `${name}.` }))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => bots }))
  render(<Play />)
  await act(async () => {})
  expect(sockets).toEqual([])
  fireEvent.change(screen.getByRole('combobox', { name: 'Your seat' }), { target: { value: '3' } })
  click('Start the game')
  expect(screen.queryByRole('form', { name: 'Your game' })).toBeNull()
  sockets[0].connect()
  expect(JSON.parse(sockets[0].sent[0])).toEqual({
    type: 'start',
    opponents: ['tuned', 'calling', 'random'],
    seat: 3,
    chips: 100,
    small_blind: 1,
    big_blind: 2,
  })
})

test('offers your moves only once the moves before yours have played back', () => {
  playing()
  const next = serveTurn(0)
  answer(TURNS[0])
  // After your move, the server sends everything up to your next turn at once.
  const turn = TURNS[1]
  for (const message of GAME.slice(next, turn + 1)) sockets[0].receive(message)
  for (const message of GAME.slice(next, turn)) {
    expect(moves()).toEqual([])
    expect(status()).toBe('Hand 1')
    wait(pauseAfter(message))
  }
  expect(moves()).toEqual(['Fold', 'Check', 'Bet 2'])
  expect(status()).toBe('Hand 1: your turn')
})

test('the first turn offers fold, call with what it costs, and a raise', () => {
  playing()
  serveTurn(0)
  expect(moves()).toEqual(['Fold', 'Call 2', 'Raise to 4'])
  expect(status()).toBe('Hand 1: your turn')
})

test('making a move sends it and takes the buttons away until your next turn', () => {
  playing()
  const next = serveTurn(0)
  click('Raise to 4')
  expect(sent()).toEqual([{ type: 'act', action: 'raise', amount: 4 }])
  expect(moves()).toEqual([])
  // Your move shows as soon as it comes back.
  sockets[0].receive(GAME[next])
  expect(
    within(screen.getByRole('region', { name: 'You' })).getByTitle('Last action').textContent,
  ).toBe('Raises to 4')
  for (const message of GAME.slice(next + 1, TURNS[1] + 1)) sockets[0].receive(message)
  for (const message of GAME.slice(next, TURNS[1])) wait(pauseAfter(message))
  expect(moves()).toEqual(['Fold', 'Check', 'Bet 2'])
})

test('with nothing to call, it offers a check and a bet instead', () => {
  playing()
  playUpTo(TURNS[1])
  expect(moves()).toEqual(['Fold', 'Check', 'Bet 2'])
  click('Check')
  expect(sent().at(-1)).toEqual({ type: 'act', action: 'check' })
})

test('plays the whole recorded game through the page, sending the moves the script made', () => {
  playing()
  let next = 0
  for (const turn of TURNS) {
    serveTurn(next)
    answer(turn)
    const { action, amount } = GAME[turn + 1] as ActionMessage
    expect(sent().at(-1)).toEqual(
      action === 'raise' ? { type: 'act', action, amount } : { type: 'act', action },
    )
    next = turn + 1
  }
  expect(sent()).toHaveLength(TURNS.length)
})

test('says when calling puts you all-in, and folding sends a fold', () => {
  playing()
  playUpTo(TURNS.at(-1)!)
  const last = GAME[TURNS.at(-1)!] as YourTurnMessage
  expect(last.legal.to_call).toBe(last.table.seats[0].chips)
  expect(last.legal.min_raise_to).toBeNull()
  expect(moves()).toEqual(['Fold', `Call ${last.legal.to_call}, all in`])
  click('Fold')
  expect(sent().at(-1)).toEqual({ type: 'act', action: 'fold' })
})

test('when you are too short for a full raise, all-in is the only raise', () => {
  playing()
  const turn = TURNS.find((index) => {
    const { legal } = GAME[index] as YourTurnMessage
    return legal.min_raise_to !== null && legal.min_raise_to === legal.max_raise_to
  })!
  playUpTo(turn)
  const { legal } = GAME[turn] as YourTurnMessage
  expect(moves().at(-1)).toBe(`All in ${legal.max_raise_to}`)
  expect(screen.queryByRole('slider')).toBeNull()
  expect(screen.queryByRole('spinbutton')).toBeNull()
  click(`All in ${legal.max_raise_to}`)
  expect(sent().at(-1)).toEqual({ type: 'act', action: 'raise', amount: legal.max_raise_to })
})

test('each turn starts the raise at its own smallest total', () => {
  playing()
  serveTurn(0)
  fireEvent.change(amountBox(), { target: { value: '9' } })
  expect(moves().at(-1)).toBe('Raise to 9')
  // Raising by the recorded amount again, the next turn's box starts from that turn's least.
  answer(TURNS[0])
  serveTurn(TURNS[0] + 1)
  expect((amountBox() as HTMLInputElement).value).toBe('2')
})

test("the bots' cards are face down until the showdown turns them over", () => {
  playing()
  sockets[0].receive(GAME[0])
  sockets[0].receive(GAME[1])
  wait(pauseAfter(GAME[0]))
  expect(faceDown('Random 2')).toBe(2)
  expect(faceDown('Calling 3')).toBe(2)
  expect(faceDown('You')).toBe(0)
  expect(
    within(screen.getByRole('region', { name: 'You' })).getAllByRole('img', { name: / of / }),
  ).toHaveLength(2)

  const showdown = GAME.findIndex((message) => message.type === 'showdown')
  for (const message of GAME.slice(2, showdown + 1)) sockets[0].receive(message)
  for (const _ of GAME.slice(1, showdown))
    fireEvent.click(screen.getByRole('button', { name: 'Step' }))
  expect(faceDown('Random 2')).toBe(0)
  expect(faceDown('Calling 3')).toBe(0)
})

test('a move the server turns down gives the buttons back, with why', () => {
  playing()
  const next = serveTurn(0)
  fireEvent.change(amountBox(), { target: { value: '7' } })
  click('Raise to 7')
  sockets[0].receive({ type: 'error', message: 'you can raise to 8 to 20, not 7' })
  expect(screen.getByRole('alert').textContent).toBe(
    'The server turned that move down: you can raise to 8 to 20, not 7',
  )
  // The amount you picked is still there to change.
  expect(moves()).toEqual(['Fold', 'Call 2', 'Raise to 7'])
  click('Raise to 7')
  sockets[0].receive({ type: 'error', message: 'you can raise to 8 to 20, not 7' })
  expect(moves()).toEqual(['Fold', 'Call 2', 'Raise to 7'])
  click('Call 2')
  expect(moves()).toEqual([])
  expect(screen.queryByRole('alert')).toBeNull()
  sockets[0].receive(GAME[next])
  expect(screen.queryByRole('alert')).toBeNull()
  expect(sent()).toHaveLength(3)
})

test('says where you finished when the game is over', () => {
  playing()
  for (const message of GAME) sockets[0].receive(message)
  for (const _ of GAME) fireEvent.click(screen.getByRole('button', { name: 'Step' }))
  expect(status()).toBe('You finished 2nd after 8 hands')
  expect(moves()).toEqual([])
  expect(screen.getByText('Reload the page to set up another game.')).toBeTruthy()
})

test('says when you won, and in one hand', () => {
  playing()
  const over = GAME.at(-1)!
  sockets[0].receive({
    ...over,
    hands_played: 1,
    standings: [{ name: 'You', chips: 30, place: 1 }],
  })
  expect(status()).toBe('You won after 1 hand')
})

test('the hand log says what you did in your own words', () => {
  playing()
  const next = serveTurn(0)
  click('Raise to 4')
  sockets[0].receive(GAME[next])
  const log = screen.getByRole('complementary', { name: 'Hand log' })
  expect(within(log).getAllByRole('listitem').at(-1)!.textContent).toBe('You raise to 47')
})

test('a start the server turns down is shown, with nothing to play', () => {
  playing()
  sockets[0].receive({ type: 'error', message: 'opponents: List should have at least 1 item' })
  expect(screen.getByRole('alert').textContent).toBe('opponents: List should have at least 1 item')
  expect(screen.queryByRole('region', { name: 'Table' })).toBeNull()
})

test('a connection lost on your turn says so and takes the buttons away', () => {
  playing()
  serveTurn(0)
  sockets[0].drop()
  expect(screen.getByRole('alert').textContent).toContain('python ui/play.py')
  expect(moves()).toEqual([])
})

test('leaving the page closes the connection, which ends the game', () => {
  const { unmount } = playing()
  serveTurn(0)
  unmount()
  expect(sockets[0].readyState).toBe(FakeSocket.CLOSED)
  expect(sockets[0].onmessage).toBeNull()
})

test('under StrictMode only one game is played, and moves go to it', () => {
  render(
    <StrictMode>
      <PlayGame settings={SETTINGS} />
    </StrictMode>,
  )
  for (const socket of sockets) socket.connect()
  expect(sockets[0].readyState).toBe(FakeSocket.CLOSED)
  for (const message of GAME.slice(0, TURNS[0] + 1)) sockets[1].receive(message)
  for (const message of GAME.slice(0, TURNS[0])) wait(pauseAfter(message))
  click('Call 2')
  expect(sockets[1].sent.slice(1)).toEqual(['{"type":"act","action":"call"}'])
  expect(JSON.parse(sockets[1].sent[0])).toEqual({ type: 'start', ...SETTINGS })
  expect(sockets[0].sent).toEqual([])
})

test('a bot that wins with everyone else folded never turns its cards over, even when paid', () => {
  playing()
  for (const message of GAME) sockets[0].receive(message)
  const step = () => fireEvent.click(screen.getByRole('button', { name: 'Step' }))
  // Hand 6: you fold, and Random 2 gets back what you didn't call, then wins the blinds.
  const returned = GAME.findIndex(
    (message) => message.type === 'returned' && message.name === 'Random 2' && message.amount === 1,
  )
  expect(GAME[returned + 1].type).toBe('pot')
  for (let at = 0; at < returned; at++) step()
  const caption = () => document.querySelector('.payout')!.textContent
  expect(caption()).toBe('Random 2 gets back 1 that nobody called')
  expect(faceDown('Random 2')).toBe(2)
  step()
  expect(caption()).toBe('Random 2 wins 2')
  expect(faceDown('Random 2')).toBe(2)
  expect(document.querySelectorAll('.card.best, .card.dim')).toHaveLength(0)
})

test('when you win at a showdown, your cards that played are picked out', () => {
  playing()
  for (const message of GAME) sockets[0].receive(message)
  const won = GAME.findIndex(
    (message) =>
      message.type === 'pot' &&
      message.winners.includes('You') &&
      message.table.street === 'showdown',
  )
  for (let at = 0; at < won; at++) fireEvent.click(screen.getByRole('button', { name: 'Step' }))
  const you = screen.getByRole('region', { name: 'You' })
  expect(you.className).toBe('seat winning')
  expect(within(you).getByTitle('Hand').className).toBe('bubble latest')
  expect(document.querySelector('.payout')!.textContent).toMatch(/^You win \d+/)
  expect(you.querySelectorAll('.card.best').length).toBeGreaterThan(0)
})
