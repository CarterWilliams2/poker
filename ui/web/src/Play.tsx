import { useState } from 'react'
import { playGame } from './api.ts'
import { bubblesAt, sweptBets } from './events.ts'
import HandLog from './HandLog.tsx'
import { handLog, ordinal } from './log.ts'
import { PlaybackControls } from './Playback.tsx'
import { YOU, type Move, type TableMessage, type YourTurnMessage } from './protocol.ts'
import Table from './Table.tsx'
import { useMatch } from './useMatch.tsx'

// Plays a game against bots, from the seat at the bottom of the table. The bots' moves play back
// at a pace you can follow, and when the playback reaches your turn, buttons below the table make
// your move. Loading the page starts a new game.
export default function Play() {
  const { messages, playback, problem, refusals, send } = useMatch(playGame)
  // The turn you last moved on, by the index of its message, and how many moves the server had
  // turned down by then. A move it turns down gives you the buttons back.
  const [moved, setMoved] = useState({ at: -1, refusals: 0 })
  const { shown } = playback
  const message = messages[shown]
  const refused = moved.at === shown && refusals.length > moved.refusals
  const turn = message?.type === 'your_turn' && (moved.at !== shown || refused) ? message : null

  function move(action: Move) {
    send({ type: 'act', action })
    setMoved({ at: shown, refusals: refusals.length })
  }

  return (
    <main className="play">
      <header>
        <h1>Play</h1>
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
          <div className="play-table">
            <Table
              table={message.table}
              bubbles={bubblesAt(messages, shown)}
              swept={sweptBets(messages[shown - 1]?.table, message.table)}
              speed={playback.speed}
            />
            <div className="your-move" role="group" aria-label="Your move">
              {turn && !problem && <Moves turn={turn} onMove={move} />}
              {refused && !problem && (
                <p className="error" role="alert">
                  The server turned that move down: {refusals.at(-1)}
                </p>
              )}
              {message.type === 'match_over' && <p>Reload the page to play again.</p>}
            </div>
          </div>
          <HandLog log={handLog(messages, shown)} />
        </div>
      )}
    </main>
  )
}

// The buttons for the moves open to you: fold, and then check or call.
function Moves({ turn, onMove }: { turn: YourTurnMessage; onMove: (action: Move) => void }) {
  const { can_check: canCheck, to_call: toCall } = turn.legal
  const you = turn.table.seats.find((seat) => seat.name === YOU)!
  return (
    <>
      <button onClick={() => onMove('fold')}>Fold</button>
      {canCheck && <button onClick={() => onMove('check')}>Check</button>}
      {toCall > 0 && (
        <button onClick={() => onMove('call')}>
          {toCall === you.chips ? `Call ${toCall}, all in` : `Call ${toCall}`}
        </button>
      )}
    </>
  )
}

function progress(message: TableMessage | undefined) {
  if (message?.type === 'match_over') {
    const { hands_played: hands, standings } = message
    const after = `after ${hands} ${hands === 1 ? 'hand' : 'hands'}`
    const { place } = standings.find((entry) => entry.name === YOU)!
    return place === 1 ? `You won ${after}` : `You finished ${ordinal(place)} ${after}`
  }
  if (message?.type === 'your_turn') return `Hand ${message.table.hand}: your turn`
  return message && message.table.hand > 0 ? `Hand ${message.table.hand}` : 'Starting the game…'
}
