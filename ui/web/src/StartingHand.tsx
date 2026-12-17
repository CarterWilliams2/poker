import { useId } from 'react'
import type { TableMessage } from './protocol.ts'

// What a Chen score says about two cards. Of every starting hand you can be dealt, about 1 in 9 is
// strong and another 1 in 3 is playable.
export function rateScore(score: number) {
  return score >= 8 ? 'Strong' : score >= 5 ? 'Playable' : 'Weak'
}

// The Chen score of your cards at messages[index], and null before the first hand, from the flop
// on, once the game is over, or when the server didn't send one.
export function startingScore(messages: TableMessage[], index: number): number | null {
  const message = messages[index]
  if (message.table.street !== 'preflop' || message.type === 'match_over') return null
  for (let at = index; at >= 0; at--) {
    const start = messages[at]
    if (start.type === 'hand_start') return start.chen_score ?? null
  }
  return null
}

// How good your two cards are before the flop, by a rule of thumb, and an empty row the rest of the
// time.
export default function StartingHand({
  messages,
  index,
}: {
  messages: TableMessage[]
  index: number
}) {
  const titleId = useId()
  const score = startingScore(messages, index)
  return (
    <div className="starting-hand">
      {score !== null && (
        <section aria-labelledby={titleId}>
          <p>
            <span id={titleId}>Your starting hand</span>: <strong>{rateScore(score)}</strong>, Chen
            score {score}
          </p>
          <p className="about">
            A rule of thumb from -1 to 20 for your two cards alone. It ignores position, other
            players and bets.
          </p>
        </section>
      )}
    </div>
  )
}
