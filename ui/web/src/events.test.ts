import { expect, test } from 'vitest'
import { bubblesAt, describeAction, pauseAfter, payoutAt, sweptBets } from './events.ts'
import type { ActionMessage, ShownHand, TableMessage } from './protocol.ts'

// Every recorded match, as the server sent it.
const SAMPLES = import.meta.glob<TableMessage[]>('../../fixtures/*.json', {
  eager: true,
  import: 'default',
})
const SPLIT_POT = SAMPLES['../../fixtures/split-pot.json']
const HEADS_UP = SAMPLES['../../fixtures/heads-up.json']
const FULL_TABLE = SAMPLES['../../fixtures/full-table.json']
const PLAYING = SAMPLES['../../fixtures/playing.json']
const SHORT_BIG_BLIND = SAMPLES['../../fixtures/short-big-blind.json']

// What describeAction says for messages[index] in a sample, which has to be an action.
function said(messages: TableMessage[], index: number) {
  expect(messages[index].type).toBe('action')
  return describeAction(messages[index] as ActionMessage, messages[index - 1].table)
}

const textOf = (bubbles: ReturnType<typeof bubblesAt>) =>
  Object.fromEntries(Object.entries(bubbles).map(([name, { text }]) => [name, text]))

const latestOf = (bubbles: ReturnType<typeof bubblesAt>) =>
  Object.keys(bubbles).filter((name) => bubbles[name].latest)

test('says what each type of action did', () => {
  expect(said(HEADS_UP, 2)).toBe('Folds')
  expect(said(SPLIT_POT, 15)).toBe('Checks')
})

test('raising the blinds is a raise to the new total', () => {
  // Random 1 pushes all 10 chips in over the big blind of 2.
  expect(said(SPLIT_POT, 2)).toBe('Raises to 10')
})

test('the first bet in a betting round is a bet, not a raise', () => {
  // On the river, after Calling 3 checks.
  expect(said(SPLIT_POT, 22)).toBe('Bets 1')
})

test('a call says how much more the player put in, not their whole bet', () => {
  // The big blind already had 2 in, so calling 10 costs 8.
  expect(said(SPLIT_POT, 4)).toBe('Calls 8')
  // With nothing in yet, the two are the same.
  expect(said(SPLIT_POT, 23)).toBe('Calls 1')
})

test('describes every action in every sample', () => {
  const seen = new Set<string>()
  for (const messages of Object.values(SAMPLES)) {
    messages.forEach((message, index) => {
      if (message.type !== 'action') return
      const text = said(messages, index)
      expect(text).toMatch(/^(Folds|Checks|Calls [1-9]\d*|Bets [1-9]\d*|Raises to [1-9]\d*)$/)
      seen.add(text.split(' ')[0])
    })
  }
  expect([...seen].sort()).toEqual(['Bets', 'Calls', 'Checks', 'Folds', 'Raises'])
})

test("shows each player's last action this betting round, marking the newest", () => {
  let bubbles = bubblesAt(SPLIT_POT, 3)
  expect(textOf(bubbles)).toEqual({ 'Random 1': 'Raises to 10', 'Random 2': 'Folds' })
  expect(latestOf(bubbles)).toEqual(['Random 2'])

  bubbles = bubblesAt(SPLIT_POT, 4)
  expect(textOf(bubbles)).toEqual({
    'Random 1': 'Raises to 10',
    'Random 2': 'Folds',
    'Calling 3': 'Calls 8',
  })
  expect(latestOf(bubbles)).toEqual(['Calling 3'])
})

test('a player who acts again replaces their bubble', () => {
  expect(textOf(bubblesAt(SPLIT_POT, 21))).toEqual({ 'Calling 3': 'Checks' })
  expect(textOf(bubblesAt(SPLIT_POT, 22))).toEqual({ 'Calling 3': 'Checks', 'Random 1': 'Bets 1' })
  expect(textOf(bubblesAt(SPLIT_POT, 23))).toEqual({ 'Calling 3': 'Calls 1', 'Random 1': 'Bets 1' })
})

test('a new street starts with no bubbles', () => {
  expect(SPLIT_POT[14].type).toBe('street')
  expect(bubblesAt(SPLIT_POT, 14)).toEqual({})
  expect(textOf(bubblesAt(SPLIT_POT, 15))).toEqual({ 'Calling 3': 'Checks' })
})

test('so does a new hand', () => {
  expect(SPLIT_POT[10].type).toBe('hand_start')
  expect(bubblesAt(SPLIT_POT, 10)).toEqual({})
  expect(bubblesAt(SPLIT_POT, 0)).toEqual({})
})

test('at the showdown the bubbles name the hand each player shows, none of them new', () => {
  expect(SPLIT_POT[24].type).toBe('showdown')
  const bubbles = bubblesAt(SPLIT_POT, 24)
  expect(textOf(bubbles)).toEqual({
    'Random 2': 'Pair',
    'Calling 3': 'Straight',
    'Random 1': 'High Card',
  })
  expect(latestOf(bubbles)).toEqual([])
})

test('as each pot is paid, the hands stay and only its winners are marked', () => {
  // The main pot and the side pot both go to Calling 3, and the hand log has the rest.
  for (const index of [25, 26]) {
    expect(SPLIT_POT[index].type).toBe('pot')
    expect(textOf(bubblesAt(SPLIT_POT, index))).toEqual(textOf(bubblesAt(SPLIT_POT, 24)))
    expect(latestOf(bubblesAt(SPLIT_POT, index))).toEqual(['Calling 3'])
  }
  // At the full table, the main pot and the side pot go to different players.
  expect(latestOf(bubblesAt(FULL_TABLE, 34))).toEqual(['Random 1'])
  expect(latestOf(bubblesAt(FULL_TABLE, 35))).toEqual(['Random 3'])
  // A split marks everyone who shares it.
  expect(latestOf(bubblesAt(SPLIT_POT, 9))).toEqual(['Random 1', 'Calling 3'])
  // And once the pots are paid, nobody is marked, though the hands stay until the next one.
  expect(SPLIT_POT[27].type).toBe('busted')
  expect(textOf(bubblesAt(SPLIT_POT, 27))).toEqual(textOf(bubblesAt(SPLIT_POT, 24)))
  expect(latestOf(bubblesAt(SPLIT_POT, 27))).toEqual([])
})

test('bubbles from a hand that ended before the flop stay out of the next one', () => {
  // Hand 1 ended with a fold before the flop, so both hands' tables say preflop.
  expect(HEADS_UP[5].type).toBe('hand_start')
  expect([HEADS_UP[4].table.street, HEADS_UP[5].table.street]).toEqual(['preflop', 'preflop'])
  expect(bubblesAt(HEADS_UP, 5)).toEqual({})
  expect(textOf(bubblesAt(HEADS_UP, 6))).toEqual({ 'Calling 2': 'Calls 1' })
})

test('after a fold ends the hand, the bubbles stay as chips go back and the pot is paid', () => {
  for (const [index, type] of [
    [3, 'returned'],
    [4, 'pot'],
  ] as const) {
    expect(HEADS_UP[index].type).toBe(type)
    const bubbles = bubblesAt(HEADS_UP, index)
    expect(textOf(bubbles)).toEqual({ 'Random 1': 'Folds' })
    expect(latestOf(bubbles)).toEqual([])
  }
})

test('bets go into the middle when a betting round ends', () => {
  expect(sweptBets(SPLIT_POT, 14)).toEqual({
    'Random 1': 9,
    'Random 2': 9,
    'Calling 3': 9,
  })
  // At the showdown too, and only from the players who had a bet.
  expect(sweptBets(SPLIT_POT, 24)).toEqual({
    'Random 1': 1,
    'Calling 3': 1,
  })
})

test('and when everyone else folds, including the folded blind', () => {
  // The big blind's chip the small blind never called went back first.
  expect(HEADS_UP[4].type).toBe('pot')
  expect(sweptBets(HEADS_UP, 4)).toEqual({ 'Random 1': 1, 'Calling 2': 1 })
})

test('nothing is swept while betting goes on, or into a new hand', () => {
  expect(sweptBets(SPLIT_POT, 4)).toEqual({})
  expect(sweptBets(SPLIT_POT, 15)).toEqual({})
  // The blinds go in at the start of a hand, and nothing leaves the table.
  expect(sweptBets(SPLIT_POT, 10)).toEqual({})
  expect(sweptBets(SPLIT_POT, 0)).toEqual({})
})

test('bets from one hand are never swept into the next', () => {
  // The same two tables as above, but as if the second were a new hand.
  const next = { ...SPLIT_POT[14], table: { ...SPLIT_POT[14].table, hand: 3 } }
  expect(sweptBets([SPLIT_POT[13], next], 1)).toEqual({})
})

test('a bet nobody called goes back to its player, not into the middle', () => {
  expect(HEADS_UP[3].type).toBe('returned')
  expect(sweptBets(HEADS_UP, 3)).toEqual({})
  // Even when all of it goes back, leaving no bet in front of them.
  const before = HEADS_UP[2]
  const seats = before.table.seats.map((seat) =>
    seat.name === 'Calling 2' ? { ...seat, chips: seat.chips + 2, bet: 0 } : seat,
  )
  const table = { ...before.table, pot: 1, seats }
  const returned: TableMessage = { type: 'returned', name: 'Calling 2', amount: 2, table }
  expect(sweptBets([before, returned], 1)).toEqual({})
  // The same table after any other message would have swept it.
  const street: TableMessage = { type: 'street', street: 'flop', cards: [], table }
  expect(sweptBets([before, street], 1)).toEqual({ 'Calling 2': 2 })
})

// The hands shown at the showdown at messages[index], by name.
const handsAt = (messages: TableMessage[], index: number) => {
  const message = messages[index]
  expect(message.type).toBe('showdown')
  return Object.fromEntries(
    (message as { hands: ShownHand[] }).hands.map((hand) => [hand.name, hand]),
  )
}

test('paying a pot after a showdown picks out the cards its winner played', () => {
  expect(payoutAt(HEADS_UP, 14)).toEqual({
    id: 14,
    caption: 'Calling 2 wins 18',
    chips: { 'Calling 2': 18 },
    winners: ['Calling 2'],
    best: handsAt(HEADS_UP, 13)['Calling 2'].best,
  })
})

test('a split pot gives each winner their share, and picks out the cards of both', () => {
  const hands = handsAt(SPLIT_POT, 8)
  const payout = payoutAt(SPLIT_POT, 9)!
  expect(payout.caption).toBe('Calling 3 and Random 1 split 21')
  // The odd chip goes to the first winner, as the server says.
  expect(payout.chips).toEqual({ 'Calling 3': 11, 'Random 1': 10 })
  expect(payout.winners).toEqual(['Calling 3', 'Random 1'])
  expect(new Set(payout.best)).toEqual(
    new Set([...hands['Calling 3'].best, ...hands['Random 1'].best]),
  )
  // They both play the three kings on the board.
  expect(payout.best.length).toBeLessThan(10)
})

test('each pot is named once there is more than one, and picks out only its own winner', () => {
  const hands = handsAt(FULL_TABLE, 33)
  const main = payoutAt(FULL_TABLE, 34)!
  expect(main.caption).toBe('Random 1 wins 3 from the main pot')
  expect(main.best).toEqual(hands['Random 1'].best)
  const side = payoutAt(FULL_TABLE, 35)!
  expect(side.caption).toBe('Random 3 wins 58 from side pot 1')
  expect(side.chips).toEqual({ 'Random 3': 58 })
  expect(side.best).toEqual(hands['Random 3'].best)
})

test('two pots in a row to the same player are told apart by the message each is from', () => {
  const [main, side] = [25, 26].map((index) => payoutAt(SPLIT_POT, index)!)
  expect([main.caption, side.caption]).toEqual([
    'Calling 3 wins 27 from the main pot',
    'Calling 3 wins 2 from side pot 1',
  ])
  expect([main.id, side.id]).toEqual([25, 26])
})

test('a bet nobody called goes back with nobody winning it', () => {
  expect(payoutAt(HEADS_UP, 3)).toEqual({
    id: 3,
    caption: 'Calling 2 gets back 1 that nobody called',
    chips: { 'Calling 2': 1 },
    winners: [],
    best: [],
  })
})

test('a small blind who folded gets back what a big blind all-in for less cannot match', () => {
  const index = SHORT_BIG_BLIND.findIndex(({ type }) => type === 'returned')
  const smallBlind = SHORT_BIG_BLIND[index].table.seats.find(({ name }) => name === 'Random 3')!
  expect(smallBlind.folded).toBe(true)
  expect(payoutAt(SHORT_BIG_BLIND, index)).toEqual({
    id: index,
    caption: 'Random 3 gets back 2 that nobody called',
    chips: { 'Random 3': 2 },
    winners: [],
    best: [],
  })
  expect(sweptBets(SHORT_BIG_BLIND, index)).toEqual({})
  // The big blind wins the rest, all 6 left in the middle, so it isn't called the main pot.
  expect(payoutAt(SHORT_BIG_BLIND, index + 1)!.caption).toBe('Random 1 wins 6')
})

test('a pot won with everyone else folded has no cards to pick out', () => {
  expect(payoutAt(HEADS_UP, 4)).toEqual({
    id: 4,
    caption: 'Calling 2 wins 2',
    chips: { 'Calling 2': 2 },
    winners: ['Calling 2'],
    best: [],
  })
})

test('says what you get as you would say it', () => {
  expect(PLAYING[70].type).toBe('returned')
  expect(payoutAt(PLAYING, 70)!.caption).toBe('You get back 1 that nobody called')
  expect(payoutAt(PLAYING, 71)!.caption).toBe('You win 2')
  expect(payoutAt(PLAYING, 65)!.caption).toBe('You win 30 from the main pot')
  expect(payoutAt(PLAYING, 66)!.caption).toBe('You win 2 from side pot 1')
})

test('only pots and bets going back move chips out of the middle, every chip of them', () => {
  const seen = new Set<string>()
  for (const messages of Object.values(SAMPLES)) {
    messages.forEach((message, index) => {
      const payout = payoutAt(messages, index)
      if (message.type !== 'pot' && message.type !== 'returned') {
        return expect(payout).toBeNull()
      }
      const paid = Object.values(payout!.chips).reduce((total, chips) => total + chips, 0)
      expect(paid).toBe(message.amount)
      expect(paid).toBe(messages[index - 1].table.pot - message.table.pot)
      // The cards picked out are the winners' own and the board's.
      const theirs = message.table.seats
        .filter((seat) => payout!.winners.includes(seat.name))
        .flatMap((seat) => seat.cards ?? [])
      for (const card of payout!.best) expect([...theirs, ...message.table.board]).toContain(card)
      // Only a pot won at a showdown has cards to pick out, and never one from an earlier hand.
      const shown = message.type === 'pot' && message.table.street === 'showdown'
      if (shown) expect(payout!.best.length).toBeGreaterThanOrEqual(5)
      else expect(payout!.best).toEqual([])
      seen.add(message.type === 'returned' ? 'returned' : shown ? 'shown' : 'folded')
    })
  }
  expect([...seen].sort()).toEqual(['folded', 'returned', 'shown'])
})

test('every message stays on screen a while, apart from the last and your turns', () => {
  for (const messages of Object.values(SAMPLES)) {
    for (const message of messages.slice(0, -1)) {
      // Your turn stays on screen until you move, and then your move should show straight away.
      expect(pauseAfter(message)).toBeGreaterThanOrEqual(message.type === 'your_turn' ? 0 : 500)
    }
  }
  expect(pauseAfter(HEADS_UP[HEADS_UP.length - 1])).toBe(0)
  const turn = SAMPLES['../../fixtures/playing.json'].find(({ type }) => type === 'your_turn')!
  expect(pauseAfter(turn)).toBe(0)
})

test('there is more to take in at a showdown than after an action', () => {
  expect(pauseAfter(SPLIT_POT[24])).toBeGreaterThan(pauseAfter(SPLIT_POT[23]))
})

test('and the more hands a showdown shows, the longer it stays', () => {
  // Two hands in the first, three in the second, and six at the full table.
  expect(pauseAfter(SPLIT_POT[24])).toBeGreaterThan(pauseAfter(SPLIT_POT[8]))
  expect(pauseAfter(FULL_TABLE[19])).toBeGreaterThan(pauseAfter(SPLIT_POT[24]))
})

test('each pot stays long enough to see who won it, and longest after a showdown', () => {
  const afterShowdown = pauseAfter(SPLIT_POT[25])
  const afterFolds = pauseAfter(HEADS_UP[4])
  expect(afterShowdown).toBeGreaterThanOrEqual(2000)
  expect(afterShowdown).toBeGreaterThan(afterFolds)
  expect(afterFolds).toBeGreaterThan(pauseAfter(HEADS_UP[3]))
  // Every pot of a hand gets its own time, side pots included.
  expect(pauseAfter(SPLIT_POT[26])).toBe(afterShowdown)
})
