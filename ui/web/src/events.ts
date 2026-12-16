import {
  YOU,
  type ActionMessage,
  type PotMessage,
  type ShownHand,
  type TableMessage,
  type TableState,
} from './protocol.ts'

// How long each type of message stays on screen before the next one, in milliseconds at normal
// speed. Long enough to read what happened, and longer where there's more to take in.
const PAUSES: Record<TableMessage['type'], number> = {
  match_start: 600,
  hand_start: 1200,
  action: 1000,
  street: 1200,
  // Plus more for each hand shown, in pauseAfter.
  showdown: 1500,
  returned: 1200,
  // Long enough to see who won and the cards that won it, one pot at a time.
  pot: 2500,
  busted: 1500,
  match_over: 0,
  // Nothing more comes until you've moved, and then your move shows straight away.
  your_turn: 0,
}

export function pauseAfter(message: TableMessage) {
  // Each hand turned over at a showdown is two cards and a name to read.
  if (message.type === 'showdown') return PAUSES.showdown + 500 * message.hands.length
  // Without a showdown there are no cards to pick out, only who won.
  if (message.type === 'pot' && message.table.street !== 'showdown') return 1800
  return PAUSES[message.type]
}

// What a player did, as their bubble on the table says it, like "Raises to 40". `before` is the
// table just before they acted.
export function describeAction(message: ActionMessage, before: TableState) {
  switch (message.action) {
    case 'fold':
      return 'Folds'
    case 'check':
      return 'Checks'
    case 'call': {
      // The amount is their whole bet this round, so a call says how much more they put in.
      const bet = before.seats.find((seat) => seat.name === message.name)!.bet
      return `Calls ${message.amount - bet}`
    }
    case 'raise':
      // The blinds count as bets, so raising them is a raise, not the first bet.
      return before.seats.some((seat) => seat.bet > 0)
        ? `Raises to ${message.amount}`
        : `Bets ${message.amount}`
  }
}

// Each player's last action this betting round, by name, as the table stands after
// messages[index]. `latest` marks the one that's just happened. From the showdown to the end of
// the hand, it's instead the hand each player showed, and `latest` marks the winners of the pot
// being paid.
export type Bubbles = Record<string, { text: string; latest: boolean }>

export function bubblesAt(messages: TableMessage[], index: number): Bubbles {
  const message = messages[index]
  const { hand, street } = message.table
  const bubbles: Bubbles = {}
  if (street === 'showdown') {
    for (const shown of shownAt(messages, index)) {
      const won = message.type === 'pot' && message.winners.includes(shown.name)
      bubbles[shown.name] = { text: shown.hand, latest: won }
    }
    return bubbles
  }
  // Back to where this betting round started. Going further would find the round before's.
  for (let at = index; at > 0; at--) {
    const message = messages[at]
    if (message.table.hand !== hand || message.table.street !== street) break
    if (message.type === 'action' && !(message.name in bubbles)) {
      bubbles[message.name] = {
        text: describeAction(message, messages[at - 1].table),
        latest: at === index,
      }
    }
  }
  return bubbles
}

// Who the table is waiting for at messages[index], and null when nobody is about to act. It says only
// who, from the message that comes next, and never what they do. Until that has arrived nobody is
// named, unless it's already your turn.
export function nextToAct(messages: TableMessage[], index: number): string | null {
  if (messages[index].type === 'your_turn') return YOU
  const next = messages[index + 1]
  if (next?.type === 'your_turn') return YOU
  return next?.type === 'action' ? next.name : null
}

// The hands shown at this hand's showdown, if it has had one by messages[index].
function shownAt(messages: TableMessage[], index: number): ShownHand[] {
  for (let at = index; at >= 0 && messages[at].table.hand === messages[index].table.hand; at--) {
    const message = messages[at]
    if (message.type === 'showdown') return message.hands
  }
  return []
}

// The bets swept into the middle by messages[index], by the name of the player who made them. A
// bet that goes back to its player isn't swept.
export function sweptBets(messages: TableMessage[], index: number) {
  const swept: Record<string, number> = {}
  const before = messages[index - 1]?.table
  const { type, table: after } = messages[index]
  if (!before || before.hand !== after.hand || type === 'returned') return swept
  for (const [index, { name, bet }] of before.seats.entries()) {
    if (bet > 0 && after.seats[index].bet === 0) swept[name] = bet
  }
  return swept
}

// Chips leaving the middle at messages[index]: a pot paid to its winners, or a bet nobody called
// going back to the player who made it.
export type Payout = {
  // Which message it's from. The same player can be paid twice running, by the main pot and then a
  // side pot, so this is what tells the second payout from the first.
  id: number
  // What happened, the way the hand log says it, like "Calling 3 wins 27 from the main pot".
  caption: string
  // The chips each player gets, by name.
  chips: Record<string, number>
  // Who won the pot, and nobody for a bet going back.
  winners: string[]
  // The cards that make the winners' hands, to pick out on the table. None without a showdown.
  best: string[]
}

export function payoutAt(messages: TableMessage[], index: number): Payout | null {
  const message = messages[index]
  if (message.type === 'returned') {
    return {
      id: index,
      caption: sentence(message.name, `gets back ${message.amount} that nobody called`),
      chips: { [message.name]: message.amount },
      winners: [],
      best: [],
    }
  }
  if (message.type !== 'pot') return null
  const { name, text } = describePot(messages, index)
  const shown = shownAt(messages, index).filter((hand) => message.winners.includes(hand.name))
  return {
    id: index,
    caption: sentence(name, text),
    chips: Object.fromEntries(message.winners.map((winner, at) => [winner, message.shares[at]])),
    winners: message.winners,
    best: [...new Set(shown.flatMap((hand) => hand.best))],
  }
}

// Who won the pot at messages[index], and what they won, like "wins 27 from the main pot". The
// first pot of a hand is the main pot, unless it's the only one, and any after it are side pots.
export function describePot(messages: TableMessage[], index: number) {
  const message = messages[index] as PotMessage
  let number = 0
  for (let at = index; messages[at].type !== 'hand_start'; at--) {
    if (messages[at].type === 'pot') number++
  }
  // Every pot is chips somebody won, so there's another to come while chips are left in the middle.
  const from =
    number > 1 ? ` from side pot ${number - 1}` : message.table.pot > 0 ? ' from the main pot' : ''
  const verb = message.winners.length > 1 ? 'split' : 'wins'
  return { name: listOf(message.winners), text: `${verb} ${message.amount}${from}` }
}

// "Tuned 1", "Tuned 1 and Random 2", or "Tuned 1, Random 2 and Tight 3".
export function listOf(names: string[]) {
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0]
}

// What's said of you rather than another player: "You call 4", not "You calls 4".
export function saidOfYou(text: string) {
  const [verb, ...rest] = text.split(' ')
  return [verb === 'is' ? 'are' : verb.replace(/s$/, ''), ...rest].join(' ')
}

const sentence = (name: string, text: string) => `${name} ${name === YOU ? saidOfYou(text) : text}`
