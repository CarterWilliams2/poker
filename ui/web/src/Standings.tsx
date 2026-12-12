import { useEffect, useId, useRef } from 'react'
import { ordinal } from './log.ts'
import { YOU, type Standing } from './protocol.ts'

type StandingsProps = {
  // Everyone from first to last, as match_over lists them.
  standings: Standing[]
  // The seed the match was played with, from match_start, if it has arrived.
  seed: number | null
  // Starts the same match again, with the seed given, or a new one from the server without one.
  onRematch: (seed?: number) => void
}

// Where everyone finished, over the middle of the table once the match is over, with buttons to
// play it again. The order is the server's: players out in the same hand are in the order it gives
// them, which this doesn't second-guess. You're taken to it when it comes up.
export default function Standings({ standings, seed, onRematch }: StandingsProps) {
  const titleId = useId()
  const box = useRef<HTMLElement>(null)

  useEffect(() => box.current!.focus(), [])

  return (
    <section className="standings" aria-labelledby={titleId} tabIndex={-1} ref={box}>
      <h2 id={titleId}>Standings</h2>
      <table>
        <thead>
          <tr>
            <th scope="col">Place</th>
            <th scope="col">Player</th>
            <th scope="col">Chips</th>
          </tr>
        </thead>
        <tbody>
          {sharedPlaces(standings).map(({ name, chips, place, tied }) => (
            <tr key={name} className={name === YOU ? 'you' : undefined}>
              <td>
                {tied && (
                  <>
                    <span className="visually-hidden">Tied for </span>
                    <span aria-hidden="true">=</span>
                  </>
                )}
                {ordinal(place)}
              </td>
              <th scope="row">{name}</th>
              <td>{chips > 0 ? chips : 'Out'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="rematch">
        <button onClick={() => onRematch()}>Rematch</button>
        {seed !== null && <button onClick={() => onRematch(seed)}>Replay seed {seed}</button>}
      </div>
      <p className="rematch-note">
        A rematch deals new cards. A replay deals the same ones again.
      </p>
    </section>
  )
}

// The standings with the place each player is shown in. Players still in with the same chips, which
// a hand limit can leave, haven't been separated, so they share the place of the first of them. The
// server lists them in seat order. Players who ran out keep their own places.
export function sharedPlaces(standings: Standing[]) {
  return standings.map((standing) => {
    const level = standings.filter((other) => standing.chips > 0 && other.chips === standing.chips)
    return {
      ...standing,
      place: Math.min(standing.place, ...level.map((other) => other.place)),
      tied: level.length > 1,
    }
  })
}
