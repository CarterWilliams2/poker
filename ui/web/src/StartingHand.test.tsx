import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { pauseAfter } from './events.ts'
import { sockets, useFakeSockets } from './fakeSocket.ts'
import { PlayGame } from './Play.tsx'
import type { TableMessage } from './protocol.ts'
import StartingHand, { rateScore, startingScore } from './StartingHand.tsx'
import Watch from './Watch.tsx'
import HEADS_UP from '../../fixtures/heads-up.json'
import PLAYING from '../../fixtures/playing.json'

const GAME = PLAYING as TableMessage[]
const WATCHED = HEADS_UP as TableMessage[]

beforeEach(useFakeSockets)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms))
const region = () => screen.queryByRole('region', { name: 'Your starting hand' })

test.each([
  [20, 'Strong'],
  [8, 'Strong'],
  [7, 'Playable'],
  [5, 'Playable'],
  [4, 'Weak'],
  [-1, 'Weak'],
])('a score of %i is %s', (score, rating) => {
  expect(rateScore(score)).toBe(rating)
})

test("through a recorded game, each hand has its own score until the flop and none after it", () => {
  let dealt: number | null = null
  const scores = new Set<number>()
  GAME.forEach((message, index) => {
    if (message.type === 'hand_start') {
      dealt = message.chen_score!
      scores.add(dealt)
    }
    const before = message.table.street === 'preflop' && message.type !== 'match_over'
    expect(startingScore(GAME, index)).toBe(before ? dealt : null)
  })
  expect(scores.size).toBeGreaterThan(1)
})

test('a game that ends before the flop has no score left over', () => {
  const start = GAME.findIndex((message) => message.type === 'hand_start')
  const over: TableMessage = {
    type: 'match_over',
    hands_played: 1,
    standings: [],
    table: GAME[start].table,
  }
  expect(startingScore([...GAME.slice(0, start + 1), over], start + 1)).toBeNull()
})

test('a score of 0 or less still shows', () => {
  const start = GAME.find((message) => message.type === 'hand_start')!
  const { rerender } = render(
    <StartingHand messages={[{ ...start, chen_score: 0 } as TableMessage]} index={0} />,
  )
  expect(region()!.textContent).toContain('Weak, Chen score 0')
  rerender(<StartingHand messages={[{ ...start, chen_score: -1 } as TableMessage]} index={0} />)
  expect(region()!.textContent).toContain('Weak, Chen score -1')
})

test('playing shows the score as a rule of thumb, for the hand on screen and not one still to come', () => {
  render(
    <PlayGame
      settings={{
        opponents: ['random', 'calling'],
        seat: 1,
        chips: 20,
        small_blind: 1,
        big_blind: 2,
        seed: 104,
      }}
    />,
  )
  sockets[0].connect()
  GAME.forEach((message) => sockets[0].receive(message))
  const second = GAME.findIndex(
    (message) => message.type === 'hand_start' && message.table.hand === 2,
  )
  const seen = new Set<string>()
  for (let index = 0; index <= second; index++) {
    const score = startingScore(GAME, index)
    // Your turn gives way at once here, since the move after it has already arrived.
    if (GAME[index].type !== 'your_turn') {
      if (score === null) {
        expect(region()).toBeNull()
        seen.add('none')
      } else {
        expect(region()!.textContent).toContain(`${rateScore(score)}, Chen score ${score}`)
        expect(region()!.textContent).toContain('rule of thumb')
        seen.add(`hand ${GAME[index].table.hand}`)
      }
    }
    if (index === second) break
    wait(pauseAfter(GAME[index]))
    const next = screen.queryByRole('button', { name: 'Next hand' })
    if (next) act(() => next.click())
  }
  expect(seen).toEqual(new Set(['none', 'hand 1', 'hand 2']))
})

test('watching never shows a score', () => {
  expect(WATCHED.some((message) => 'chen_score' in message)).toBe(false)
  render(<Watch />)
  sockets[0].connect()
  WATCHED.forEach((message) => sockets[0].receive(message))
  wait(pauseAfter(WATCHED[0]))
  expect(WATCHED[1].table.street).toBe('preflop')
  expect(region()).toBeNull()
})
