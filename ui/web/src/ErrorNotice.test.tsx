import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { CRASHED } from './api.ts'
import { FakeSocket, sockets, useFakeSockets } from './fakeSocket.ts'
import Play from './Play.tsx'
import PlaySetup from './PlaySetup.tsx'
import type { TableMessage } from './protocol.ts'
import Watch from './Watch.tsx'

const SAMPLES = import.meta.glob<TableMessage[]>('../../fixtures/*.json', {
  eager: true,
  import: 'default',
})
const HEADS_UP = SAMPLES['../../fixtures/heads-up.json']
const PLAYING = SAMPLES['../../fixtures/playing.json']

const BOTS = [{ name: 'calling', description: 'Calls every bet.' }]
const answer = () => Promise.resolve({ ok: true, status: 200, json: async () => BOTS })
const down = () => Promise.reject(new TypeError('Failed to fetch'))
const bots = vi.fn()

beforeEach(() => {
  useFakeSockets()
  bots.mockReset().mockImplementation(answer)
  vi.stubGlobal('fetch', bots)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const said = () => screen.queryByRole('alert')?.textContent
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
// Lets the answer about the bots in.
const settle = () => act(async () => {})
const table = () => screen.queryByRole('region', { name: 'Table' })
const form = () => screen.queryByRole('form', { name: 'Your game' })
const heading = () => screen.getByRole('heading', { level: 1 })

async function startGame() {
  click('Start the game')
  sockets.at(-1)!.connect()
}

async function playing() {
  render(<Play />)
  await settle()
  await startGame()
}

// Each page with a match under way that has had its first message.
const PAGES = {
  Watch: async () => {
    render(<Watch />)
    sockets[0].connect()
    sockets[0].receive(HEADS_UP[0])
  },
  Play: async () => {
    await playing()
    sockets[0].receive(PLAYING[0])
  },
}

test.each(Object.entries(PAGES))('%s tells a crash from a server that has gone', async (_, open) => {
  await open()
  sockets[0].drop(CRASHED)
  expect(said()).toContain('Something went wrong on the poker server')
  expect(said()).toContain('python ui/play.py has the details')
  cleanup()

  sockets.length = 0
  await open()
  sockets[0].drop()
  expect(said()).toContain('Lost the connection to the poker server')
  expect(said()).toContain('Check that python ui/play.py is running')
})

test('a crash before the match starts is not called a server that is down', () => {
  render(<Watch />)
  sockets[0].connect()
  sockets[0].drop(CRASHED)
  expect(said()).toContain('Something went wrong on the poker server')
})

test('a server that was never there is not called a lost connection', () => {
  render(<Watch />)
  sockets[0].drop()
  expect(said()).toContain("Couldn't reach the poker server")
})

test('a crash is only reported once what did arrive has played', async () => {
  render(<Watch />)
  sockets[0].connect()
  sockets[0].receive(HEADS_UP[0])
  sockets[0].receive(HEADS_UP[1])
  sockets[0].drop(CRASHED)
  expect(said()).toBeUndefined()
  expect(screen.queryByRole('button', { name: 'Start over' })).toBeNull()
  act(() => vi.runAllTimers())
  expect(said()).toContain('Something went wrong')
})

test('a connection that ends after the match offers no starting over', () => {
  render(<Watch />)
  sockets[0].connect()
  sockets[0].receive(HEADS_UP.at(-1)!)
  sockets[0].drop(CRASHED)
  expect(said()).toBeUndefined()
  expect(screen.queryByRole('button', { name: 'Start over' })).toBeNull()
})

test('starting over on Watch asks for a new match, with the old one gone', () => {
  render(<Watch />)
  sockets[0].connect()
  sockets[0].receive(HEADS_UP[0])
  sockets[0].drop(CRASHED)
  click('Start over')
  expect(said()).toBeUndefined()
  expect(table()).toBeNull()
  expect(document.activeElement).toBe(heading())
  expect(sockets).toHaveLength(2)
  sockets[1].connect()
  expect(sockets[1].sent).toEqual(['{"type":"start"}'])
  sockets[1].receive(HEADS_UP[0])
  expect(table()).toBeTruthy()
})

test('starting over on Watch drops the seed of a rematch that crashed', () => {
  render(<Watch />)
  sockets[0].connect()
  sockets[0].receive(HEADS_UP[0])
  sockets[0].receive(HEADS_UP.at(-1)!)
  act(() => vi.runAllTimers())
  fireEvent.click(screen.getByRole('button', { name: /^Replay seed/ }))
  sockets[1].connect()
  expect(sockets[1].sent[0]).toContain('"seed"')
  sockets[1].drop(CRASHED)
  click('Start over')
  sockets[2].connect()
  expect(sockets[2].sent).toEqual(['{"type":"start"}'])
})

test('starting over with the server still down says so again', () => {
  render(<Watch />)
  sockets[0].drop()
  click('Start over')
  expect(said()).toBeUndefined()
  sockets[1].drop()
  expect(said()).toContain("Couldn't reach the poker server")
})

test('starting over on Play goes back to choosing a game, which then plays', async () => {
  await playing()
  sockets[0].receive(PLAYING[0])
  sockets[0].drop(CRASHED)
  click('Start over')
  await settle()
  expect(form()).toBeTruthy()
  expect(said()).toBeUndefined()
  expect(table()).toBeNull()
  expect(document.activeElement).toBe(heading())
  expect(sockets).toHaveLength(1)
  await startGame()
  sockets[1].receive(PLAYING[0])
  expect(table()).toBeTruthy()
  expect(said()).toBeUndefined()
})

test('starting over after the server turns a start down closes the old connection', async () => {
  await playing()
  sockets[0].receive({ type: 'error', message: 'seat: there are only 2 seats' })
  expect(said()).toBe('seat: there are only 2 seats')
  click('Start over')
  await settle()
  expect(sockets[0].readyState).toBe(FakeSocket.CLOSED)
  expect(sockets[0].onmessage).toBeNull()
  expect(form()).toBeTruthy()
})

test('choosing a game can try the server again until it answers', async () => {
  bots.mockImplementation(down)
  render(<PlaySetup onStart={vi.fn()} />)
  await settle()
  expect(said()).toContain("Couldn't reach the poker server")
  click('Try again')
  expect(said()).toBeUndefined()
  expect(screen.getByText('Finding the bots…')).toBeTruthy()
  expect(document.activeElement).toBe(heading())
  await settle()
  expect(said()).toContain("Couldn't reach the poker server")

  bots.mockImplementation(answer)
  click('Try again')
  await settle()
  expect(form()).toBeTruthy()
  expect(said()).toBeUndefined()
  expect(bots).toHaveBeenCalledTimes(3)
})

test('opening the page to choose a game leaves focus alone', async () => {
  render(<Play />)
  await settle()
  expect(document.activeElement).toBe(document.body)
})
