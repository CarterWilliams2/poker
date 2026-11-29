import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import Moves from './Moves.tsx'
import type { Legal, SeatState, YourTurnMessage } from './protocol.ts'

afterEach(cleanup)

function seat(name: string, details: Partial<SeatState> = {}): SeatState {
  return { name, chips: 100, bet: 0, cards: null, folded: false, place: null, ...details }
}

// Your turn with these legal moves. You have 96 behind a bet of 4, facing a bet of 8, unless the
// bets say otherwise.
function turn(legal: Partial<Legal>, bets = [4, 8]): YourTurnMessage {
  return {
    type: 'your_turn',
    legal: { can_check: false, to_call: 4, min_raise_to: 12, max_raise_to: 100, ...legal },
    table: {
      hand: 1,
      street: 'flop',
      button: 'You',
      small_blind: 'You',
      big_blind: 'Random 2',
      board: ['2S', '7H', 'KD'],
      pot: 20,
      seats: [
        seat('You', { chips: 96, bet: bets[0], cards: ['AS', 'AH'] }),
        seat('Random 2', { chips: 92, bet: bets[1] }),
      ],
    },
  }
}

function showing(legal: Partial<Legal>, bets?: number[], raised?: number) {
  const onMove = vi.fn()
  render(<Moves turn={turn(legal, bets)} onMove={onMove} raised={raised} />)
  return onMove
}

const buttons = () => screen.queryAllByRole('button').map((button) => button.textContent)
const slider = () => screen.getByRole('slider') as HTMLInputElement
const box = () => screen.getByRole('spinbutton', { name: 'Amount' }) as HTMLInputElement
const raiseButton = () => screen.getAllByRole('button').at(-1) as HTMLButtonElement
const type = (value: string) => fireEvent.change(box(), { target: { value } })

test('facing a bet, it offers a raise from the least to all-in', () => {
  showing({})
  expect(buttons()).toEqual(['Fold', 'Call 4', 'Raise to 12'])
  expect(screen.getByRole('group', { name: 'Raise to' })).toBeTruthy()
  expect(slider().getAttribute('aria-label')).toBe('Raise to, from 12 to 100')
  expect([slider().min, slider().max, slider().step, slider().value]).toEqual([
    '12',
    '100',
    '1',
    '12',
  ])
  expect([box().min, box().max, box().step, box().value]).toEqual(['12', '100', '1', '12'])
})

test('with no bet yet this betting round, it says bet', () => {
  showing({ can_check: true, to_call: 0, min_raise_to: 2, max_raise_to: 96 }, [0, 0])
  expect(buttons()).toEqual(['Fold', 'Check', 'Bet 2'])
  expect(screen.getByRole('group', { name: 'Bet' })).toBeTruthy()
})

test('the blinds count as bets, so before the flop it is always a raise', () => {
  showing({ can_check: true, to_call: 0, min_raise_to: 4, max_raise_to: 100 }, [2, 2])
  expect(buttons()).toEqual(['Fold', 'Check', 'Raise to 4'])
})

test('moving the slider sets the amount, and at the most it says all in', () => {
  const onMove = showing({})
  fireEvent.change(slider(), { target: { value: '40' } })
  expect(box().value).toBe('40')
  expect(raiseButton().textContent).toBe('Raise to 40')
  fireEvent.click(raiseButton())
  expect(onMove).toHaveBeenLastCalledWith({ action: 'raise', amount: 40 })

  fireEvent.change(slider(), { target: { value: '100' } })
  expect(raiseButton().textContent).toBe('All in 100')
  fireEvent.click(raiseButton())
  expect(onMove).toHaveBeenLastCalledWith({ action: 'raise', amount: 100 })
})

test('typing an amount moves the slider and sets the raise', () => {
  const onMove = showing({})
  type('25')
  expect(slider().value).toBe('25')
  fireEvent.click(raiseButton())
  expect(onMove).toHaveBeenLastCalledWith({ action: 'raise', amount: 25 })
})

test.each([
  ['11', '12'],
  ['101', '100'],
  ['0', '12'],
  ['-5', '12'],
  ['25.6', '26'],
  ['', '12'],
  ['1e9', '100'],
])("typing %s can't be sent, and leaving the box makes it %s", (typed, settled) => {
  const onMove = showing({})
  type(typed)
  expect(raiseButton().disabled).toBe(true)
  expect(raiseButton().textContent).toBe('Raise to 12 to 100')
  fireEvent.click(raiseButton())
  expect(onMove).not.toHaveBeenCalled()
  fireEvent.blur(box())
  expect(box().value).toBe(settled)
  expect(raiseButton().disabled).toBe(false)
})

test('too short for a full raise, all-in is the only raise and there is nothing to pick', () => {
  const onMove = showing({ min_raise_to: 100, max_raise_to: 100 })
  expect(buttons()).toEqual(['Fold', 'Call 4', 'All in 100'])
  expect(screen.queryByRole('slider')).toBeNull()
  expect(screen.queryByRole('spinbutton')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'All in 100' }))
  expect(onMove).toHaveBeenLastCalledWith({ action: 'raise', amount: 100 })
})

test('with no raise open, there is no raise to make', () => {
  showing({ min_raise_to: null, max_raise_to: null })
  expect(buttons()).toEqual(['Fold', 'Call 4'])
  expect(screen.queryByRole('slider')).toBeNull()
  expect(screen.queryByRole('spinbutton')).toBeNull()
})

test('a raise the server turned down starts from its amount again', () => {
  showing({}, undefined, 30)
  expect(box().value).toBe('30')
  expect(raiseButton().textContent).toBe('Raise to 30')
})

test('fold, check and call send their moves with no amount', () => {
  const onMove = showing({ can_check: true, to_call: 0, min_raise_to: null, max_raise_to: null })
  fireEvent.click(screen.getByRole('button', { name: 'Fold' }))
  expect(onMove).toHaveBeenLastCalledWith({ action: 'fold' })
  fireEvent.click(screen.getByRole('button', { name: 'Check' }))
  expect(onMove).toHaveBeenLastCalledWith({ action: 'check' })
  cleanup()
  const calls = showing({})
  fireEvent.click(screen.getByRole('button', { name: 'Call 4' }))
  expect(calls).toHaveBeenLastCalledWith({ action: 'call' })
})
