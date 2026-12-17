import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { fetchBots, type Bot } from './api.ts'
import ErrorNotice, { NO_SERVER } from './ErrorNotice.tsx'
import { YOU, type PlaySettings } from './protocol.ts'

// Who you play against until you choose otherwise, the same as the server's own defaults.
const DEFAULT_OPPONENTS = ['tuned', 'calling', 'random']
// A table seats 2 to 8 players, you and 1 to 7 bots.
const MOST_OPPONENTS = 7
// The most chips each player can start with, and the biggest blind, the same as the server takes.
// Every chip at a full table then still adds up exactly in JavaScript.
const MOST_CHIPS = 1_000_000_000

// The boxes for numbers, and something wrong with what's in them, said about some of them.
type Box = 'chips' | 'smallBlind' | 'bigBlind' | 'seed'
type Problem = { text: string; boxes: Box[] }

type SetupProps = {
  onStart: (settings: PlaySettings) => void
  // Whether you're here after a game that couldn't go on, which puts you on the page's heading,
  // since the button that brought you here has gone.
  startedOver?: boolean
}

// Chooses a game against bots: who sits in each seat, including you, the chips and blinds, and a
// seed to play a game again. The bots to choose from are the engine's, from the server.
export default function PlaySetup({ onStart, startedOver = false }: SetupProps) {
  const [bots, setBots] = useState<Bot[] | null>(null)
  const [failed, setFailed] = useState(false)
  // How many times you've asked to try again.
  const [attempt, setAttempt] = useState(0)
  // The bots in seat order, leaving out yours.
  const [opponents, setOpponents] = useState<string[]>([])
  const [seat, setSeat] = useState(1)
  // What's typed in each box, which may not be a number yet.
  const [chips, setChips] = useState('100')
  const [smallBlind, setSmallBlind] = useState('1')
  const [bigBlind, setBigBlind] = useState('2')
  const [seed, setSeed] = useState('')
  const seatBox = useId()
  const problemId = useId()
  // The controls focus can be sent to, and where to send it once the seats are drawn again,
  // when the control it was on has gone or been turned off.
  const numberBoxes = useRef<Partial<Record<Box, HTMLInputElement | null>>>({})
  const botBoxes = useRef<(HTMLSelectElement | null)[]>([])
  const removeButtons = useRef<(HTMLButtonElement | null)[]>([])
  const addButton = useRef<HTMLButtonElement | null>(null)
  const nextFocus = useRef<(() => HTMLElement | null) | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (startedOver) heading.current!.focus()
  }, [])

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
  }, [attempt])

  function tryAgain() {
    setFailed(false)
    setAttempt(attempt + 1)
    // The button is about to go.
    heading.current!.focus()
  }

  // Once the seats are drawn again, sends focus where the change to them said to.
  useEffect(() => {
    nextFocus.current?.()?.focus()
    nextFocus.current = null
  })

  const settings = {
    chips: wholeNumber(chips, 1, MOST_CHIPS),
    small_blind: wholeNumber(smallBlind, 1, MOST_CHIPS),
    big_blind: wholeNumber(bigBlind, 1, MOST_CHIPS),
    seed: seed.trim() === '' ? undefined : wholeNumber(seed, 0, Number.MAX_SAFE_INTEGER),
  }
  const most = MOST_CHIPS.toLocaleString('en')
  const problems = [
    settings.chips === null && {
      text: `Chips: a whole number from 1 to ${most}.`,
      boxes: ['chips'],
    },
    settings.small_blind === null && {
      text: `Small blind: a whole number from 1 to ${most}.`,
      boxes: ['smallBlind'],
    },
    settings.big_blind === null && {
      text: `Big blind: a whole number from 1 to ${most}.`,
      boxes: ['bigBlind'],
    },
    settings.small_blind !== null &&
      settings.big_blind !== null &&
      settings.small_blind > settings.big_blind && {
        text: "The small blind can't be more than the big blind.",
        boxes: ['smallBlind', 'bigBlind'],
      },
    settings.seed === null && {
      text: 'Seed: a whole number from 0 up, or left empty.',
      boxes: ['seed'],
    },
  ].filter((problem): problem is Problem => problem !== false)
  // The problems said about a box, by the ids of their lines in the list.
  const problemsWith = (box: Box) =>
    problems.flatMap((problem, index) =>
      problem.boxes.includes(box) ? [`${problemId}-${index}`] : [],
    )
  const numberBox = (box: Box) => ({
    problems: problemsWith(box),
    inputRef: (input: HTMLInputElement | null) => {
      numberBoxes.current[box] = input
    },
  })

  function remove(at: number) {
    const left = opponents.length - 1
    setOpponents(opponents.filter((_, index) => index !== at))
    // Everyone else keeps their place around you, so a bot going from in front of you moves you
    // up a seat.
    if (at < seat - 1) setSeat(seat - 1)
    // Focus goes on to the next bot's Remove button, or to adding one when there's no next bot or
    // the last one can't be removed.
    nextFocus.current = () =>
      left > 1 && at < left ? removeButtons.current[at] : addButton.current
  }

  function add(bot: string) {
    setOpponents([...opponents, bot])
    // Adding the last bot there's room for turns this button off, so focus goes to choosing it.
    if (opponents.length + 1 === MOST_OPPONENTS) {
      nextFocus.current = () => botBoxes.current[opponents.length]
    }
  }

  function start(event: FormEvent) {
    event.preventDefault()
    if (problems.length > 0) {
      // Takes you to the first box to put right, which says what's wrong with it.
      numberBoxes.current[problems[0].boxes[0]]?.focus()
      return
    }
    // Always there when there are no problems, which the type checker can't tell.
    const { chips, small_blind, big_blind, seed } = settings
    if (chips === null || small_blind === null || big_blind === null) return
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
        <h1 tabIndex={-1} ref={heading}>Play</h1>
        {failed ? (
          <ErrorNotice action="Try again" onAction={tryAgain}>
            {NO_SERVER}
          </ErrorNotice>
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
                      ref={(select) => {
                        botBoxes.current[at] = select
                      }}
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
                      ref={(button) => {
                        removeButtons.current[at] = button
                      }}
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
                ref={addButton}
                type="button"
                className="setup-quiet"
                disabled={opponents.length === MOST_OPPONENTS}
                onClick={() => add(bots[0].name)}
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
            <NumberBox
              label="Chips each"
              value={chips}
              onChange={setChips}
              {...numberBox('chips')}
            />
            <div className="setup-pair">
              <NumberBox
                label="Small blind"
                value={smallBlind}
                onChange={setSmallBlind}
                {...numberBox('smallBlind')}
              />
              <NumberBox
                label="Big blind"
                value={bigBlind}
                onChange={setBigBlind}
                {...numberBox('bigBlind')}
              />
            </div>
            <NumberBox
              label="Seed"
              value={seed}
              onChange={setSeed}
              placeholder="Any"
              {...numberBox('seed')}
            />
            <p className="setup-hint">The same seed and the same moves play the same game again.</p>
            {problems.length > 0 && (
              <ul className="setup-problems" aria-label="Problems">
                {problems.map((problem, index) => (
                  <li key={problem.text} id={`${problemId}-${index}`}>
                    {problem.text}
                  </li>
                ))}
              </ul>
            )}
            {/* Never turned off, so it can always be reached, and pressing it with something
                wrong takes you to it. */}
            <button type="submit">Start the game</button>
          </fieldset>
        </form>
      )}
    </main>
  )
}

type NumberBoxProps = {
  label: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  // The ids of what's said to be wrong with it, if anything.
  problems: string[]
  inputRef: (input: HTMLInputElement | null) => void
}

// A box for a whole number, with its label above it. A box with something wrong is marked so,
// and described by what's wrong. It's a text box, which keeps whatever is typed: a number box
// hands over text it can't read, like 5e, as nothing at all, which for the seed means any.
function NumberBox({ label, value, onChange, placeholder, problems, inputRef }: NumberBoxProps) {
  const id = useId()
  return (
    <div className="setup-field">
      <label htmlFor={id}>{label}</label>
      <input
        ref={inputRef}
        id={id}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        placeholder={placeholder}
        value={value}
        aria-invalid={problems.length > 0 || undefined}
        aria-describedby={problems.length > 0 ? problems.join(' ') : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  )
}

// What's typed in a box as a whole number from least to most, or null when it isn't one. Only
// digits count, so 1e3, 0x10 and 2.0 don't.
function wholeNumber(text: string, least: number, most: number) {
  if (!/^\d+$/.test(text.trim())) return null
  const number = Number(text)
  return Number.isSafeInteger(number) && number >= least && number <= most ? number : null
}

// A bot's name as the table shows it, like "Tuned".
const botName = (name: string) => name[0].toUpperCase() + name.slice(1)
