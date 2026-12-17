import { useEffect, useMemo, useRef, useState } from 'react'
import { watchMatch } from './api.ts'
import ErrorNotice from './ErrorNotice.tsx'
import { bubblesAt, payoutAt, sweptBets } from './events.ts'
import HandLog from './HandLog.tsx'
import { handLog } from './log.ts'
import { PlaybackControls } from './Playback.tsx'
import type { TableMessage } from './protocol.ts'
import Standings from './Standings.tsx'
import Table from './Table.tsx'
import { useMatch } from './useMatch.tsx'

// Watches a match between bots. Loading the page starts a new match, and each rematch starts
// another, afresh, with the seed it asks for or a new one. So does starting over when a match can't
// go on.
export default function Watch() {
  const [match, setMatch] = useState<{ number: number; seed?: number }>({ number: 0 })
  return (
    <WatchMatch
      key={match.number}
      seed={match.seed}
      rematch={match.number > 0}
      onRematch={(seed) => setMatch({ number: match.number + 1, seed })}
    />
  )
}

type WatchMatchProps = {
  seed?: number
  // Whether this match comes after another, which puts you on the page's heading, since the button
  // you chose it with has gone.
  rematch: boolean
  onRematch: (seed?: number) => void
}

// One match. The server sends it all at once, and the page plays it back at a pace you can follow,
// redrawing the table with each message, with a log of the hand beside it, and the standings over
// the table at the end.
function WatchMatch({ seed, rematch, onRematch }: WatchMatchProps) {
  // The same function for as long as the match goes on, so the match is only started once.
  const open = useMemo(() => watchMatch(seed === undefined ? {} : { seed }), [seed])
  const { messages, playback, problem } = useMatch(open)
  const { shown } = playback
  const message = messages[shown]
  const heading = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (rematch) heading.current!.focus()
  }, [])

  return (
    <main className="watch">
      <header>
        <h1 tabIndex={-1} ref={heading}>Watch</h1>
        {problem ? (
          // Without the seed, so a match that crashed the server doesn't just crash it again.
          <ErrorNotice action="Start over" onAction={() => onRematch()}>
            {problem}
          </ErrorNotice>
        ) : (
          <p>{progress(message)}</p>
        )}
        {message && <PlaybackControls playback={playback} />}
      </header>
      {message && (
        <div className="watch-body">
          <Table
            table={message.table}
            bubbles={bubblesAt(messages, shown)}
            swept={sweptBets(messages, shown)}
            payout={payoutAt(messages, shown)}
            speed={playback.speed}
          >
            {message.type === 'match_over' && (
              <Standings
                standings={message.standings}
                seed={messages[0].type === 'match_start' ? messages[0].seed : null}
                onRematch={onRematch}
              />
            )}
          </Table>
          <HandLog log={handLog(messages, shown)} />
        </div>
      )}
    </main>
  )
}

function progress(message: TableMessage | undefined) {
  if (message?.type === 'match_over') {
    const { hands_played: hands } = message
    return `Match over after ${hands} ${hands === 1 ? 'hand' : 'hands'}`
  }
  return message && message.table.hand > 0 ? `Hand ${message.table.hand}` : 'Starting the match…'
}
