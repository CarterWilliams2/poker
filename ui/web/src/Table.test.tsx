import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import { cardName } from './cards.ts'
import SHORT_BIG_BLIND from '../../fixtures/short-big-blind.json'
import { payoutAt, type Payout } from './events.ts'
import type { SeatState, TableMessage, TableState } from './protocol.ts'
import Table from './Table.tsx'

// Every recorded match, as the server sent it.
const SAMPLES = Object.values(
  import.meta.glob<TableMessage[]>('../../fixtures/*.json', { eager: true, import: 'default' }),
)

afterEach(cleanup)

function seat(name: string, details: Partial<SeatState> = {}): SeatState {
  return { name, chips: 100, bet: 0, cards: [], folded: false, place: null, ...details }
}

function table(details: Partial<TableState> = {}): TableState {
  return {
    hand: 1,
    street: 'preflop',
    button: null,
    small_blind: null,
    big_blind: null,
    board: [],
    pot: 0,
    seats: [seat('Tuned 1'), seat('Random 2')],
    ...details,
  }
}

const seatOf = (name: string) => screen.getByRole('region', { name })

// The seats in the order they're drawn: every section of the page, apart from the table itself.
const seatsDrawn = () => screen.getAllByRole('region').slice(1)

// The cards in a section of the page, by the names a screen reader gives them.
function cardsIn(section: HTMLElement) {
  return within(section)
    .queryAllByRole('img', { name: / of / })
    .map((card) => card.getAttribute('aria-label'))
}

const faceDownIn = (section: HTMLElement) =>
  within(section).queryAllByRole('img', { name: 'Face-down card' }).length
const stackIn = (seat: HTMLElement) => within(seat).getByTitle('Stack').textContent
const betIn = (seat: HTMLElement) => within(seat).queryByTitle('Bet')?.textContent
const potOnTable = () => Number(screen.getByText(/^Pot /).textContent!.replace('Pot ', ''))

test("draws each player's name, stack and cards", () => {
  render(
    <Table
      table={table({
        seats: [
          seat('Tuned 1', { chips: 95, cards: ['AS', '10H'] }),
          seat('Random 2', { chips: 7 }),
        ],
      })}
    />,
  )
  expect(stackIn(seatOf('Tuned 1'))).toBe('95')
  expect(cardsIn(seatOf('Tuned 1'))).toEqual(['Ace of spades', '10 of hearts'])
  expect(stackIn(seatOf('Random 2'))).toBe('7')
  expect(cardsIn(seatOf('Random 2'))).toEqual([])
})

test("draws another player's cards face down while the server keeps them hidden", () => {
  render(
    <Table
      table={table({
        seats: [seat('You', { cards: ['AS', '10H'] }), seat('Random 2', { cards: null })],
      })}
    />,
  )
  expect(cardsIn(seatOf('You'))).toEqual(['Ace of spades', '10 of hearts'])
  expect(faceDownIn(seatOf('You'))).toBe(0)
  expect(cardsIn(seatOf('Random 2'))).toEqual([])
  expect(faceDownIn(seatOf('Random 2'))).toBe(2)
})

test('keeps your cards on the table once you fold, marked as folded', () => {
  const seats = (folded: boolean) => [
    seat('You', { cards: ['AS', '10H'], folded }),
    seat('Random 2', { cards: [], folded: true }),
    seat('Calling 3', { cards: null }),
  ]
  const foldedCards = () => screen.queryAllByRole('group', { name: 'Folded cards' })
  const { rerender } = render(<Table table={table({ seats: seats(false) })} />)
  expect(foldedCards()).toEqual([])
  rerender(<Table table={table({ seats: seats(true) })} />)
  // Only yours: a bot that folds has no cards to mark.
  expect(foldedCards()).toHaveLength(1)
  expect(seatOf('You').contains(foldedCards()[0])).toBe(true)
  // The class is what dims them, in styles.css.
  expect(foldedCards()[0].className).toBe('seat-cards folded')
  expect(cardsIn(foldedCards()[0])).toEqual(['Ace of spades', '10 of hearts'])
  // The next hand has new cards, which aren't folded.
  rerender(<Table table={table({ seats: [seat('You', { cards: ['2C', '3D'] })] })} />)
  expect(foldedCards()).toEqual([])
  expect(cardsIn(seatOf('You'))).toEqual(['2 of clubs', '3 of diamonds'])
})

test('shows a bet only for a player who has one', () => {
  render(<Table table={table({ seats: [seat('Tuned 1', { bet: 40 }), seat('Random 2')] })} />)
  expect(betIn(seatOf('Tuned 1'))).toBe('40')
  expect(betIn(seatOf('Random 2'))).toBeUndefined()
  // A bet of 0 draws nothing at all, rather than a stray 0.
  expect(seatOf('Random 2').textContent).toBe('Random 2100')
})

test('the pot leaves out the bets still in front of the players', () => {
  render(
    <Table
      table={table({ pot: 28, seats: [seat('Tuned 1', { bet: 6 }), seat('Random 2', { bet: 2 })] })}
    />,
  )
  expect(potOnTable()).toBe(20)
})

test('shows an empty pot too', () => {
  render(<Table table={table()} />)
  expect(potOnTable()).toBe(0)
})

test('the dealer button sits with the player who has it', () => {
  render(<Table table={table({ button: 'Random 2' })} />)
  expect(within(seatOf('Random 2')).getByRole('img', { name: 'Dealer button' })).toBeTruthy()
  expect(screen.getAllByRole('img', { name: 'Dealer button' })).toHaveLength(1)
})

test("shows a player's last action in a bubble, marking the newest", () => {
  render(
    <Table
      table={table()}
      bubbles={{
        'Tuned 1': { text: 'Raises to 40', latest: false },
        'Random 2': { text: 'Calls 38', latest: true },
      }}
    />,
  )
  const bubbleOf = (name: string) => within(seatOf(name)).getByTitle('Last action')
  expect(bubbleOf('Tuned 1').textContent).toBe('Raises to 40')
  expect(bubbleOf('Tuned 1').className).toBe('bubble')
  expect(bubbleOf('Random 2').textContent).toBe('Calls 38')
  expect(bubbleOf('Random 2').className).toBe('bubble latest')
})

test('draws no bubble for a player who has not acted', () => {
  render(<Table table={table()} bubbles={{ 'Tuned 1': { text: 'Folds', latest: true } }} />)
  expect(within(seatOf('Random 2')).queryByTitle('Last action')).toBeNull()
  expect(seatOf('Random 2').textContent).toBe('Random 2100')
})

test('a swept bet slides away from its player, hidden from screen readers', () => {
  render(<Table table={table()} swept={{ 'Random 2': 6 }} />)
  const swept = seatOf('Random 2').querySelector('.bet.swept')!
  expect(swept.textContent).toBe('6')
  expect(swept.getAttribute('aria-hidden')).toBe('true')
  expect(betIn(seatOf('Random 2'))).toBeUndefined()
  expect(seatOf('Tuned 1').querySelector('.swept')).toBeNull()
})

test('animations go at normal speed unless told otherwise', () => {
  const { rerender } = render(<Table table={table()} />)
  const speed = () => screen.getByRole('region', { name: 'Table' }).style.getPropertyValue('--speed')
  expect(speed()).toBe('1')
  rerender(<Table table={table()} speed={0.5} />)
  expect(speed()).toBe('0.5')
})

// Tuned 1 has won 30 with the ace and king in their hand and three cards from the board.
const WON_AT_SHOWDOWN: Payout = {
  id: 40,
  caption: 'Tuned 1 wins 30',
  chips: { 'Tuned 1': 30 },
  winners: ['Tuned 1'],
  best: ['AS', 'KS', 'QS', 'JS', '10S'],
}

const shownDown = () =>
  table({
    street: 'showdown',
    board: ['QS', 'JS', '10S', '2D', '3C'],
    seats: [
      seat('Tuned 1', { chips: 130, cards: ['AS', 'KS'] }),
      seat('Random 2', { chips: 70, cards: ['QH', 'QD'] }),
    ],
  })

// Each card in a section of the page by its name, with whether it's picked out or dimmed.
function looksIn(section: HTMLElement) {
  return within(section)
    .queryAllByRole('img', { name: / of / })
    .map((card) => {
      const look = ['best', 'dim'].find((name) => card.classList.contains(name))
      return look ? `${card.getAttribute('aria-label')} ${look}` : card.getAttribute('aria-label')
    })
}

test('paying a pot says what was won under the board, and rings its winners', () => {
  render(<Table table={shownDown()} payout={WON_AT_SHOWDOWN} />)
  expect(screen.getByText('Tuned 1 wins 30').className).toBe('payout')
  expect(seatOf('Tuned 1').className).toBe('seat winning')
  expect(seatOf('Random 2').className).toBe('seat')
})

test('picks out the five cards that won and dims every other card on the table', () => {
  render(<Table table={shownDown()} payout={WON_AT_SHOWDOWN} />)
  expect(looksIn(screen.getByRole('group', { name: 'Board' }))).toEqual([
    'Queen of spades best',
    'Jack of spades best',
    '10 of spades best',
    '2 of diamonds dim',
    '3 of clubs dim',
  ])
  expect(looksIn(seatOf('Tuned 1'))).toEqual(['Ace of spades best', 'King of spades best'])
  expect(looksIn(seatOf('Random 2'))).toEqual(['Queen of hearts dim', 'Queen of diamonds dim'])
})

test('a pot won without a showdown picks out no cards', () => {
  render(<Table table={shownDown()} payout={{ ...WON_AT_SHOWDOWN, best: [] }} />)
  expect(screen.getByText('Tuned 1 wins 30')).toBeTruthy()
  expect(document.querySelectorAll('.card.best, .card.dim')).toHaveLength(0)
  expect(seatOf('Tuned 1').className).toBe('seat winning')
})

test('the chips won slide from the middle to each winner, hidden from screen readers', () => {
  const split = { ...WON_AT_SHOWDOWN, winners: ['Tuned 1', 'Random 2'] }
  render(
    <Table table={shownDown()} payout={{ ...split, chips: { 'Tuned 1': 16, 'Random 2': 15 } }} />,
  )
  const paidTo = (name: string) => seatOf(name).querySelector('.bet.paid')!
  expect(paidTo('Tuned 1').textContent).toBe('16')
  expect(paidTo('Random 2').textContent).toBe('15')
  expect(paidTo('Tuned 1').getAttribute('aria-hidden')).toBe('true')
  expect(document.querySelectorAll('.bet.returning')).toHaveLength(0)
  expect(seatOf('Random 2').className).toBe('seat winning')
})

test('a player paid again straight away gets new chips, so they move again', () => {
  // The main pot and then a side pot to the same player, the usual way a side pot goes. A CSS
  // animation only starts again on a new element, and jsdom can't run them to show it.
  const main = { ...WON_AT_SHOWDOWN, id: 40, chips: { 'Tuned 1': 27 } }
  const side = { ...WON_AT_SHOWDOWN, id: 41, chips: { 'Tuned 1': 2 } }
  const paid = () => seatOf('Tuned 1').querySelector('.bet.paid')!
  const { rerender } = render(<Table table={shownDown()} payout={main} />)
  const first = paid()
  // Drawing the same payout again, like at another speed, leaves its chips where they've got to.
  rerender(<Table table={shownDown()} payout={main} speed={2} />)
  expect(paid()).toBe(first)
  rerender(<Table table={shownDown()} payout={side} speed={2} />)
  expect(paid()).not.toBe(first)
  expect(paid().textContent).toBe('2')
})

test('a bet going back slides back to its player, who is not shown winning anything', () => {
  const returned: Payout = {
    id: 40,
    caption: 'Random 2 gets back 8 that nobody called',
    chips: { 'Random 2': 8 },
    winners: [],
    best: [],
  }
  render(
    <Table
      table={table({ seats: [seat('Tuned 1'), seat('Random 2', { bet: 2 })] })}
      payout={returned}
    />,
  )
  expect(screen.getByText('Random 2 gets back 8 that nobody called').className).toBe('payout')
  const back = seatOf('Random 2').querySelector('.bet.returning')!
  expect(back.textContent).toBe('8')
  expect(back.getAttribute('aria-hidden')).toBe('true')
  expect(document.querySelectorAll('.winning, .bet.paid')).toHaveLength(0)
  // What's still in front of them stays there.
  expect(betIn(seatOf('Random 2'))).toBe('2')
})

test('a small blind who folded gets chips back too', () => {
  // Everyone folds to a big blind all-in for 3, who can't win the other 2 of the small blind's 5.
  const messages = SHORT_BIG_BLIND as TableMessage[]
  const index = messages.findIndex(({ type }) => type === 'returned')
  render(<Table table={messages[index].table} payout={payoutAt(messages, index)} />)
  expect(screen.getByText('Random 3 gets back 2 that nobody called').className).toBe('payout')
  const smallBlind = seatOf('Random 3')
  expect(cardsIn(smallBlind)).toEqual([])
  expect(smallBlind.querySelector('.bet.returning')!.textContent).toBe('2')
  expect([stackIn(smallBlind), betIn(smallBlind)]).toEqual(['33', '3'])
  expect([stackIn(seatOf('Random 1')), betIn(seatOf('Random 1'))]).toEqual(['0', '3'])
  expect(potOnTable()).toBe(0)
  expect(document.querySelectorAll('.winning, .bet.paid')).toHaveLength(0)
})

test('nothing is paid out without a payout', () => {
  render(<Table table={shownDown()} />)
  expect(
    document.querySelectorAll('.payout, .winning, .paid, .returning, .best, .dim'),
  ).toHaveLength(0)
})

test('chips paid out wait while bets are still sliding into the middle', () => {
  const felt = () => screen.getByRole('region', { name: 'Table' }).firstElementChild!
  const { rerender } = render(<Table table={shownDown()} payout={WON_AT_SHOWDOWN} />)
  expect(felt().className).toBe('felt')
  rerender(<Table table={shownDown()} payout={WON_AT_SHOWDOWN} swept={{ 'Random 2': 4 }} />)
  expect(felt().className).toBe('felt sweeping')
})

test("from the showdown on, a player's bubble names their hand", () => {
  const bubbles = { 'Tuned 1': { text: 'Straight Flush', latest: true } }
  const { rerender } = render(<Table table={shownDown()} bubbles={bubbles} />)
  expect(within(seatOf('Tuned 1')).getByTitle('Hand').textContent).toBe('Straight Flush')
  rerender(<Table table={table()} bubbles={bubbles} />)
  expect(within(seatOf('Tuned 1')).getByTitle('Last action')).toBeTruthy()
})

test('there is no dealer button before the first hand', () => {
  render(<Table table={table({ button: null })} />)
  expect(screen.queryByRole('img', { name: 'Dealer button' })).toBeNull()
})

test('draws the board in the order it was dealt, and keeps room for the rest', () => {
  render(<Table table={table({ board: ['9S', '6H', '3D'] })} />)
  const board = screen.getByRole('group', { name: 'Board' })
  expect(cardsIn(board)).toEqual(['9 of spades', '6 of hearts', '3 of diamonds'])
  expect(board.children).toHaveLength(5)
})

test('a full board leaves no empty places', () => {
  render(<Table table={table({ board: ['9S', '6H', '3D', '10C', '2S'] })} />)
  const board = screen.getByRole('group', { name: 'Board' })
  expect(cardsIn(board)).toHaveLength(5)
  expect(board.children).toHaveLength(5)
})

// Which way a player's seat sits from the middle of the table: [0, 1] is at the bottom.
function direction(name: string) {
  const { style } = seatOf(name)
  // Adding 0 turns the -0 that rounding can give into a plain 0.
  return [style.getPropertyValue('--across'), style.getPropertyValue('--down')].map(
    (value) => Math.round(Number(value)) + 0,
  )
}

test('puts each player in their own place around the table', () => {
  render(
    <Table
      table={table({
        seats: [seat('Tuned 1'), seat('Random 2'), seat('Tight 3'), seat('Calling 4')],
      })}
    />,
  )
  expect(direction('Tuned 1')).toEqual([0, 1])
  expect(direction('Random 2')).toEqual([-1, 0])
  expect(direction('Tight 3')).toEqual([0, -1])
  expect(direction('Calling 4')).toEqual([1, 0])
})

test('you sit at the bottom in whichever seat, and the others go round from you in seat order', () => {
  render(
    <Table
      table={table({
        seats: [seat('Tuned 1'), seat('Random 2'), seat('You'), seat('Calling 4')],
      })}
    />,
  )
  expect(direction('You')).toEqual([0, 1])
  expect(direction('Calling 4')).toEqual([-1, 0])
  expect(direction('Tuned 1')).toEqual([0, -1])
  expect(direction('Random 2')).toEqual([1, 0])
})

// These two draw the table over 100 times, which can take a while on a busy computer.
const MANY_TABLES = { timeout: 60_000 }

test('draws every sample state at every table size', MANY_TABLES, () => {
  const sizes = new Set<number>()
  for (const messages of SAMPLES) {
    for (const { table: state } of messages) {
      sizes.add(state.seats.length)
      render(<Table table={state} />)
      const seats = seatsDrawn()
      expect(seats.map((seat) => seat.getAttribute('aria-label'))).toEqual(
        state.seats.map(({ name }) => name),
      )
      state.seats.forEach(({ name, chips, bet, cards }, index) => {
        expect(stackIn(seats[index])).toBe(String(chips))
        expect(betIn(seats[index])).toBe(bet > 0 ? String(bet) : undefined)
        expect(cardsIn(seats[index])).toEqual((cards ?? []).map(cardName))
        expect(faceDownIn(seats[index])).toBe(cards === null ? 2 : 0)
        expect(within(seats[index]).queryAllByLabelText('Dealer button')).toHaveLength(
          name === state.button ? 1 : 0,
        )
      })
      const board = screen.getByRole('group', { name: 'Board' })
      expect(cardsIn(board)).toEqual(state.board.map(cardName))
      cleanup()
    }
  }
  expect([...sizes].sort()).toEqual([2, 3, 4, 5, 6, 7, 8])
})

test('the chips drawn always add up to the chips the match started with', MANY_TABLES, () => {
  let betsAndPotTogether = false
  for (const messages of SAMPLES) {
    const inPlay = messages[0].table.seats.reduce((total, { chips }) => total + chips, 0)
    for (const { table: state } of messages) {
      render(<Table table={state} />)
      const drawn = seatsDrawn().map((seat) => Number(stackIn(seat)) + Number(betIn(seat) ?? 0))
      expect(drawn.reduce((total, chips) => total + chips, 0) + potOnTable()).toBe(inPlay)
      betsAndPotTogether ||= potOnTable() > 0 && state.seats.some(({ bet }) => bet > 0)
      cleanup()
    }
  }
  // The samples have to show a bet and a pot at the same moment for this to mean anything.
  expect(betsAndPotTogether).toBe(true)
})
