import { useState } from 'react'
import { YOU, type Move, type YourTurnMessage } from './protocol.ts'

type MovesProps = {
  turn: YourTurnMessage
  onMove: (move: Move) => void
  // The total of a raise the server turned down this turn, to start from again.
  raised?: number | null
}

// The moves open to you on your turn: fold, check or call, and a bet or raise when you can make
// one.
export default function Moves({ turn, onMove, raised = null }: MovesProps) {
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
      <Raise turn={turn} onMove={onMove} raised={raised} />
    </>
  )
}

// A bet or raise, to any total the server says is open, picked with a slider or typed in. It's a
// bet when nobody has bet this betting round, and the blinds count as bets. When you're too short
// for a full raise, all-in is the only total, so there's nothing to pick.
function Raise({ turn, onMove, raised }: MovesProps) {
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
  )
}
