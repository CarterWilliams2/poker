import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { fetchBots, type Bot } from './api.ts'
import PlaySetup from './PlaySetup.tsx'

// The bots the server lists, the way /api/bots does, in its order.
const BOTS: Bot[] = [
  { name: 'random', description: 'Picks any legal move at random.' },
  { name: 'calling', description: 'Calls every bet and never raises or folds.' },
  { name: 'aggressive', description: 'Raises the size of the pot whenever it can.' },
  { name: 'tuned', description: 'Bets on how strong its hand is, with tuned settings.' },
]

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

// Opens the form with the server listing bots, and waits for them. Returns what it starts with.
async function setUp(bots: Bot[] = BOTS) {
  const fetch = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => bots })
  vi.stubGlobal('fetch', fetch)
  const onStart = vi.fn()
  render(<PlaySetup onStart={onStart} />)
  await screen.findByRole('form', { name: 'Your game' })
  expect(fetch).toHaveBeenCalledWith('/api/bots')
  return onStart
}

// Each seat in order: You, or the bot chosen for it.
const seats = () =>
  within(screen.getByRole('group', { name: 'Seats' }))
    .getAllByRole('listitem')
    .map((seat) => seat.querySelector('select')?.value ?? seat.textContent)
const seatBox = (number: number) =>
  screen.getByRole<HTMLSelectElement>('combobox', { name: `Seat ${number}` })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const type = (name: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } })
const start = () => click('Start the game')
// Presses a button the way the keyboard does, with focus on it.
function press(name: string) {
  const button = screen.getByRole('button', { name })
  button.focus()
  fireEvent.click(button)
}
const NUMBER_BOXES = ['Chips each', 'Small blind', 'Big blind', 'Seed']
const numberBox = (name: string) => screen.getByRole('textbox', { name })
// Whether a box is marked as wrong, and what's said to be wrong with it, from what it's
// described by.
const marked = (name: string) => {
  const box = numberBox(name)
  const said = (box.getAttribute('aria-describedby') ?? '')
    .split(' ')
    .filter(Boolean)
    .map((id) => document.getElementById(id)?.textContent)
  return [box.getAttribute('aria-invalid') === 'true', said.join(' ')]
}
const problems = () => {
  const list = screen.queryByRole('list', { name: 'Problems' })
  return list
    ? within(list)
        .getAllByRole('listitem')
        .map((problem) => problem.textContent)
    : []
}

test('starts with the game the server plays when not told otherwise, and offers every bot', async () => {
  const onStart = await setUp()
  expect(seats()).toEqual(['You', 'tuned', 'calling', 'random'])
  const options = within(seatBox(2)).getAllByRole('option')
  expect(options.map((option) => option.textContent)).toEqual([
    'Random',
    'Calling',
    'Aggressive',
    'Tuned',
  ])
  // Each bot says what it does.
  expect(screen.getByText('Calls every bet and never raises or folds.')).toBeTruthy()
  start()
  expect(onStart).toHaveBeenCalledWith({
    opponents: ['tuned', 'calling', 'random'],
    seat: 1,
    chips: 100,
    small_blind: 1,
    big_blind: 2,
  })
})

test('only offers the usual bots the server has, or else the first it has', async () => {
  await setUp(BOTS.slice(0, 3))
  expect(seats()).toEqual(['You', 'calling', 'random'])
  cleanup()
  await setUp(BOTS.slice(2))
  expect(seats()).toEqual(['You', 'tuned'])
  cleanup()
  await setUp([
    { name: 'tight', description: 'Plays only the strongest hands.' },
    ...BOTS.slice(2, 3),
  ])
  expect(seats()).toEqual(['You', 'tight'])
})

test("each seat's bot can be changed or removed, and more added, for 1 to 7 opponents", async () => {
  const onStart = await setUp()
  fireEvent.change(seatBox(3), { target: { value: 'aggressive' } })
  expect(seats()).toEqual(['You', 'tuned', 'aggressive', 'random'])
  click('Remove seat 2')
  expect(seats()).toEqual(['You', 'aggressive', 'random'])
  // A new opponent is the first bot, in the last seat.
  for (let added = 0; added < 5; added++) click('Add an opponent')
  expect(seats()).toEqual([
    'You',
    'aggressive',
    'random',
    'random',
    'random',
    'random',
    'random',
    'random',
  ])
  expect(screen.getByRole('button', { name: 'Add an opponent' })).toHaveProperty('disabled', true)
  for (let removed = 0; removed < 6; removed++) click('Remove seat 2')
  expect(seats()).toEqual(['You', 'random'])
  expect(screen.getByRole('button', { name: 'Remove seat 2' })).toHaveProperty('disabled', true)
  start()
  expect(onStart.mock.calls[0][0].opponents).toEqual(['random'])
})

test('your seat moves you among the bots, who keep their order', async () => {
  const onStart = await setUp()
  const yourSeat = screen.getByRole('combobox', { name: 'Your seat' })
  expect(
    within(yourSeat)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['1', '2', '3', '4'])
  fireEvent.change(yourSeat, { target: { value: '3' } })
  expect(seats()).toEqual(['tuned', 'calling', 'You', 'random'])
  // The bots' seats are named by their numbers, which skip yours.
  expect([1, 2, 4].map((number) => seatBox(number).value)).toEqual(['tuned', 'calling', 'random'])
  start()
  expect(onStart).toHaveBeenCalledWith(
    expect.objectContaining({ opponents: ['tuned', 'calling', 'random'], seat: 3 }),
  )
})

test('taking a bot away leaves everyone else in the same order around you', async () => {
  const onStart = await setUp()
  const yourSeat = () => screen.getByRole('combobox', { name: 'Your seat' })
  fireEvent.change(yourSeat(), { target: { value: '3' } })
  // One in front of you going moves you up a seat, and one after you leaves you where you are.
  click('Remove seat 1')
  expect(seats()).toEqual(['calling', 'You', 'random'])
  expect(yourSeat()).toHaveProperty('value', '2')
  click('Remove seat 3')
  expect(seats()).toEqual(['calling', 'You'])
  // An opponent added goes in the last seat.
  click('Add an opponent')
  expect(seats()).toEqual(['calling', 'You', 'random'])
  start()
  expect(onStart).toHaveBeenCalledWith(
    expect.objectContaining({ opponents: ['calling', 'random'], seat: 2 }),
  )
})

test('the chips, blinds and seed typed in go to the game', async () => {
  const onStart = await setUp()
  type('Chips each', '500')
  type('Small blind', '5')
  type('Big blind', '10')
  type('Seed', '42')
  start()
  expect(onStart).toHaveBeenCalledWith(
    expect.objectContaining({ chips: 500, small_blind: 5, big_blind: 10, seed: 42 }),
  )
})

test("says what's wrong by each box, and starting takes you to the first to put right", async () => {
  const onStart = await setUp()
  expect(problems()).toEqual([])
  for (const name of NUMBER_BOXES) expect(marked(name)).toEqual([false, ''])
  type('Chips each', '0')
  type('Small blind', '')
  type('Big blind', '2.5')
  type('Seed', '-1')
  expect(problems()).toEqual([
    'Chips: a whole number from 1 to 1,000,000,000.',
    'Small blind: a whole number from 1 to 1,000,000,000.',
    'Big blind: a whole number from 1 to 1,000,000,000.',
    'Seed: a whole number from 0 up, or left empty.',
  ])
  // Each box is marked as wrong, and described by what's wrong with it.
  expect(NUMBER_BOXES.map(marked)).toEqual(problems().map((problem) => [true, problem]))
  // Starting can't go ahead, so it takes you to the first box to put right, which says why.
  start()
  expect(onStart).not.toHaveBeenCalled()
  expect(document.activeElement).toBe(numberBox('Chips each'))
  type('Chips each', '50')
  expect(marked('Chips each')).toEqual([false, ''])
  start()
  expect(document.activeElement).toBe(numberBox('Small blind'))
  type('Small blind', '3')
  type('Big blind', '2')
  type('Seed', '')
  // Blinds the wrong way round are wrong in both boxes.
  const wrongWayRound = "The small blind can't be more than the big blind."
  expect(problems()).toEqual([wrongWayRound])
  expect(NUMBER_BOXES.map(marked)).toEqual([
    [false, ''],
    [true, wrongWayRound],
    [true, wrongWayRound],
    [false, ''],
  ])
  numberBox('Seed').focus()
  start()
  expect(onStart).not.toHaveBeenCalled()
  expect(document.activeElement).toBe(numberBox('Small blind'))
  type('Big blind', '3')
  expect(problems()).toEqual([])
  for (const name of NUMBER_BOXES) expect(marked(name)).toEqual([false, ''])
  start()
  expect(onStart).toHaveBeenCalledWith(
    expect.objectContaining({ chips: 50, small_blind: 3, big_blind: 3 }),
  )
  expect(onStart.mock.calls[0][0]).not.toHaveProperty('seed')
})

test("text that isn't a whole number is wrong, and never taken for an empty seed", async () => {
  const onStart = await setUp()
  for (const text of ['5e', '1-2', 'seven', '1e3', '0x10', '2.0', '-1']) {
    type('Seed', text)
    expect(numberBox('Seed')).toHaveProperty('value', text)
    expect(problems()).toEqual(['Seed: a whole number from 0 up, or left empty.'])
    expect(marked('Seed')).toEqual([true, 'Seed: a whole number from 0 up, or left empty.'])
  }
  start()
  expect(onStart).not.toHaveBeenCalled()
  expect(document.activeElement).toBe(numberBox('Seed'))
  type('Chips each', '1e3')
  expect(problems()[0]).toBe('Chips: a whole number from 1 to 1,000,000,000.')
  type('Chips each', ' 1000 ')
  type('Seed', '0')
  start()
  expect(onStart).toHaveBeenCalledWith(expect.objectContaining({ chips: 1000, seed: 0 }))
})

test('chips and blinds go up to a billion, the most the server takes', async () => {
  const onStart = await setUp()
  type('Chips each', '1000000001')
  type('Small blind', '1000000000')
  type('Big blind', '1000000001')
  expect(problems()).toEqual([
    'Chips: a whole number from 1 to 1,000,000,000.',
    'Big blind: a whole number from 1 to 1,000,000,000.',
  ])
  type('Chips each', '1000000000')
  type('Big blind', '1000000000')
  expect(problems()).toEqual([])
  start()
  expect(onStart).toHaveBeenCalledWith(
    expect.objectContaining({
      chips: 1_000_000_000,
      small_blind: 1_000_000_000,
      big_blind: 1_000_000_000,
    }),
  )
})

test('taking a bot away moves focus on to the next bot, or else to adding one', async () => {
  await setUp()
  const yourSeat = screen.getByRole('combobox', { name: 'Your seat' })
  const addButton = screen.getByRole('button', { name: 'Add an opponent' })
  fireEvent.change(yourSeat, { target: { value: '2' } })
  expect(seats()).toEqual(['tuned', 'You', 'calling', 'random'])
  // Seat 1 becomes yours, so its button goes, and focus moves to the next bot's.
  press('Remove seat 1')
  expect(seats()).toEqual(['You', 'calling', 'random'])
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Remove seat 2' }))
  // With no bot after it, focus goes to adding one.
  press('Remove seat 3')
  expect(seats()).toEqual(['You', 'calling'])
  expect(document.activeElement).toBe(addButton)
  // And when the bot left can't be taken away, from you in seat 3 of 3.
  click('Add an opponent')
  fireEvent.change(yourSeat, { target: { value: '3' } })
  expect(seats()).toEqual(['calling', 'random', 'You'])
  press('Remove seat 1')
  expect(seats()).toEqual(['random', 'You'])
  expect(document.activeElement).toBe(addButton)
})

test('adding the last bot there is room for moves focus on to choosing it', async () => {
  await setUp()
  const addButton = screen.getByRole('button', { name: 'Add an opponent' })
  for (let added = 0; added < 3; added++) press('Add an opponent')
  expect(document.activeElement).toBe(addButton)
  press('Add an opponent')
  expect(addButton).toHaveProperty('disabled', true)
  expect(document.activeElement).toBe(seatBox(8))
})

test.each([
  ['the server is down', vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))],
  ['the server fails', vi.fn().mockResolvedValue({ ok: false, status: 500 })],
])('says so when %s, and offers nothing to start', async (_, fetch) => {
  vi.stubGlobal('fetch', fetch)
  render(<PlaySetup onStart={vi.fn()} />)
  expect(screen.getByText('Finding the bots…')).toBeTruthy()
  expect((await screen.findByRole('alert')).textContent).toContain(
    "Couldn't reach the poker server",
  )
  expect(screen.queryByRole('form')).toBeNull()
})

test('asking for the bots fails when the server answers with an error', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => [] }),
  )
  await expect(fetchBots()).rejects.toThrow('The server answered 404')
})
