import { cardName, parseCard, SUITS } from './cards.ts'

// One playing card, drawn from a string like "10H".
export default function Card({ card }: { card: string }) {
  const { rank, suit } = parseCard(card)
  const { symbol, red } = SUITS[suit]
  return (
    <div className={red ? 'card red' : 'card'} role="img" aria-label={cardName(card)}>
      <span className="corner">
        {rank}
        <br />
        {symbol}
      </span>
      <span className="pip">{symbol}</span>
    </div>
  )
}

// A card lying face down, for another player's cards when you're playing.
export function CardBack() {
  return <div className="card back" role="img" aria-label="Face-down card" />
}
