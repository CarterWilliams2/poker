import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { pauseAfter } from './events.ts'
import { FakeSocket, sockets, useFakeSockets } from './fakeSocket.ts'
import { handResult } from './log.ts'
import Play, { PlayGame, resultPause, wonBy, yourNet } from './Play.tsx'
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
// does before it waits for your move, and plays them all, choosing the next hand whenever a hand
// ends on the way. Returns where the next ones start.
function serveTurn(from: number) {
  const turn = TURNS.find((index) => index >= from)!
  for (const message of GAME.slice(from, turn + 1)) sockets[0].receive(message)
  for (const message of GAME.slice(from, turn)) {
    wait(pauseAfter(message))
    if (nextHandButton()) click('Next hand')
  }
  return turn + 1
}

const nextHandButton = () => screen.queryByRole('button', { name: 'Next hand' })
// The box over the table that says how the last hand went, as its lines of text.
const result = () => {
  const box = screen.queryByRole('region', { name: /^Hand \d+$/ })
  return box && [...box.querySelectorAll('h2, li, p')].map((line) => line.textContent)
}
// Each hand's last message, by hand number.
const ENDS = Object.fromEntries(
  GAME.flatMap((message, index) =>
    GAME[index + 1]?.type === 'hand_start' && message.table.hand > 0
      ? [[message.table.hand, index]]
      : [],
  ),
)

// Sends the whole game at once from `from`, as if every move had been made already, and plays it
// up to the end of the hand whose number is hand, where its last message has just shown.
function playToEndOf(hand: number, from = 0) {
  for (const message of GAME.slice(from)) sockets[0].receive(message)
  for (const message of GAME.slice(0, ENDS[hand])) {
    wait(pauseAfter(message))
    if (nextHandButton()) click('Next hand')
  }
}

// Starts the game and turns Auto-continue on, which it offers once the game has started.
function withAutoContinue() {
  sockets[0].receive(GAME[0])
  fireEvent.click(screen.getByRole('checkbox', { name: 'Auto-continue' }))
}

const status = () => screen.getByRole('heading', { name: 'Play' }).nextElementSibling!.textContent
// The buttons that make a move, leaving out the sizes, which only set a raise's amount.
const moves = () =>
  within(screen.getByRole('group', { name: 'Your move' }))
    .queryAllByRole('button')
    .filter((button) => !button.closest('[aria-label="Sizes"]'))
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

test('keys make your moves only on your turn, and only once', () => {
  playing()
  const press = (key: string) => fireEvent.keyDown(document.activeElement!, { key })
  sockets[0].receive(GAME[0])
  press('f')
  expect(sent()).toEqual([])
  wait(pauseAfter(GAME[0]))
  const next = serveTurn(1)
  press('r')
  expect(document.activeElement).toBe(screen.getByRole('slider'))
  expect(sent()).toEqual([])
  press('Enter')
  const { min_raise_to: amount } = (GAME[TURNS[0]] as YourTurnMessage).legal
  const raise = { type: 'act', action: 'raise', amount }
  expect(sent()).toEqual([raise])
  expect(document.activeElement).toBe(screen.getByRole('group', { name: 'Your move' }))
  // The turn is over, whatever is pressed before the next one.
  for (const key of ['Enter', 'f', 'c', 'x', 'r']) press(key)
  expect(sent()).toEqual([raise])
  serveTurn(next)
  press('f')
  expect(sent()).toEqual([raise, { type: 'act', action: 'fold' }])
})

test('keys stop working when the connection is lost on your turn', () => {
  playing()
  serveTurn(0)
  sockets[0].drop()
  fireEvent.keyDown(document.body, { key: 'f' })
  expect(sent()).toEqual([])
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

test("a size sets the amount, going by the game's big blind, and waits for you to raise", () => {
  render(<PlayGame settings={{ ...SETTINGS, big_blind: 4 }} />)
  sockets[0].connect()
  serveTurn(0)
  click('3× BB')
  expect((amountBox() as HTMLInputElement).value).toBe('12')
  expect(sent()).toEqual([])
  click('Raise to 12')
  expect(sent()).toEqual([{ type: 'act', action: 'raise', amount: 12 }])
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
  expect(screen.getByText('Reload the page to set up a different game.')).toBeTruthy()
})

const standings = () => screen.queryByRole('region', { name: 'Standings' })

// Opens the page, chooses the game in SETTINGS, and plays the whole recorded game to the end.
async function playedThrough() {
  const bots = ['random', 'calling'].map((name) => ({ name, description: `${name}.` }))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => bots }))
  render(<Play />)
  await act(async () => {})
  const seat = (number: number) => screen.getByRole('combobox', { name: `Seat ${number}` })
  fireEvent.change(seat(2), { target: { value: 'random' } })
  fireEvent.change(seat(3), { target: { value: 'calling' } })
  fireEvent.change(screen.getByRole('textbox', { name: 'Chips each' }), { target: { value: '20' } })
  fireEvent.change(screen.getByRole('textbox', { name: 'Seed' }), { target: { value: '104' } })
  click('Start the game')
  sockets[0].connect()
  expect(JSON.parse(sockets[0].sent[0])).toEqual({ type: 'start', ...SETTINGS })
  playToTheEnd()
}

// Sends the whole game at once and plays it to its end, choosing each next hand.
function playToTheEnd() {
  for (const message of GAME) sockets[0].receive(message)
  for (const message of GAME.slice(0, -1)) {
    wait(pauseAfter(message))
    if (nextHandButton()) click('Next hand')
  }
}

test('shows the standings over the table at the end of the game, and takes you there', () => {
  playing()
  for (const message of GAME) sockets[0].receive(message)
  for (const message of GAME.slice(0, -2)) {
    wait(pauseAfter(message))
    if (nextHandButton()) click('Next hand')
  }
  expect(standings()).toBeNull()
  wait(pauseAfter(GAME.at(-2)!))
  const box = standings()!
  expect(screen.getByRole('region', { name: 'Table' }).contains(box)).toBe(true)
  expect(document.activeElement).toBe(box)
  expect(within(box).getAllByRole('rowheader').map((cell) => cell.textContent)).toEqual([
    'Random 2',
    'You',
    'Calling 3',
  ])
})

test('the end of the game says your place, how many hands it lasted and the biggest pot', () => {
  playing()
  playToTheEnd()
  const box = standings()!
  // Each label with what it describes: every definition up to the next label.
  const figures = within(box)
    .getAllByRole('term')
    .map((term) => {
      const said = [term.textContent]
      let next = term.nextElementSibling
      for (; next?.tagName === 'DD'; next = next.nextElementSibling) said.push(next.textContent)
      return said
    })
  expect(figures).toEqual([
    ['Your place', '2nd'],
    ['Hands played', '8'],
    ['Biggest pot', '56', 'Hand 7, won by Random 2'],
  ])
  // They come before the places, so a screen reader reaches them first.
  const first = within(box).getAllByRole('term')[0]
  expect(first.compareDocumentPosition(within(box).getByRole('table'))).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  )
})

test('the biggest pot names up to two winners, and counts the rest', () => {
  expect(wonBy(['You'])).toBe('You')
  expect(wonBy(['Tuned 3', 'You'])).toBe('Tuned 3 and You')
  expect(wonBy(['Random 2', 'Random 3', 'Calling 6'])).toBe('Random 2 and 2 others')
})

test('your place is shared when you finish level with others', () => {
  playing()
  for (const message of GAME.slice(0, -1)) sockets[0].receive(message)
  sockets[0].receive({
    ...GAME.at(-1)!,
    standings: [
      { name: 'You', chips: 30, place: 1 },
      { name: 'Random 2', chips: 30, place: 2 },
      { name: 'Calling 3', chips: 0, place: 3 },
    ],
  })
  for (const message of GAME.slice(0, -1)) {
    wait(pauseAfter(message))
    if (nextHandButton()) click('Next hand')
  }
  const box = standings()!
  expect(within(box).getAllByRole('definition')[0].textContent).toBe('Tied for =1st')
})

test('a rematch plays the game you chose again, with a new seed', async () => {
  await playedThrough()
  click('Rematch')
  expect(sockets[0].readyState).toBe(FakeSocket.CLOSED)
  sockets[1].connect()
  const { seed, ...chosen } = SETTINGS
  expect(seed).toBe(104)
  expect(JSON.parse(sockets[1].sent[0])).toEqual({ type: 'start', ...chosen })
  expect(status()).toBe('Starting the game…')
  expect(standings()).toBeNull()
  // The standings you were on have gone, so once the table is up you're put on the row for your
  // moves.
  sockets[1].receive(GAME[0])
  expect(document.activeElement).toBe(screen.getByRole('group', { name: 'Your move' }))
})

test('a replay plays the game you chose again, with the seed it was played with', async () => {
  await playedThrough()
  click('Replay seed 104')
  sockets[1].connect()
  expect(JSON.parse(sockets[1].sent[0])).toEqual({ type: 'start', ...SETTINGS })
})

test("the first game doesn't take you to the row for your moves", () => {
  playing()
  sockets[0].receive(GAME[0])
  expect(document.activeElement).toBe(document.body)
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

test('your cards stay after you fold to the end of the hand, and the next hand has its own', () => {
  playing()
  for (const message of GAME) sockets[0].receive(message)
  const step = () => fireEvent.click(screen.getByRole('button', { name: 'Step' }))
  const you = () => screen.getByRole('region', { name: 'You' })
  const cards = () =>
    within(you())
      .queryAllByRole('img', { name: / of / })
      .map((card) => card.getAttribute('aria-label'))
  const marked = () => within(you()).queryAllByRole('group', { name: 'Folded cards' }).length
  const fold = GAME.findIndex(
    (message) => message.type === 'action' && message.name === 'You' && message.action === 'fold',
  )
  const nextHand = GAME.findIndex((message, at) => at > fold && message.type === 'hand_start')
  for (let at = 0; at < fold - 1; at++) step()
  const dealt = cards()
  expect(dealt).toHaveLength(2)
  expect(marked()).toBe(0)
  for (let at = fold; at < nextHand; at++) {
    step()
    expect(cards()).toEqual(dealt)
    expect(marked()).toBe(1)
  }
  step()
  expect(cards()).toHaveLength(2)
  expect(cards()).not.toEqual(dealt)
  expect(marked()).toBe(0)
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

test('after each hand, how it went shows over the table until you choose the next hand', () => {
  playing()
  playToEndOf(1)
  // The last pot is paid first, with time to see who won it.
  expect(document.querySelector('.payout')!.textContent).toBe('Calling 3 wins 21')
  expect(result()).toBeNull()
  wait(pauseAfter(GAME[ENDS[1]]))
  expect(result()).toEqual([
    'Hand 1',
    'Calling 3 wins 21 with a Full House',
    'Down 10 this hand: you have 10 chips.',
  ])
  // However long you take, the next hand waits for you.
  wait(60_000)
  expect(status()).toBe('Hand 1')
  const log = screen.getByRole('complementary', { name: 'Hand log' })
  expect(within(log).getByRole('heading', { level: 2 }).textContent).toBe('Hand 1')
  click('Next hand')
  expect(status()).toBe('Hand 2')
  expect(result()).toBeNull()
  expect(nextHandButton()).toBeNull()
})

test('the result lists every bet back, pot and player out, and says what you won', () => {
  playing()
  playToEndOf(4)
  wait(pauseAfter(GAME[ENDS[4]]))
  expect(result()).toEqual([
    'Hand 4',
    'Random 2 gets back 10 that nobody called',
    'You win 30 from the main pot with a Pair',
    'You win 2 from side pot 1 with a Pair',
    'Calling 3 is out, in 3rd place',
    'Up 21 this hand: you have 32 chips.',
  ])
})

test('says what a hand did to your chips, up, down or even', () => {
  expect(yourNet({ chips: 32, net: 21 })).toBe('Up 21 this hand: you have 32 chips.')
  expect(yourNet({ chips: 10, net: -10 })).toBe('Down 10 this hand: you have 10 chips.')
  expect(yourNet({ chips: 20, net: 0 })).toBe('Even this hand: you have 20 chips.')
  expect(yourNet({ chips: 1, net: -19 })).toBe('Down 19 this hand: you have 1 chip.')
})

test('nothing stops the game before its first hand, or between its last and the end', () => {
  playing()
  for (const message of GAME) sockets[0].receive(message)
  wait(pauseAfter(GAME[0]))
  expect(status()).toBe('Hand 1')
  expect(nextHandButton()).toBeNull()
  for (const message of GAME.slice(1, -1)) {
    wait(pauseAfter(message))
    // Every hand but the last, the eighth, stops for you to choose the next.
    if (message.table.hand < 8) {
      if (nextHandButton()) click('Next hand')
    } else {
      expect(nextHandButton()).toBeNull()
    }
  }
  expect(status()).toBe('You finished 2nd after 8 hands')
  expect(result()).toBeNull()
})

test('choosing the next hand while paused deals it, and stays paused', () => {
  playing()
  playToEndOf(1)
  wait(pauseAfter(GAME[ENDS[1]]))
  click('Pause')
  click('Next hand')
  expect(status()).toBe('Hand 2')
  wait(60_000)
  expect(GAME[ENDS[1] + 2].type).toBe('action')
  expect(screen.queryByTitle('Last action')).toBeNull()
})

test('Step goes on to the next hand, without stopping for the result', () => {
  playing()
  playToEndOf(1)
  click('Step')
  expect(status()).toBe('Hand 2')
  expect(result()).toBeNull()
  expect(nextHandButton()).toBeNull()
  // From the result too.
  for (let at = ENDS[1] + 1; at < ENDS[2]; at++) click('Step')
  click('Play')
  wait(pauseAfter(GAME[ENDS[2]]))
  expect(result()![0]).toBe('Hand 2')
  click('Step')
  expect(status()).toBe('Hand 3')
})

test('with Auto-continue on, the next hand comes by itself once the result has been read', () => {
  playing()
  withAutoContinue()
  playToEndOf(1, 1)
  wait(pauseAfter(GAME[ENDS[1]]))
  const shown = resultPause(handResult(GAME, ENDS[1]))
  wait(shown - 1)
  expect(result()![0]).toBe('Hand 1')
  wait(1)
  expect(status()).toBe('Hand 2')
  expect(result()).toBeNull()
})

test('a result with more to read stays up longer', () => {
  expect(handResult(GAME, ENDS[4]).lines).toHaveLength(4)
  expect(resultPause(handResult(GAME, ENDS[4]))).toBeGreaterThan(
    resultPause(handResult(GAME, ENDS[1])),
  )
})

test('Auto-continue waits while paused', () => {
  playing()
  withAutoContinue()
  playToEndOf(1, 1)
  wait(pauseAfter(GAME[ENDS[1]]))
  click('Pause')
  wait(60_000)
  expect(result()![0]).toBe('Hand 1')
  // The time it was up while paused counts, so it has been up long enough.
  click('Play')
  wait(0)
  expect(status()).toBe('Hand 2')
})

test('a change of speed counts the time the result has already been up', () => {
  playing()
  withAutoContinue()
  playToEndOf(1, 1)
  wait(pauseAfter(GAME[ENDS[1]]))
  const whole = resultPause(handResult(GAME, ENDS[1]))
  wait(whole / 2 - 250)
  click('2×')
  // At 2× its whole wait is half as long, and all but 250 of that has gone.
  wait(249)
  expect(result()![0]).toBe('Hand 1')
  wait(1)
  expect(status()).toBe('Hand 2')
})

test('turning Auto-continue off while the result is up keeps it there', () => {
  playing()
  withAutoContinue()
  playToEndOf(1, 1)
  wait(pauseAfter(GAME[ENDS[1]]))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Auto-continue' }))
  wait(60_000)
  expect(result()![0]).toBe('Hand 1')
})

const yourMove = () => screen.getByRole('group', { name: 'Your move' })
// Presses a button the way the keyboard does, from the button itself.
function press(name: string) {
  const button = screen.getByRole('button', { name })
  button.focus()
  fireEvent.click(button)
}

test('making a move keeps your place under the table, for the next Tab to find your next turn', () => {
  playing()
  serveTurn(0)
  press('Call 2')
  expect(moves()).toEqual([])
  expect(document.activeElement).toBe(yourMove())
})

test('the result takes you to Next hand, which reads it out, and choosing it keeps your place', () => {
  playing()
  playToEndOf(1)
  expect(document.activeElement).toBe(document.body)
  wait(pauseAfter(GAME[ENDS[1]]))
  const next = nextHandButton()!
  expect(document.activeElement).toBe(next)
  // A screen reader reads the result as what the button is about.
  expect(next.getAttribute('aria-describedby')).toBe(
    screen.getByRole('region', { name: 'Hand 1' }).id,
  )
  // The button reads out the result, so nothing else does.
  expect(announced()).toBe('')
  press('Next hand')
  expect(document.activeElement).toBe(yourMove())
})

test('from your place under the table, the result takes you to Next hand too', () => {
  playing()
  playToEndOf(1)
  yourMove().focus()
  wait(pauseAfter(GAME[ENDS[1]]))
  expect(document.activeElement).toBe(nextHandButton())
})

test('the result leaves you where you are when you are busy elsewhere on the page', () => {
  playing()
  playToEndOf(1)
  const speed = screen.getByRole('button', { name: '2×' })
  speed.focus()
  wait(pauseAfter(GAME[ENDS[1]]))
  expect(nextHandButton()).not.toBeNull()
  expect(document.activeElement).toBe(speed)
})

test('when Auto-continue takes Next hand away from under you, you keep your place', () => {
  playing()
  withAutoContinue()
  playToEndOf(1, 1)
  wait(pauseAfter(GAME[ENDS[1]]))
  expect(document.activeElement).toBe(nextHandButton())
  wait(resultPause(handResult(GAME, ENDS[1])))
  expect(status()).toBe('Hand 2')
  expect(document.activeElement).toBe(yourMove())
})

const announced = () => screen.getByRole('status').textContent

test('a result that leaves you where you are is announced, with where to go on', () => {
  playing()
  playToEndOf(1)
  expect(announced()).toBe('')
  screen.getByRole('button', { name: '2×' }).focus()
  wait(pauseAfter(GAME[ENDS[1]]))
  expect(announced()).toBe(
    'Hand 1 over. Calling 3 wins 21 with a Full House. Down 10 this hand: you have 10 chips. ' +
      'Next hand is below the table.',
  )
  click('Next hand')
  expect(announced()).toBe('')
})

test('with Auto-continue on, the announcement leaves out Next hand, which comes by itself', () => {
  playing()
  withAutoContinue()
  playToEndOf(1, 1)
  screen.getByRole('checkbox', { name: 'Auto-continue' }).focus()
  wait(pauseAfter(GAME[ENDS[1]]))
  expect(announced()).toBe(
    'Hand 1 over. Calling 3 wins 21 with a Full House. Down 10 this hand: you have 10 chips.',
  )
  wait(resultPause(handResult(GAME, ENDS[1])))
  expect(announced()).toBe('')
})
