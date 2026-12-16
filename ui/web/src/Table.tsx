import type { CSSProperties, ReactNode } from 'react'
import Card, { CardBack, type CardLook } from './Card.tsx'
import type { Bubbles, Payout } from './events.ts'
import { YOU, type SeatState, type TableState } from './protocol.ts'
import { seatDirection } from './seats.ts'

const BOARD_SIZE = 5

type TableProps = {
  table: TableState
  // What each player last did this betting round, from bubblesAt in events.ts.
  bubbles?: Bubbles
  // Bets that have just gone into the middle, by player, which slide there from in front of them.
  swept?: Record<string, number>
  // A pot being paid to its winners, or a bet nobody called going back, from payoutAt in
  // events.ts.
  payout?: Payout | null
  // Whose turn it is, from nextToAct in events.ts. Left out, no seat is marked.
  toAct?: string | null
  // Whether playing is paused, which holds the dots beside a bot that's to act still.
  paused?: boolean
  // How fast it's playing, from SPEEDS in Playback.tsx. Animations keep up with it.
  speed?: number
  // Anything to lay over the table, sized in em like the rest of it.
  children?: ReactNode
}

// The poker table as one message from the server describes it. It fills the width it's given.
export default function Table({
  table,
  bubbles = {},
  swept = {},
  payout = null,
  toAct = null,
  paused = false,
  speed = 1,
  children,
}: TableProps) {
  // Bets stay in front of the players until the betting round ends, so aren't in the middle yet.
  const middle = table.pot - table.seats.reduce((total, seat) => total + seat.bet, 0)
  // While a pot won at a showdown is paid, the cards that won it stand out and the rest don't.
  const lookOf = (card: string): CardLook | undefined =>
    payout?.best.length ? (payout.best.includes(card) ? 'best' : 'dim') : undefined
  // You sit at the bottom, whichever seat you chose, and otherwise the first seat does. The rest go
  // round from there in seat order.
  const count = table.seats.length
  const yours = table.seats.findIndex((seat) => seat.name === YOU)
  const bottom = yours === -1 ? 0 : yours
  return (
    <section
      className="poker-table"
      aria-label="Table"
      style={{ '--speed': speed } as CSSProperties}
    >
      {/* Chips paid out wait for any bets still sliding into the middle. */}
      <div className={Object.keys(swept).length > 0 ? 'felt sweeping' : 'felt'}>
        <div className="middle">
          <p className="pot">Pot {middle}</p>
          <div className="board" role="group" aria-label="Board">
            {table.board.map((card) => (
              <Card key={card} card={card} look={lookOf(card)} />
            ))}
            {/* Keeps the cards in place as the next ones are dealt. */}
            {Array.from({ length: BOARD_SIZE - table.board.length }, (_, index) => (
              <div key={index} className="card empty" />
            ))}
          </div>
          {payout && <p className="payout">{payout.caption}</p>}
        </div>
        {table.seats.map((seat, index) => (
          <Seat
            key={seat.name}
            seat={seat}
            direction={seatDirection((index - bottom + count) % count, count)}
            hasButton={seat.name === table.button}
            bubble={bubbles[seat.name]}
            // From the showdown on, a bubble names the hand a player showed.
            bubbleTitle={table.street === 'showdown' ? 'Hand' : 'Last action'}
            swept={swept[seat.name]}
            payout={payout}
            toAct={seat.name === toAct}
            paused={paused}
            lookOf={lookOf}
          />
        ))}
        {children}
      </div>
    </section>
  )
}

type SeatProps = {
  seat: SeatState
  direction: { across: number; down: number }
  hasButton: boolean
  bubble?: Bubbles[string]
  bubbleTitle: string
  swept?: number
  payout: Payout | null
  toAct: boolean
  paused: boolean
  lookOf: (card: string) => CardLook | undefined
}

// One player. styles.css uses the direction to place them around the table, with their bet and the
// dealer button in front of them, towards the middle.
function Seat(props: SeatProps) {
  const { seat, direction, hasButton, bubble, bubbleTitle, swept, payout, toAct, paused, lookOf } =
    props
  const place = { '--across': direction.across, '--down': direction.down } as CSSProperties
  const winning = payout?.winners.includes(seat.name) ?? false
  // Chips coming to this player: a pot they won from the middle, or their own bet coming back.
  const coming = payout?.chips[seat.name]
  // Only you still have cards after folding. They're dimmed, and named for a screen reader, which
  // can't tell that they are.
  const foldedCards = seat.folded && seat.cards !== null && seat.cards.length > 0
  const look = winning ? 'seat winning' : toAct ? 'seat to-act' : 'seat'
  return (
    <section
      className={look}
      aria-label={seat.name}
      aria-current={toAct ? 'true' : undefined}
      style={place}
    >
      <div
        className={foldedCards ? 'seat-cards folded' : 'seat-cards'}
        {...(foldedCards && { role: 'group', 'aria-label': 'Folded cards' })}
      >
        {seat.cards === null
          ? [0, 1].map((index) => <CardBack key={index} />)
          : seat.cards.map((card) => <Card key={card} card={card} look={lookOf(card)} />)}
      </div>
      <div className="nameplate">
        <span className="seat-name">{seat.name}</span>
        <span className="stack" title="Stack">
          {seat.chips}
        </span>
        {bubble && (
          <span className={bubble.latest ? 'bubble latest' : 'bubble'} title={bubbleTitle}>
            {bubble.text}
          </span>
        )}
        {/* A bot has usually chosen its move by the time this shows, so it doesn't say "thinking". */}
        {toAct && (
          <span className="turn">
            {seat.name === YOU ? 'Your turn' : 'To act'}
            {seat.name !== YOU && (
              <span className={paused ? 'dots paused' : 'dots'} aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
            )}
          </span>
        )}
      </div>
      {seat.bet > 0 && (
        <span className="bet" title="Bet">
          {seat.bet}
        </span>
      )}
      {/* Only there to be seen moving. The pot already counts these chips. */}
      {swept !== undefined && (
        <span className="bet swept" aria-hidden="true">
          {swept}
        </span>
      )}
      {/* The same, for chips leaving the middle. The stack already counts them. A new element for
          each payout, so that a player paid again straight away sees their chips move again. */}
      {coming !== undefined && (
        <span
          key={payout!.id}
          className={winning ? 'bet paid' : 'bet returning'}
          aria-hidden="true"
        >
          {coming}
        </span>
      )}
      {hasButton && (
        <span className="dealer-button" role="img" aria-label="Dealer button">
          D
        </span>
      )}
    </section>
  )
}
