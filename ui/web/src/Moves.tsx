import { useState } from 'react'
import { YOU, type Move, type YourTurnMessage } from './protocol.ts'

type MovesProps = {
  turn: YourTurnMessage
  // What the big blind costs, which the raises counted in big blinds go by.
  bigBlind: number
  onMove: (move: Move) => void
  // The total of a raise the server turned down this turn, to start from again.
  raised?: number | null
}

// The moves open to you on your turn: fold, check or call, and a bet or raise when you can make
// one.
export default function Moves({ turn, bigBlind, onMove, raised = null }: MovesProps) {
  const { can_check: canCheck, to_call: toCall } = turn.legal
  const you = turn.table.seats.find((seat) => seat.name === YOU)!
  return (
    <>
      <button onClick={() => onMove({ action: 'fold' })}>Fold</button>
      {canCheck && <button onClick={() => onMove({ action: 'check' })}>Check</button>}
      {toCall > 0 && (
        <button onClick={() => onMove({ action: 'call' })}>
          {toCall === you.chips ? `Call ${toCall}, all in` : `Call ${toCall}`}
        </button>
      )}
      <Raise turn={turn} bigBlind={bigBlind} onMove={onMove} raised={raised} />
    </>
  )
}

// The usual sizes for a bet or raise, as totals to raise to. A raise of the pot counts the pot as
// it would be once you'd called: you match the bet, then put that much more on top. Half and
// three-quarters of the pot work the same way. Before the flop there are multiples of the big
// blind too. Sizes are rounded to whole chips, and the ones that aren't open to you are left out
// rather than moved to one that is, so a button never sets a size other than its name.
function presets({ legal, table }: YourTurnMessage, bigBlind: number) {
  const { to_call: toCall, min_raise_to: least, max_raise_to: most } = legal
  if (least === null || most === null) return []
  // The bet to match is worked out from your own, since a big blind who's all-in for less has a
  // smaller bet in front of them than the one you have to match.
  const toMatch = table.seats.find((seat) => seat.name === YOU)!.bet + toCall
  const ofPot = (share: number) => Math.round(toMatch + share * (table.pot + toCall))
  const bigBlinds = (count: number) => Math.round(count * bigBlind)
  return [
    ...(table.street === 'preflop'
      ? [
          { name: '2.5× BB', total: bigBlinds(2.5) },
          { name: '3× BB', total: bigBlinds(3) },
        ]
      : []),
    { name: '½ pot', total: ofPot(0.5) },
    { name: '¾ pot', total: ofPot(0.75) },
    { name: 'Pot', total: ofPot(1) },
    { name: 'All in', total: most },
  ].filter(({ total }) => total >= least && total <= most)
}

// A bet or raise, to any total the server says is open, picked with a slider, typed in, or set to
// one of the usual sizes. Only the last button makes it. It's a bet when nobody has bet this
// betting round, and the blinds count as bets. When you're too short for a full raise, all-in is
// the only total, so there's nothing to pick.
function Raise({ turn, bigBlind, onMove, raised }: MovesProps) {
  const { min_raise_to: least, max_raise_to: most } = turn.legal
  const [typed, setTyped] = useState(String(raised ?? least))
  if (least === null || most === null) return null

  const verb = turn.table.seats.some((seat) => seat.bet > 0) ? 'Raise to' : 'Bet'
  const raise = (amount: number) => onMove({ action: 'raise', amount })
  if (least === most) {
    return <button onClick={() => raise(most)}>All in {most}</button>
  }

  const amount = Number(typed)
  const inRange =
    typed.trim() !== '' && Number.isInteger(amount) && amount >= least && amount <= most
  // Out of range, the box goes back to the nearest total that isn't once you leave it.
  const settle = () => {
    const near = Number.isFinite(amount) && typed.trim() !== '' ? Math.round(amount) : least
    setTyped(String(Math.min(most, Math.max(least, near))))
  }
  return (
    <div className="raise" role="group" aria-label={verb}>
      <div className="presets" role="group" aria-label="Sizes">
        {presets(turn, bigBlind).map(({ name, total }) => (
          <button key={name} title={`${verb} ${total}`} onClick={() => setTyped(String(total))}>
            {name}
          </button>
        ))}
      </div>
      <div className="amount">
        <input
          type="range"
          aria-label={`${verb}, from ${least} to ${most}`}
          min={least}
          max={most}
          step={1}
          value={inRange ? amount : least}
          onChange={(event) => setTyped(event.target.value)}
        />
        <input
          type="number"
          aria-label="Amount"
          min={least}
          max={most}
          step={1}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          onBlur={settle}
        />
        <button disabled={!inRange} onClick={() => raise(amount)}>
          {!inRange
            ? `${verb} ${least} to ${most}`
            : amount === most
              ? `All in ${most}`
              : `${verb} ${amount}`}
        </button>
      </div>
    </div>
  )
}
