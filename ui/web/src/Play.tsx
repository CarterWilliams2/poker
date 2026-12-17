import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { playGame } from './api.ts'
import ErrorNotice from './ErrorNotice.tsx'
import { bubblesAt, listOf, nextToAct, payoutAt, sweptBets } from './events.ts'
import HandHistory from './HandHistory.tsx'
import HandLog from './HandLog.tsx'
import { biggestPot, handLog, handResult, ordinal, type HandResult } from './log.ts'
import { PlaybackControls } from './Playback.tsx'
import Moves from './Moves.tsx'
import PlaySetup from './PlaySetup.tsx'
import StartingHand from './StartingHand.tsx'
import Standings, { Place, sharedPlaces } from './Standings.tsx'
import { YOU, type Move, type PlaySettings, type Standing, type TableMessage } from './protocol.ts'
import Table from './Table.tsx'
import { useMatch } from './useMatch.tsx'

// The page where you play: first you choose the game, then you play it, as many times as you ask
// for a rematch. Loading the page starts over, and so does the button for it when a game can't go
// on.
export default function Play() {
  const [settings, setSettings] = useState<PlaySettings | null>(null)
  const [games, setGames] = useState(0)
  const [startedOver, setStartedOver] = useState(false)
  if (!settings) return <PlaySetup onStart={setSettings} startedOver={startedOver} />
  // A rematch keeps everything you chose but the seed, which it gives or leaves to the server.
  return (
    <PlayGame
      key={games}
      settings={settings}
      rematch={games > 0}
      onRematch={(seed) => {
        setSettings({ ...settings, seed })
        setGames(games + 1)
      }}
      onStartOver={() => {
        setSettings(null)
        setGames(0)
        setStartedOver(true)
      }}
    />
  )
}

// Playing stops between hands, before each hand dealt after another, to show how that one went.
// The last hand goes straight on to the end of the game.
function betweenHands(messages: TableMessage[], index: number) {
  return index > 0 && messages[index].type === 'hand_start' && messages[index - 1].table.hand > 0
}

// How long a hand's result stays up when the next hand comes by itself, in milliseconds at normal
// speed: long enough to read each line.
export const resultPause = (result: HandResult) => 1500 + 500 * (result.lines.length + 1)

type PlayGameProps = {
  settings: PlaySettings
  // Whether this game is a rematch, which puts you on the row for your moves, since the standings
  // you were on have gone.
  rematch?: boolean
  onRematch?: (seed?: number) => void
  // Goes back to choosing a game, when this one can't go on.
  onStartOver?: () => void
}

// Plays a game against bots, chosen by settings, from the seat at the bottom of the table. The
// bots' moves play back at a pace you can follow, and when the playback reaches your turn, buttons
// below the table make your move. After each hand, how it went shows over the table until you
// choose the next hand, or for a few seconds with Auto-continue on. At the end, the standings show
// over the table, with buttons for a rematch.
export function PlayGame({
  settings,
  rematch = false,
  onRematch = () => {},
  onStartOver = () => {},
}: PlayGameProps) {
  // The same function for as long as the game goes on, so the game is only started once.
  const open = useMemo(() => playGame(settings), [settings])
  const { messages, playback, problem, refusals, send } = useMatch(open, betweenHands)
  // The turn you last moved on, by the index of its message, the move, and how many moves the
  // server had turned down by then. A move it turns down gives you the buttons back.
  const [moved, setMoved] = useState<{ at: number; move?: Move; refusals: number }>({
    at: -1,
    refusals: 0,
  })
  const [autoContinue, setAutoContinue] = useState(false)
  const { shown, held, paused, speed } = playback
  const message = messages[shown]
  const refused = moved.at === shown && refusals.length > moved.refusals
  const turn = message?.type === 'your_turn' && (moved.at !== shown || refused) ? message : null
  // Once you've moved, or the game can't go on, it isn't your turn any more.
  const yourTurn = turn !== null && !problem
  // Whose turn the table shows.
  const toAct =
    message && (message.type !== 'your_turn' || yourTurn) ? nextToAct(messages, shown) : null
  // Between hands, how the one that's just ended went.
  const result = held ? handResult(messages, shown) : null
  const resultId = useId()
  // Where your moves and the Next hand button go. When the button you're on is about to go, you're
  // put here rather than nowhere, so the next Tab finds the buttons that come after it.
  const yourMove = useRef<HTMLDivElement>(null)
  const nextHand = useRef<HTMLButtonElement>(null)
  // When the result came up, so a change of speed doesn't start Auto-continue's wait over.
  const resultSince = useRef(0)
  // What a screen reader hears when it's your turn, or when a result comes up while you're busy
  // elsewhere on the page.
  const [announcement, setAnnouncement] = useState('')

  function move(chosen: Move) {
    send({ type: 'act', ...chosen })
    setMoved({ at: shown, move: chosen, refusals: refusals.length })
    yourMove.current!.focus()
  }

  function toNextHand() {
    if (yourMove.current!.contains(document.activeElement)) yourMove.current!.focus()
    playback.goOn()
  }

  // The row for your moves only comes with the table, once the game has started.
  useEffect(() => {
    if (rematch && message) yourMove.current!.focus()
  }, [Boolean(message)])

  // A hand's result takes you to Next hand, which reads it out. If you're busy elsewhere on the
  // page, it's announced instead.
  useEffect(() => {
    if (!result) {
      setAnnouncement(yourTurn ? 'Your turn.' : '')
      return
    }
    resultSince.current = Date.now()
    const active = document.activeElement
    if (active === document.body || active === yourMove.current) nextHand.current!.focus()
    else setAnnouncement(announce(result, autoContinue))
  }, [held, shown, yourTurn])

  // With Auto-continue on, the next hand comes by itself once there's been time to read the result.
  // Time it has already been up counts, the way it does for each message in usePlayback.
  useEffect(() => {
    if (!result || !autoContinue || paused) return
    const wait = resultPause(result) / speed - (Date.now() - resultSince.current)
    const timer = setTimeout(toNextHand, Math.max(0, wait))
    return () => clearTimeout(timer)
  }, [held, shown, autoContinue, paused, speed])

  return (
    <main className="play">
      <header>
        <h1>Play</h1>
        {problem ? (
          <ErrorNotice action="Start over" onAction={onStartOver}>
            {problem}
          </ErrorNotice>
        ) : (
          <p>{progress(message)}</p>
        )}
        {/* Choosing it again, with the same settings and moves, plays the same game. */}
        {messages[0]?.type === 'match_start' && <p className="seed">Seed {messages[0].seed}</p>}
        {message && <PlaybackControls playback={playback} />}
        {message && (
          <label className="auto-continue">
            <input
              type="checkbox"
              checked={autoContinue}
              onChange={(event) => setAutoContinue(event.target.checked)}
            />
            Auto-continue
          </label>
        )}
      </header>
      {message && (
        <div className="watch-body">
          <div className="play-table">
            <Table
              table={message.table}
              bubbles={bubblesAt(messages, shown)}
              swept={sweptBets(messages, shown)}
              payout={payoutAt(messages, shown)}
              toAct={toAct}
              paused={paused}
              speed={speed}
            >
              {result && <ResultOverlay id={resultId} result={result} />}
              {message.type === 'match_over' && (
                <Standings
                  standings={message.standings}
                  seed={messages[0].type === 'match_start' ? messages[0].seed : null}
                  onRematch={onRematch}
                >
                  <GameFigures
                    standings={message.standings}
                    hands={message.hands_played}
                    messages={messages}
                  />
                </Standings>
              )}
            </Table>
            <StartingHand messages={messages} index={shown} />
            <div
              className="your-move"
              role="group"
              aria-label="Your move"
              tabIndex={-1}
              ref={yourMove}
            >
              {turn && !problem && (
                <Moves
                  turn={turn}
                  bigBlind={settings.big_blind}
                  onMove={move}
                  raised={refused && moved.move?.action === 'raise' ? moved.move.amount : null}
                />
              )}
              {refused && !problem && (
                <p className="error" role="alert">
                  The server turned that move down: {refusals.at(-1)}
                </p>
              )}
              {result && (
                <button ref={nextHand} aria-describedby={resultId} onClick={toNextHand}>
                  Next hand
                </button>
              )}
              {message.type === 'match_over' && <p>Reload the page to set up a different game.</p>}
            </div>
          </div>
          <HandLog log={handLog(messages, shown)} />
        </div>
      )}
      {message && <HandHistory messages={messages} shown={shown} held={held} />}
      {/* Always on the page, so that what's put in it is read out. */}
      <p role="status" className="visually-hidden">
        {announcement}
      </p>
    </main>
  )
}

// How the hand that's just ended went, over the middle of the table: who won what, chips that went
// back, players who ran out, and what it did to your chips.
function ResultOverlay({ id, result }: { id: string; result: HandResult }) {
  const titleId = useId()
  return (
    <section id={id} className="hand-result" aria-labelledby={titleId}>
      <h2 id={titleId}>Hand {result.hand}</h2>
      <ul>
        {result.lines.map((line, index) => (
          <li key={index}>{line}</li>
        ))}
      </ul>
      {result.you && <p className="net">{yourNet(result.you)}</p>}
    </section>
  )
}

type GameFiguresProps = {
  standings: Standing[]
  hands: number
  messages: TableMessage[]
}

// How your game went, at the top of the standings: where you finished, how many hands it lasted,
// and the biggest pot, from biggestPot.
function GameFigures({ standings, hands, messages }: GameFiguresProps) {
  const you = sharedPlaces(standings).find((standing) => standing.name === YOU)!
  const biggest = biggestPot(messages)
  return (
    <dl className="game-figures">
      <div>
        <dt>Your place</dt>
        <dd>
          <Place place={you.place} tied={you.tied} />
        </dd>
      </div>
      <div>
        <dt>Hands played</dt>
        <dd>{hands}</dd>
      </div>
      {biggest && (
        <div>
          <dt>Biggest pot</dt>
          <dd>{biggest.amount}</dd>
          <dd className="pot-detail">
            Hand {biggest.hand}, won by {wonBy(biggest.winners)}
          </dd>
        </div>
      )}
    </dl>
  )
}

// Who won the biggest pot, keeping to two names so a pot split many ways doesn't make the standings
// taller: "Tuned 3 and You", or "Random 2 and 5 others".
export function wonBy(winners: string[]) {
  return winners.length > 2 ? `${winners[0]} and ${winners.length - 1} others` : listOf(winners)
}

// "Hand 3 over. Tuned 2 wins 6 with a Pair. Down 2 this hand: you have 98 chips. Next hand is
// below the table."
function announce(result: HandResult, autoContinue: boolean) {
  const said = [`Hand ${result.hand} over.`, ...result.lines.map((line) => `${line}.`)]
  if (result.you) said.push(yourNet(result.you))
  if (!autoContinue) said.push('Next hand is below the table.')
  return said.join(' ')
}

// "Up 12 this hand: you have 112 chips."
export function yourNet({ chips, net }: { chips: number; net: number }) {
  const change = net > 0 ? `Up ${net}` : net < 0 ? `Down ${-net}` : 'Even'
  return `${change} this hand: you have ${chips} ${chips === 1 ? 'chip' : 'chips'}.`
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
