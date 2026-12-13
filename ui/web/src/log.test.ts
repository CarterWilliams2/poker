import { expect, test } from 'vitest'
import { biggestPot, handLog, handResult, type HandLog } from './log.ts'
import type { TableMessage } from './protocol.ts'

// Every recorded match, as the server sent it.
const SAMPLES = import.meta.glob<TableMessage[]>('../../fixtures/*.json', {
  eager: true,
  import: 'default',
})
const SPLIT_POT = SAMPLES['../../fixtures/split-pot.json']
const HEADS_UP = SAMPLES['../../fixtures/heads-up.json']
const SIX_SEATS = SAMPLES['../../fixtures/six-seats.json']
const PLAYING = SAMPLES['../../fixtures/playing.json']
const SHORT_BIG_BLIND = SAMPLES['../../fixtures/short-big-blind.json']

// Each street as its name and lines, with each line as "name text cards, hand: pot".
function written(log: HandLog | null) {
  return log!.streets.map(({ street, cards, lines }) => [
    [street, ...cards].join(' '),
    ...lines.map(
      ({ name, text, cards, hand, pot }) =>
        `${[name, text, ...cards].join(' ')}${hand ? `, ${hand}` : ''}: ${pot}`,
    ),
  ])
}

const latestOf = (log: HandLog | null) => [
  ...log!.streets.filter(({ latest }) => latest).map(({ street }) => street),
  ...log!.streets.flatMap(({ lines }) =>
    lines.filter(({ latest }) => latest).map(({ text }) => text),
  ),
]

test('there is nothing to log before the first hand', () => {
  expect(SPLIT_POT[0].type).toBe('match_start')
  expect(handLog(SPLIT_POT, 0)).toBeNull()
})

test('a hand starts with the blinds, and the pot after each', () => {
  const log = handLog(HEADS_UP, 1)
  expect(log!.hand).toBe(1)
  expect(written(log)).toEqual([
    ['preflop', 'Random 1 posts a small blind of 1: 1', 'Calling 2 posts a big blind of 2: 3'],
  ])
  expect(latestOf(log)).toEqual(['preflop', 'posts a small blind of 1', 'posts a big blind of 2'])
})

test('lists each action with the pot after it, marking the newest', () => {
  const log = handLog(SPLIT_POT, 4)
  expect(written(log)).toEqual([
    [
      'preflop',
      'Random 2 posts a small blind of 1: 1',
      'Calling 3 posts a big blind of 2: 3',
      'Random 1 raises to 10: 13',
      'Random 2 folds: 13',
      'Calling 3 calls 8: 21',
    ],
  ])
  expect(latestOf(log)).toEqual(['calls 8'])
})

test('each street gets its own heading with the cards it dealt, through to the showdown', () => {
  const log = handLog(SPLIT_POT, 9)
  expect(written(log)).toEqual([
    [
      'preflop',
      'Random 2 posts a small blind of 1: 1',
      'Calling 3 posts a big blind of 2: 3',
      'Random 1 raises to 10: 13',
      'Random 2 folds: 13',
      'Calling 3 calls 8: 21',
    ],
    ['flop KS KD KC'],
    ['turn 8C'],
    ['river 10D'],
    [
      'showdown',
      'Random 1 shows 7H 5S, Three Of A Kind: 21',
      'Calling 3 shows 6S 5D, Three Of A Kind: 21',
      'Calling 3 and Random 1 split 21: 0',
    ],
  ])
  expect(latestOf(log)).toEqual(['split 21'])
})

test('a new street is the newest thing until someone acts', () => {
  expect(latestOf(handLog(SPLIT_POT, 5))).toEqual(['flop'])
})

test('each pot is won and named, and the players who run out are listed', () => {
  const log = handLog(SPLIT_POT, 28)
  expect(written(log).at(-1)!.slice(-4)).toEqual([
    'Calling 3 wins 27 from the main pot: 2',
    'Calling 3 wins 2 from side pot 1: 0',
    'Random 2 is out, in 3rd place: 0',
    'Random 1 is out, in 2nd place: 0',
  ])
})

test('a small blind who folds to a big blind all-in for less gets back what it cannot match', () => {
  expect(written(handLog(SHORT_BIG_BLIND, SHORT_BIG_BLIND.length - 2))).toEqual([
    [
      'preflop',
      'Random 3 posts a small blind of 5: 5',
      'Random 1 posts a big blind of 3: 8',
      'Random 2 folds: 8',
      'Random 3 folds: 8',
      'Random 3 gets back 2 that nobody called: 6',
      'Random 1 wins 6: 0',
    ],
  ])
})

test('a side pot can go to a different player from the main pot', () => {
  const full = SAMPLES['../../fixtures/full-table.json']
  expect(written(handLog(full, 35)).at(-1)!.slice(-2)).toEqual([
    'Random 1 wins 3 from the main pot: 58',
    'Random 3 wins 58 from side pot 1: 0',
  ])
})

test('names every winner of a pot split many ways', () => {
  const index = SIX_SEATS.findIndex((message) => message.type === 'pot')
  const lines = handLog(SIX_SEATS, index)!.streets.at(-1)!.lines
  expect(`${lines.at(-1)!.name} ${lines.at(-1)!.text}`).toMatch(
    /^Random 2, Random 3, Random 4, Random 5, Calling 6 and Aggressive 1 split \d+$/,
  )
})

test('places from 4th down end in th', () => {
  const full = SAMPLES['../../fixtures/full-table.json']
  const outs = full.flatMap((message, index) =>
    message.type === 'busted' ? [handLog(full, index)!.streets.at(-1)!.lines.at(-1)!.text] : [],
  )
  expect(outs).toContain('is out, in 8th place')
  expect(outs).toContain('is out, in 4th place')
  expect(outs.at(-1)).toBe('is out, in 2nd place')
})

test('a hand that ends with a fold has no showdown', () => {
  expect(HEADS_UP[4].type).toBe('pot')
  expect(written(handLog(HEADS_UP, 4))).toEqual([
    [
      'preflop',
      'Random 1 posts a small blind of 1: 1',
      'Calling 2 posts a big blind of 2: 3',
      'Random 1 folds: 3',
      // The chip the small blind didn't call isn't won: it goes back first.
      'Calling 2 gets back 1 that nobody called: 2',
      'Calling 2 wins 2: 0',
    ],
  ])
})

test('the next hand starts a new log', () => {
  expect(HEADS_UP[5].type).toBe('hand_start')
  const log = handLog(HEADS_UP, 5)
  expect(log!.hand).toBe(2)
  expect(written(log)).toEqual([
    ['preflop', 'Calling 2 posts a small blind of 1: 1', 'Random 1 posts a big blind of 2: 3'],
  ])
})

test('the end of the match adds nothing, and keeps the last hand', () => {
  const last = HEADS_UP.length - 1
  expect(HEADS_UP[last].type).toBe('match_over')
  expect(written(handLog(HEADS_UP, last))).toEqual(written(handLog(HEADS_UP, last - 1)))
  expect(latestOf(handLog(HEADS_UP, last))).toEqual([])
})

test('logs everything that happens in every sample, once, with the pot as the table has it', () => {
  for (const messages of Object.values(SAMPLES)) {
    messages.forEach((message, index) => {
      const log = handLog(messages, index)
      if (message.table.hand === 0) return expect(log).toBeNull()
      const lines = log!.streets.flatMap(({ lines }) => lines)
      // From this hand's start, counting the two blinds for its first message.
      let start = index
      while (messages[start].type !== 'hand_start') start--
      const expected = messages.slice(start, index + 1).reduce((total, { type, ...rest }) => {
        if (type === 'hand_start') return total + 2
        if (type === 'showdown') return total + (rest as { hands: unknown[] }).hands.length
        return total + (['action', 'returned', 'pot', 'busted'].includes(type) ? 1 : 0)
      }, 0)
      expect(lines).toHaveLength(expected)
      // The newest line's pot is the table's. A new street only moves bets into the middle, and the
      // pot counts them either way.
      expect(lines.at(-1)!.pot).toBe(message.table.pot)
      expect(log!.hand).toBe(message.table.hand)
    })
  }
})

test('says what you did as you would say it', () => {
  const lines = PLAYING.flatMap(
    (_, index) =>
      handLog(PLAYING, index)?.streets.flatMap((street) =>
        street.lines.filter((line) => line.latest),
      ) ?? [],
  )
  const yours = lines.filter((line) => line.name === 'You').map((line) => line.text)
  expect(new Set(yours.map((text) => text.split(' ')[0]))).toEqual(
    new Set(['post', 'call', 'raise', 'bet', 'check', 'fold', 'show', 'get', 'win', 'are']),
  )
  expect(yours).toContain('raise to 4')
  expect(yours).toContain('bet 2')
  expect(yours).toContain('get back 1 that nobody called')
  expect(yours).toContain('win 30 from the main pot')
  expect(yours).toContain('are out, in 2nd place')
  // Everyone else is spoken of as before.
  for (const { name, text } of lines.filter((line) => line.name !== 'You')) {
    expect(`${name} ${text} `).toMatch(
      / (posts|calls|raises|bets|checks|folds|shows|gets|wins|is) /,
    )
  }
})

// Where each hand ends in the recorded game you played, by hand number: its last message.
const ENDS = Object.fromEntries(
  PLAYING.flatMap((message, index) =>
    ['hand_start', 'match_over'].includes(PLAYING[index + 1]?.type) && message.table.hand > 0
      ? [[message.table.hand, index]]
      : [],
  ),
)

test('a hand lost at a showdown names the winner, their hand and what it cost you', () => {
  expect(handResult(PLAYING, ENDS[1])).toEqual({
    hand: 1,
    lines: ['Calling 3 wins 21 with a Full House'],
    you: { chips: 10, net: -10 },
  })
})

test('a hand you win says so as you would, and what you won overall', () => {
  expect(handResult(PLAYING, ENDS[2])).toEqual({
    hand: 2,
    lines: ['You win 4 with Two Pair'],
    you: { chips: 12, net: 2 },
  })
})

test('lists every bet that went back, every pot and every player out, in order', () => {
  expect(handResult(PLAYING, ENDS[4])).toEqual({
    hand: 4,
    lines: [
      'Random 2 gets back 10 that nobody called',
      'You win 30 from the main pot with a Pair',
      'You win 2 from side pot 1 with a Pair',
      'Calling 3 is out, in 3rd place',
    ],
    you: { chips: 32, net: 21 },
  })
})

test('a hand won with everyone else folded names no hand, and counts the blind you lost', () => {
  expect(handResult(PLAYING, ENDS[5]).lines).toEqual([
    'You get back 1 that nobody called',
    'You win 2',
  ])
  expect(handResult(PLAYING, ENDS[5]).you).toEqual({ chips: 33, net: 1 })
  expect(handResult(PLAYING, ENDS[6])).toEqual({
    hand: 6,
    lines: ['Random 2 gets back 1 that nobody called', 'Random 2 wins 2'],
    you: { chips: 32, net: -1 },
  })
})

test('a split pot names the hand its winners share', () => {
  const index = SIX_SEATS.findIndex((message) => message.type === 'pot')
  const { lines } = handResult(SIX_SEATS, index)
  expect(lines).toEqual([
    'Random 2, Random 3, Random 4, Random 5, Calling 6 and Aggressive 1 split 120 with a Flush',
  ])
})

test('a hand watched from no seat of your own has nothing to say about your chips', () => {
  expect(handResult(SPLIT_POT, 28)).toEqual({
    hand: (SPLIT_POT[28] as TableMessage).table.hand,
    lines: [
      'Calling 3 wins 27 from the main pot with a Straight',
      'Calling 3 wins 2 from side pot 1 with a Straight',
      'Random 2 is out, in 3rd place',
      'Random 1 is out, in 2nd place',
    ],
    you: null,
  })
})

test('every hand in every sample ends with a line for each pot, bet back and player out', () => {
  for (const messages of Object.values(SAMPLES)) {
    messages.forEach((message, index) => {
      const next = messages[index + 1]
      if (message.table.hand === 0 || (next && next.type !== 'hand_start')) return
      let start = index
      while (messages[start].type !== 'hand_start') start--
      const ending = messages
        .slice(start, index + 1)
        .filter(({ type }) => ['returned', 'pot', 'busted'].includes(type))
      expect(handResult(messages, index).lines).toHaveLength(ending.length)
      // A hand only ends once its last pot is won.
      expect(ending.some(({ type }) => type === 'pot')).toBe(true)
    })
  }
})

test('what every hand of the recorded game did to your chips, from 20 down to none', () => {
  const yours = Object.values(ENDS).map((index) => handResult(PLAYING, index).you)
  expect(yours).toEqual([
    { chips: 10, net: -10 },
    { chips: 12, net: 2 },
    { chips: 11, net: -1 },
    { chips: 32, net: 21 },
    { chips: 33, net: 1 },
    { chips: 32, net: -1 },
    { chips: 4, net: -28 },
    { chips: 0, net: -4 },
  ])
})

test('the biggest pot is the hand that paid out the most, with who won it', () => {
  // The recorded game's hands paid out 21, 4, 39, 32, 2, 2, 56 and 8.
  expect(biggestPot(PLAYING)).toEqual({ hand: 7, amount: 56, winners: ['Random 2'] })
})

test('a pot split between several players names them all', () => {
  expect(biggestPot(SIX_SEATS)).toEqual({
    hand: 1,
    amount: 120,
    winners: ['Random 2', 'Random 3', 'Random 4', 'Random 5', 'Calling 6', 'Aggressive 1'],
  })
})

// A pot of amount won by winners in hand.
const pot = (hand: number, amount: number, winners: string[]): TableMessage => ({
  ...PLAYING[1],
  type: 'pot',
  amount,
  winners,
  shares: winners.map(() => amount / winners.length),
  table: { ...PLAYING[1].table, hand },
})

test('a hand with side pots counts them all, and everyone who won any of them', () => {
  // Neither of the second hand's pots is as big as the first hand's, but together they are bigger.
  const messages = [pot(1, 10, ['A']), pot(2, 6, ['B']), pot(2, 7, ['C'])]
  expect(biggestPot(messages)).toEqual({ hand: 2, amount: 13, winners: ['B', 'C'] })
})

test('of two hands that paid out the same, the biggest pot is the first', () => {
  const messages = [pot(1, 10, ['A']), pot(2, 6, ['B']), pot(2, 4, ['C']), pot(3, 9, ['D'])]
  expect(biggestPot(messages)).toEqual({ hand: 1, amount: 10, winners: ['A'] })
})

test("chips that went back to whoever bet them aren't part of the biggest pot", () => {
  const returned: TableMessage = {
    ...PLAYING[1],
    type: 'returned',
    name: 'B',
    amount: 50,
    table: { ...PLAYING[1].table, hand: 2 },
  }
  const messages = [pot(1, 10, ['A']), returned, pot(2, 8, ['B'])]
  expect(biggestPot(messages)).toEqual({ hand: 1, amount: 10, winners: ['A'] })
})

test('a game that ends before any pot is paid has no biggest pot', () => {
  expect(biggestPot(PLAYING.slice(0, 2))).toBeNull()
})
