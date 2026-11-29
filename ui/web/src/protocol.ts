// The server's messages, as ui/PROTOCOL.md describes them.

// The person playing, in the first seat at /ws/play.
export const YOU = 'You'

export type SeatState = {
  name: string
  chips: number
  bet: number
  // Null while they're face down, which only happens when you're playing.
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

// A player's cards at the showdown, and the name of the best hand they make, like "Two Pair".
export type ShownHand = { name: string; cards: string[]; hand: string }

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
  | { type: 'pot'; amount: number; winners: string[]; table: TableState }
  | { type: 'busted'; name: string; place: number; table: TableState }
  | { type: 'match_over'; hands_played: number; standings: Standing[]; table: TableState }
  | { type: 'match_start' | 'hand_start'; table: TableState }

export type Message = TableMessage | { type: 'error'; message: string }

// The moves you can make at /ws/play. A raise's amount is the total to raise to.
export type Move = { action: 'fold' | 'check' | 'call' } | { action: 'raise'; amount: number }
