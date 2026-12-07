import { cardName, parseCard, SUITS } from './cards.ts'

export type CardLook = 'best' | 'dim'

// One playing card, drawn from a string like "10H". `look` picks it out as one of the cards that
// won a pot, or dims it as one that didn't.
export default function Card({ card, look }: { card: string; look?: CardLook }) {
  const { rank, suit } = parseCard(card)
  const { symbol, red } = SUITS[suit]
  const className = ['card', ...(red ? ['red'] : []), ...(look ? [look] : [])].join(' ')
  return (
    <div className={className} role="img" aria-label={cardName(card)}>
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
