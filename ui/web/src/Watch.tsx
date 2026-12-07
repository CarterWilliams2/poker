import { watchMatch } from './api.ts'
import { bubblesAt, payoutAt, sweptBets } from './events.ts'
import HandLog from './HandLog.tsx'
import { handLog } from './log.ts'
import { PlaybackControls } from './Playback.tsx'
import type { TableMessage } from './protocol.ts'
import Table from './Table.tsx'
import { useMatch } from './useMatch.tsx'

// Watches a match between bots. The server sends the whole match at once, and the page plays it
// back at a pace you can follow, redrawing the table with each message, with a log of the hand
// beside it. Loading the page starts a new match.
export default function Watch() {
  const { messages, playback, problem } = useMatch(watchMatch)
  const { shown } = playback
  const message = messages[shown]

  return (
    <main className="watch">
      <header>
        <h1>Watch</h1>
        {problem ? (
          <p className="error" role="alert">
            {problem}
          </p>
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
          />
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
