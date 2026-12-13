import { describeAction, describePot, payoutAt, saidOfYou } from './events.ts'
import { YOU, type ShownHand, type TableMessage, type TableState } from './protocol.ts'

// One thing that happened, like "Tuned 1 raises to 40", and the pot straight afterwards, counting
// the bets still in front of the players. A player showing down has their `cards` and the `hand`
// they make. `latest` marks what's just happened.
export type LogLine = {
  name: string
  text: string
  cards: string[]
  hand: string | null
  pot: number
  latest: boolean
}

// A betting round, or the showdown, with the cards it dealt to the board.
export type LogStreet = { street: string; cards: string[]; lines: LogLine[]; latest: boolean }

export type HandLog = { hand: number; streets: LogStreet[] }

// Everything that has happened in the hand that messages[index] belongs to, up to and including
// it, by street. Null before the first hand is dealt.
export function handLog(messages: TableMessage[], index: number): HandLog | null {
  let start = index
  while (start >= 0 && messages[start].type !== 'hand_start') start--
  if (start < 0) return null

  const streets: LogStreet[] = []
  for (let at = start; at <= index; at++) {
    const message = messages[at]
    const { table } = message
    const latest = at === index
    const newStreet = (street: string, cards: string[] = []) =>
      streets.push({ street, cards, lines: [], latest })
    const line = (name: string, text: string, details: Partial<LogLine> = {}) =>
      streets[streets.length - 1].lines.push({
        name,
        text: name === YOU ? saidOfYou(text) : text,
        cards: [],
        hand: null,
        pot: table.pot,
        latest,
        ...details,
      })

    switch (message.type) {
      case 'hand_start': {
        const bet = (name: string) => table.seats.find((seat) => seat.name === name)!.bet
        const small = bet(table.small_blind!)
        newStreet('preflop')
        line(table.small_blind!, `posts a small blind of ${small}`, { pot: small })
        line(table.big_blind!, `posts a big blind of ${bet(table.big_blind!)}`)
        break
      }
      case 'action': {
        const text = describeAction(message, messages[at - 1].table)
        line(message.name, text[0].toLowerCase() + text.slice(1))
        break
      }
      case 'street':
        newStreet(message.street, message.cards)
        break
      case 'showdown':
        newStreet('showdown')
        for (const { name, cards, hand } of message.hands) {
          line(name, 'shows', { cards, hand })
        }
        break
      case 'returned':
        line(message.name, `gets back ${message.amount} that nobody called`)
        break
      case 'pot': {
        const { name, text } = describePot(messages, at)
        line(name, text)
        break
      }
      case 'busted':
        line(message.name, isOut(message.place))
        break
    }
  }
  return { hand: messages[index].table.hand, streets }
}

// How a hand went, for when it's over: how it ended, the way the hand log says it, and what it did
// to your chips.
export type HandResult = {
  hand: number
  // Each pot won, with the hand that won it when there was a showdown, each bet that went back,
  // and each player who ran out of chips, in the order they happened.
  lines: string[]
  // Your chips once it was over, and how many more that is than before it was dealt, which is
  // negative when it's fewer. Null when you aren't at the table.
  you: { chips: number; net: number } | null
}

// How the hand that messages[index] ends went. messages[index] is its last message.
export function handResult(messages: TableMessage[], index: number): HandResult {
  let start = index
  while (messages[start].type !== 'hand_start') start--
  const lines: string[] = []
  let shown: ShownHand[] = []
  for (let at = start; at <= index; at++) {
    const message = messages[at]
    switch (message.type) {
      case 'showdown':
        shown = message.hands
        break
      case 'returned':
        lines.push(payoutAt(messages, at)!.caption)
        break
      case 'pot': {
        // Players who split a pot have hands as good as each other, so the same hand.
        const won = shown.find((hand) => hand.name === message.winners[0])
        const { caption } = payoutAt(messages, at)!
        lines.push(won ? `${caption} with ${aHand(won.hand)}` : caption)
        break
      }
      case 'busted':
        lines.push(sentence(message.name, isOut(message.place)))
        break
    }
  }
  // The message before the hand has everyone's chips from before it was dealt, the blinds
  // included.
  const before = chipsOf(messages[start - 1].table)
  const after = chipsOf(messages[index].table)
  const you = before === null || after === null ? null : { chips: after, net: after - before }
  return { hand: messages[index].table.hand, lines, you }
}

const chipsOf = (table: TableState) => table.seats.find((seat) => seat.name === YOU)?.chips ?? null

const isOut = (place: number) => `is out, in ${ordinal(place)} place`

const sentence = (name: string, text: string) => `${name} ${name === YOU ? saidOfYou(text) : text}`

// The hands you have one of, which are "a Flush" rather than "Two Pair" or "Three Of A Kind".
const ONE_OF = new Set(['Pair', 'Straight', 'Flush', 'Full House', 'Straight Flush'])

const aHand = (hand: string) => (ONE_OF.has(hand) ? `a ${hand}` : hand)

const SUFFIXES: Record<number, string> = { 1: 'st', 2: 'nd', 3: 'rd' }

// 2nd, 3rd, 4th and so on, for places at a table of up to 8.
export function ordinal(place: number) {
  return `${place}${SUFFIXES[place] ?? 'th'}`
}

export type BiggestPot = { hand: number; amount: number; winners: string[] }

// The hand whose pots added up to the most chips, and everyone who won any of them, in the order
// they were paid. Chips that went back to the player who bet them weren't won, so they don't count.
// When two hands are level, it's the first.
export function biggestPot(messages: TableMessage[]): BiggestPot | null {
  let biggest: BiggestPot | null = null
  // Each hand's pots so far, by hand number.
  const hands = new Map<number, BiggestPot>()
  for (const message of messages) {
    if (message.type !== 'pot') continue
    const { hand } = message.table
    if (!hands.has(hand)) hands.set(hand, { hand, amount: 0, winners: [] })
    const current = hands.get(hand)!
    current.amount += message.amount
    for (const winner of message.winners) {
      if (!current.winners.includes(winner)) current.winners.push(winner)
    }
    if (!biggest || current.amount > biggest.amount) {
      biggest = { ...current, winners: [...current.winners] }
    }
  }
  return biggest
}
