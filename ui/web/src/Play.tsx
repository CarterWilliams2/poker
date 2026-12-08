import { useMemo, useState } from 'react'
import { playGame } from './api.ts'
import { bubblesAt, payoutAt, sweptBets } from './events.ts'
import HandLog from './HandLog.tsx'
import { handLog, ordinal } from './log.ts'
import { PlaybackControls } from './Playback.tsx'
import Moves from './Moves.tsx'
import PlaySetup from './PlaySetup.tsx'
import { YOU, type Move, type PlaySettings, type TableMessage } from './protocol.ts'
import Table from './Table.tsx'
import { useMatch } from './useMatch.tsx'

// The page where you play: first you choose the game, then you play it. Loading the page starts
// over.
export default function Play() {
  const [settings, setSettings] = useState<PlaySettings | null>(null)
  return settings ? <PlayGame settings={settings} /> : <PlaySetup onStart={setSettings} />
}

// Plays a game against bots, chosen by settings, from the seat at the bottom of the table. The
// bots' moves play back at a pace you can follow, and when the playback reaches your turn, buttons
// below the table make your move.
export function PlayGame({ settings }: { settings: PlaySettings }) {
  // The same function for as long as the game goes on, so the game is only started once.
  const open = useMemo(() => playGame(settings), [settings])
  const { messages, playback, problem, refusals, send } = useMatch(open)
  // The turn you last moved on, by the index of its message, the move, and how many moves the
  // server had turned down by then. A move it turns down gives you the buttons back.
  const [moved, setMoved] = useState<{ at: number; move?: Move; refusals: number }>({
    at: -1,
    refusals: 0,
  })
  const { shown } = playback
  const message = messages[shown]
  const refused = moved.at === shown && refusals.length > moved.refusals
  const turn = message?.type === 'your_turn' && (moved.at !== shown || refused) ? message : null

  function move(chosen: Move) {
    send({ type: 'act', ...chosen })
    setMoved({ at: shown, move: chosen, refusals: refusals.length })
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
        {/* Choosing it again, with the same settings and moves, plays the same game. */}
        {messages[0]?.type === 'match_start' && <p className="seed">Seed {messages[0].seed}</p>}
        {message && <PlaybackControls playback={playback} />}
      </header>
      {message && (
        <div className="watch-body">
          <div className="play-table">
            <Table
              table={message.table}
              bubbles={bubblesAt(messages, shown)}
              swept={sweptBets(messages, shown)}
              payout={payoutAt(messages, shown)}
              speed={playback.speed}
            />
            <div className="your-move" role="group" aria-label="Your move">
              {turn && !problem && (
                <Moves
                  turn={turn}
                  onMove={move}
                  raised={refused && moved.move?.action === 'raise' ? moved.move.amount : null}
                />
              )}
              {refused && !problem && (
                <p className="error" role="alert">
                  The server turned that move down: {refusals.at(-1)}
                </p>
              )}
              {message.type === 'match_over' && <p>Reload the page to set up another game.</p>}
            </div>
          </div>
          <HandLog log={handLog(messages, shown)} />
        </div>
      )}
    </main>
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
