// The server's messages, as ui/PROTOCOL.md describes them.

// The person playing at /ws/play, in whichever seat they chose.
export const YOU = 'You'

export type SeatState = {
  name: string
  chips: number
  bet: number
  // Null while they're face down, which only happens when you're playing. Empty once a player
  // folds, except for you, who can still see yours.
  cards: string[] | null
  folded: boolean
  place: number | null
}

export type TableState = {
  hand: number
  street: string | null
  button: string | null
  small_blind: string | null
  big_blind: string | null
  board: string[]
  pot: number
  seats: SeatState[]
}

export type ActionMessage = {
  type: 'action'
  name: string
  action: 'fold' | 'check' | 'call' | 'raise'
  amount: number
  table: TableState
}

// A player's cards at the showdown, the name of the best hand they make, like "Two Pair", and the
// five cards that make it, from their cards and the board.
export type ShownHand = { name: string; cards: string[]; hand: string; best: string[] }

// A pot won by the players in `winners`, who each got the chips at the same place in `shares`.
export type PotMessage = {
  type: 'pot'
  amount: number
  winners: string[]
  shares: number[]
  table: TableState
}

// Chips nobody called, going back to the player who bet them. They aren't won.
export type ReturnedMessage = { type: 'returned'; name: string; amount: number; table: TableState }

// Where a player finished, from first to last.
export type Standing = { name: string; chips: number; place: number }

// What you can do on your turn. You can always fold. Raising is open to any total from
// min_raise_to to max_raise_to, which are null when you can't raise.
export type Legal = {
  can_check: boolean
  to_call: number
  min_raise_to: number | null
  max_raise_to: number | null
}

export type YourTurnMessage = { type: 'your_turn'; legal: Legal; table: TableState }

// Some types of message have more fields of their own, which the web app doesn't use yet.
export type TableMessage =
  | YourTurnMessage
  | ActionMessage
  | { type: 'street'; street: string; cards: string[]; table: TableState }
  | { type: 'showdown'; hands: ShownHand[]; table: TableState }
  | ReturnedMessage
  | PotMessage
  | { type: 'busted'; name: string; place: number; table: TableState }
  | { type: 'match_over'; hands_played: number; standings: Standing[]; table: TableState }
  | { type: 'match_start'; seed: number; table: TableState }
  // The Chen score of your two cards, which is only there when you're playing.
  | { type: 'hand_start'; chen_score?: number; table: TableState }

export type Message = TableMessage | { type: 'error'; message: string }

// What the start message for /ws/play chooses. PROTOCOL.md describes each one. Without a seed,
// the server picks one.
export type PlaySettings = {
  opponents: string[]
  seat: number
  chips: number
  small_blind: number
  big_blind: number
  seed?: number
}

// The moves you can make at /ws/play. A raise's amount is the total to raise to.
export type Move = { action: 'fold' | 'check' | 'call' } | { action: 'raise'; amount: number }
