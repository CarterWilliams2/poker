import { memo, useMemo } from 'react'
import { LogCard } from './HandLog.tsx'
import { handResult, type HandResult } from './log.ts'
import { YOU, type TableMessage } from './protocol.ts'
import './HandHistory.css'

// A hand that's over: your cards, the board as far as it was dealt, and how the hand went.
export type PastHand = HandResult & { cards: string[]; board: string[] }

// The index of the last message of the newest hand that has finished on screen, or -1 before any
// has. messages[shown] is the one on screen. The server is often further ahead, so a hand only
// counts once something after it has shown, or playing has stopped after it to show its result,
// which is what held means.
export function lastFinished(messages: TableMessage[], shown: number, held: boolean) {
  if (held) return shown
  let next = shown
  while (next > 0 && !['hand_start', 'match_over'].includes(messages[next].type)) next--
  return next > 0 && messages[next - 1].table.hand > 0 ? next - 1 : -1
}

// Every hand up to the one that messages[end] finishes, newest first. Nothing after that message
// is looked at.
export function pastHands(messages: TableMessage[], end: number): PastHand[] {
  const hands: PastHand[] = []
  let cards: string[] = []
  for (let at = 0; at <= end; at++) {
    const { type, table } = messages[at]
    if (type === 'hand_start') cards = table.seats.find((seat) => seat.name === YOU)?.cards ?? []
    if (table.hand > 0 && (at === end || messages[at + 1].type === 'hand_start')) {
      hands.unshift({ ...handResult(messages, at), cards, board: table.board })
    }
  }
  return hands
}

type HandHistoryProps = { messages: TableMessage[]; shown: number; held: boolean }

// The hands you've played this game, folded away under the table until you open it. Each hand
// joins the list when its result shows, never before.
export default function HandHistory({ messages, shown, held }: HandHistoryProps) {
  const end = lastFinished(messages, shown, held)
  // Only worked out again when another hand finishes, not for every message.
  const hands = useMemo(() => pastHands(messages, end), [messages, end])
  return (
    <details className="hand-history">
      <summary>
        Hand history{' '}
        <span className="history-count">
          {hands.length} {hands.length === 1 ? 'hand' : 'hands'}
        </span>
      </summary>
      {hands.length > 0 ? <PastHands hands={hands} /> : <p>Hands show here once they're over.</p>}
    </details>
  )
}

const PastHands = memo(function PastHands({ hands }: { hands: PastHand[] }) {
  return (
    // A long list scrolls, so it takes the keyboard's focus to be scrolled without a mouse.
    <div className="history-rows" role="region" aria-label="Hand history" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th scope="col">Hand</th>
            <th scope="col">Your cards</th>
            <th scope="col">Board</th>
            <th scope="col">Result</th>
            <th scope="col">Net chips</th>
          </tr>
        </thead>
        <tbody>
          {hands.map(({ hand, cards, board, lines, you }) => (
            <tr key={hand}>
              <th scope="row">{hand}</th>
              <td className="history-cards">
                <Cards cards={cards} />
              </td>
              <td className="history-cards">
                {board.length > 0 ? <Cards cards={board} /> : 'No flop'}
              </td>
              <td>
                {lines.map((line, index) => (
                  <div key={index}>{line}</div>
                ))}
              </td>
              <td className="history-net">{you && signed(you.net)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
})

const Cards = ({ cards }: { cards: string[] }) =>
  cards.map((card) => <LogCard key={card} card={card} />)

// "+12", "−3" with a real minus sign, or "0".
const signed = (net: number) => (net > 0 ? `+${net}` : net < 0 ? `−${-net}` : '0')
