import {
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type Ref,
} from 'react'
import { YOU, type Move, type YourTurnMessage } from './protocol.ts'

type MovesProps = {
  turn: YourTurnMessage
  // What the big blind costs, which the raises counted in big blinds go by.
  bigBlind: number
  onMove: (move: Move) => void
  // The total of a raise the server turned down this turn, to start from again.
  raised?: number | null
}

// Whether a key was pressed by itself: not held down, and not part of a browser shortcut or of
// text being composed.
function pressedAlone(event: KeyboardEvent) {
  const { ctrlKey, metaKey, altKey, shiftKey, repeat, isComposing } = event
  return !(ctrlKey || metaKey || altKey || shiftKey || repeat || isComposing)
}

// Whether keys pressed here are for typing or choosing with. The raise slider isn't one of these,
// so you can still fold or call from it.
const takesKeys = (target: EventTarget | null) =>
  target instanceof Element &&
  target.closest(
    'input:not([type="range"], [type="checkbox"], [type="radio"], [type="button"]), ' +
      'textarea, select, [contenteditable]:not([contenteditable="false"])',
  ) !== null

// The moves open to you on your turn: fold, check or call, and a bet or raise when you can make
// one. F, X and C make the first three from anywhere on the page. R only takes you to the raise,
// so it's never made by one key: the arrow keys adjust it and Enter makes it.
export default function Moves({ turn, bigBlind, onMove, raised = null }: MovesProps) {
  const { can_check: canCheck, to_call: toCall } = turn.legal
  const you = turn.table.seats.find((seat) => seat.name === YOU)!
  // The slider, or the all-in button when that's the only raise. Null when no raise is open.
  const raiseControl = useRef<HTMLElement>(null)

  // The keys work only while your moves are on the page, and only for the ones that are open. A
  // layout effect, so they never outlast the buttons they stand for.
  useLayoutEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || !pressedAlone(event) || takesKeys(event.target)) return
      const key = event.key.toLowerCase()
      if (key === 'f') onMove({ action: 'fold' })
      else if (key === 'x' && canCheck) onMove({ action: 'check' })
      else if (key === 'c' && toCall > 0) onMove({ action: 'call' })
      else if (key === 'r' && raiseControl.current) raiseControl.current.focus()
      else return
      event.preventDefault()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  })

  return (
    <>
      <button aria-keyshortcuts="F" title="Press F" onClick={() => onMove({ action: 'fold' })}>
        Fold
      </button>
      {canCheck && (
        <button aria-keyshortcuts="X" title="Press X" onClick={() => onMove({ action: 'check' })}>
          Check
        </button>
      )}
      {toCall > 0 && (
        <button aria-keyshortcuts="C" title="Press C" onClick={() => onMove({ action: 'call' })}>
          {toCall === you.chips ? `Call ${toCall}, all in` : `Call ${toCall}`}
        </button>
      )}
      <Raise
        turn={turn}
        bigBlind={bigBlind}
        onMove={onMove}
        raised={raised}
        controlRef={raiseControl}
      />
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
// one of the usual sizes. Only the last button makes it, or Enter in the slider or the box. It's a
// bet when nobody has bet this betting round, and the blinds count as bets. When you're too short
// for a full raise, all-in is the only total, so there's nothing to pick.
function Raise({
  turn,
  bigBlind,
  onMove,
  raised,
  controlRef,
}: MovesProps & { controlRef: Ref<HTMLElement> }) {
  const { min_raise_to: least, max_raise_to: most } = turn.legal
  const [typed, setTyped] = useState(String(raised ?? least))
  if (least === null || most === null) return null

  const verb = turn.table.seats.some((seat) => seat.bet > 0) ? 'Raise to' : 'Bet'
  const raise = (amount: number) => onMove({ action: 'raise', amount })
  if (least === most) {
    return (
      <button
        ref={controlRef as Ref<HTMLButtonElement>}
        aria-keyshortcuts="R"
        title="Press R, then Enter"
        onClick={() => raise(most)}
      >
        All in {most}
      </button>
    )
  }

  const amount = Number(typed)
  const inRange =
    typed.trim() !== '' && Number.isInteger(amount) && amount >= least && amount <= most
  // Out of range, the box goes back to the nearest total that isn't once you leave it.
  const settle = () => {
    const near = Number.isFinite(amount) && typed.trim() !== '' ? Math.round(amount) : least
    setTyped(String(Math.min(most, Math.max(least, near))))
  }
  const confirm = (event: ReactKeyboardEvent) => {
    if (event.key !== 'Enter' || !pressedAlone(event.nativeEvent) || !inRange) return
    event.preventDefault()
    raise(amount)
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
          ref={controlRef as Ref<HTMLInputElement>}
          type="range"
          aria-keyshortcuts="R"
          title="Press R, then the arrow keys and Enter"
          aria-label={`${verb}, from ${least} to ${most}`}
          min={least}
          max={most}
          step={1}
          value={inRange ? amount : least}
          onChange={(event) => setTyped(event.target.value)}
          onKeyDown={confirm}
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
          onKeyDown={confirm}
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
