import { useEffect, useId, useState, type FormEvent } from 'react'
import { fetchBots, type Bot } from './api.ts'
import { YOU, type PlaySettings } from './protocol.ts'
import { NO_SERVER } from './useMatch.tsx'

// Who you play against until you choose otherwise, the same as the server's own defaults.
const DEFAULT_OPPONENTS = ['tuned', 'calling', 'random']
// A table seats 2 to 8 players, you and 1 to 7 bots.
const MOST_OPPONENTS = 7

type SetupProps = { onStart: (settings: PlaySettings) => void }

// Chooses a game against bots: who sits in each seat, including you, the chips and blinds, and a
// seed to play a game again. The bots to choose from are the engine's, from the server.
export default function PlaySetup({ onStart }: SetupProps) {
  const [bots, setBots] = useState<Bot[] | null>(null)
  const [failed, setFailed] = useState(false)
  // The bots in seat order, leaving out yours.
  const [opponents, setOpponents] = useState<string[]>([])
  const [seat, setSeat] = useState(1)
  // What's typed in each box, which may not be a number yet.
  const [chips, setChips] = useState('100')
  const [smallBlind, setSmallBlind] = useState('1')
  const [bigBlind, setBigBlind] = useState('2')
  const [seed, setSeed] = useState('')
  const seatBox = useId()

  useEffect(() => {
    // Drops the answer if the page has gone by the time it comes.
    let current = true
    fetchBots()
      .then((found) => {
        if (!current) return
        const names = found.map((bot) => bot.name)
        const chosen = DEFAULT_OPPONENTS.filter((name) => names.includes(name))
        setBots(found)
        setOpponents(chosen.length > 0 ? chosen : names.slice(0, 1))
      })
      .catch(() => {
        if (current) setFailed(true)
      })
    return () => {
      current = false
    }
  }, [])

  const settings = {
    chips: wholeNumber(chips, 1),
    small_blind: wholeNumber(smallBlind, 1),
    big_blind: wholeNumber(bigBlind, 1),
    seed: seed.trim() === '' ? undefined : wholeNumber(seed, 0),
  }
  const problems = [
    settings.chips === null && 'Chips must be a whole number, 1 or more.',
    settings.small_blind === null && 'The small blind must be a whole number, 1 or more.',
    settings.big_blind === null && 'The big blind must be a whole number, 1 or more.',
    settings.small_blind !== null &&
      settings.big_blind !== null &&
      settings.small_blind > settings.big_blind &&
      "The small blind can't be more than the big blind.",
    settings.seed === null && 'The seed must be a whole number, 0 or more, or left empty.',
  ].filter((problem) => problem !== false)

  function remove(at: number) {
    setOpponents(opponents.filter((_, index) => index !== at))
    // Everyone else keeps their place around you, so a bot going from in front of you moves you
    // up a seat.
    if (at < seat - 1) setSeat(seat - 1)
  }

  function start(event: FormEvent) {
    event.preventDefault()
    const { chips, small_blind, big_blind, seed } = settings
    if (problems.length > 0 || chips === null || small_blind === null || big_blind === null) {
      return
    }
    onStart({
      opponents,
      seat,
      chips,
      small_blind,
      big_blind,
      ...(seed === undefined || seed === null ? {} : { seed }),
    })
  }

  return (
    <main className="play">
      <header>
        <h1>Play</h1>
        {failed ? (
          <p className="error" role="alert">
            {NO_SERVER}
          </p>
        ) : (
          <p>{bots ? 'Choose your game.' : 'Finding the bots…'}</p>
        )}
      </header>
      {bots && (
        <form className="play-setup" aria-label="Your game" onSubmit={start}>
          <fieldset className="setup-panel">
            <legend>Seats</legend>
            <p className="setup-hint">
              Seat 1 has the button in the first hand, and play goes round in seat order.
            </p>
            <ol className="setup-seats">
              {Array.from({ length: opponents.length + 1 }, (_, index) => {
                const number = index + 1
                if (number === seat) {
                  return (
                    <li key={number} className="setup-you">
                      {YOU}
                    </li>
                  )
                }
                // Where this seat's bot is in opponents, which leaves out your seat.
                const at = number < seat ? index : index - 1
                const bot = bots.find((bot) => bot.name === opponents[at])
                return (
                  <li key={number}>
                    <select
                      aria-label={`Seat ${number}`}
                      value={opponents[at]}
                      onChange={(event) => setOpponents(opponents.with(at, event.target.value))}
                    >
                      {bots.map((choice) => (
                        <option key={choice.name} value={choice.name}>
                          {botName(choice.name)}
                        </option>
                      ))}
                    </select>
                    <span className="setup-description">{bot?.description}</span>
                    <button
                      type="button"
                      className="setup-quiet"
                      aria-label={`Remove seat ${number}`}
                      disabled={opponents.length === 1}
                      onClick={() => remove(at)}
                    >
                      Remove
                    </button>
                  </li>
                )
              })}
            </ol>
            <div className="setup-row">
              <button
                type="button"
                className="setup-quiet"
                disabled={opponents.length === MOST_OPPONENTS}
                onClick={() => setOpponents([...opponents, bots[0].name])}
              >
                Add an opponent
              </button>
              <span>
                <label htmlFor={seatBox}>Your seat</label>{' '}
                <select
                  id={seatBox}
                  value={seat}
                  onChange={(event) => setSeat(Number(event.target.value))}
                >
                  {Array.from({ length: opponents.length + 1 }, (_, index) => (
                    <option key={index} value={index + 1}>
                      {index + 1}
                    </option>
                  ))}
                </select>
              </span>
            </div>
          </fieldset>
          <fieldset className="setup-panel setup-numbers">
            <legend>Chips</legend>
            <NumberBox label="Chips each" least={1} value={chips} onChange={setChips} />
            <div className="setup-pair">
              <NumberBox
                label="Small blind"
                least={1}
                value={smallBlind}
                onChange={setSmallBlind}
              />
              <NumberBox label="Big blind" least={1} value={bigBlind} onChange={setBigBlind} />
            </div>
            <NumberBox label="Seed" least={0} value={seed} onChange={setSeed} placeholder="Any" />
            <p className="setup-hint">The same seed and the same moves play the same game again.</p>
            {problems.length > 0 && (
              <ul className="setup-problems" aria-label="Problems">
                {problems.map((problem) => (
                  <li key={problem}>{problem}</li>
                ))}
              </ul>
            )}
            <button type="submit" disabled={problems.length > 0}>
              Start the game
            </button>
          </fieldset>
        </form>
      )}
    </main>
  )
}

type NumberBoxProps = {
  label: string
  least: number
  value: string
  onChange: (value: string) => void
  placeholder?: string
}

// A box for a whole number, with its label above it.
function NumberBox({ label, least, value, onChange, placeholder }: NumberBoxProps) {
  const id = useId()
  return (
    <div className="setup-field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        min={least}
        step={1}
        placeholder={placeholder}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  )
}

// What's typed in a box as a whole number of at least least, or null when it isn't one.
function wholeNumber(text: string, least: number) {
  const number = Number(text)
  return text.trim() !== '' && Number.isSafeInteger(number) && number >= least ? number : null
}

// A bot's name as the table shows it, like "Tuned".
const botName = (name: string) => name[0].toUpperCase() + name.slice(1)
