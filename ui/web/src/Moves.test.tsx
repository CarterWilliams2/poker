import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import Moves from './Moves.tsx'
import type { Legal, SeatState, TableState, YourTurnMessage } from './protocol.ts'

afterEach(cleanup)

function seat(name: string, details: Partial<SeatState> = {}): SeatState {
  return { name, chips: 100, bet: 0, cards: null, folded: false, place: null, ...details }
}

// Your turn with these legal moves. You have 96 behind a bet of 4, facing a bet of 8, unless the
// bets say otherwise.
function turn(
  legal: Partial<Legal>,
  bets = [4, 8],
  table: Partial<TableState> = {},
): YourTurnMessage {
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
      ...table,
    },
  }
}

function showing(legal: Partial<Legal>, bets?: number[], raised?: number) {
  const onMove = vi.fn()
  render(<Moves turn={turn(legal, bets)} bigBlind={2} onMove={onMove} raised={raised} />)
  return onMove
}

// The same with the usual sizes in mind: how the table stands, and what the big blind costs.
function sizing(legal: Partial<Legal>, bets: number[], table: Partial<TableState>, bigBlind = 2) {
  const onMove = vi.fn()
  render(<Moves turn={turn(legal, bets, table)} bigBlind={bigBlind} onMove={onMove} />)
  return onMove
}

const sizeButtons = () => {
  const group = screen.queryByRole('group', { name: 'Sizes' })
  return group ? within(group).getAllByRole('button') : []
}
// Clicks each size in turn, and gives what the amount box says after each.
const sizes = () =>
  Object.fromEntries(
    sizeButtons().map((button) => {
      fireEvent.click(button)
      return [button.textContent, Number(box().value)]
    }),
  )
// The buttons that make a move, leaving out the sizes.
const buttons = () =>
  screen
    .queryAllByRole('button')
    .filter((button) => !sizeButtons().includes(button))
    .map((button) => button.textContent)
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

test('a size sets the amount and the slider, and only the raise button makes the raise', () => {
  const onMove = showing({})
  fireEvent.click(screen.getByRole('button', { name: 'Pot' }))
  expect(box().value).toBe('32')
  expect(slider().value).toBe('32')
  expect(raiseButton().textContent).toBe('Raise to 32')
  fireEvent.click(screen.getByRole('button', { name: 'All in' }))
  expect(box().value).toBe('100')
  expect(raiseButton().textContent).toBe('All in 100')
  expect(onMove).not.toHaveBeenCalled()
  fireEvent.click(raiseButton())
  expect(onMove.mock.calls).toEqual([[{ action: 'raise', amount: 100 }]])
})

test('each size says the total it sets before you choose it', () => {
  showing({})
  expect(sizeButtons().map((button) => button.title)).toEqual([
    'Raise to 20',
    'Raise to 26',
    'Raise to 32',
    'Raise to 100',
  ])
})

test('a size replaces an amount that is out of range', () => {
  showing({})
  type('5')
  fireEvent.click(screen.getByRole('button', { name: '½ pot' }))
  expect(box().value).toBe('20')
  expect(raiseButton().disabled).toBe(false)
})

// You bet 4 and they raised to 8, with 20 in the pot. Calling the 4 makes it 24, so a pot raise
// is 24 more than their 8.
test('facing a bet, a share of the pot goes on top of calling it', () => {
  showing({})
  expect(sizes()).toEqual({ '½ pot': 20, '¾ pot': 26, Pot: 32, 'All in': 100 })
})

test('with no bet yet, the sizes are shares of the pot as it is', () => {
  sizing({ can_check: true, to_call: 0, min_raise_to: 2, max_raise_to: 96 }, [0, 0], { pot: 20 })
  expect(sizes()).toEqual({ '½ pot': 10, '¾ pot': 15, Pot: 20, 'All in': 96 })
})

// First to act on blinds of 1 and 2: calling makes the pot 5, so a pot raise is to 7.
test('before the flop, there are multiples of the big blind too', () => {
  sizing({ to_call: 2, min_raise_to: 4 }, [0, 2], { street: 'preflop', pot: 3 })
  expect(sizes()).toEqual({
    '2.5× BB': 5,
    '3× BB': 6,
    '½ pot': 5,
    '¾ pot': 6,
    Pot: 7,
    'All in': 100,
  })
})

test('the multiples go by what the big blind costs', () => {
  const legal = { to_call: 25, min_raise_to: 50, max_raise_to: 1000 }
  sizing(legal, [0, 25], { street: 'preflop', pot: 35 }, 25)
  expect(sizes()).toMatchObject({ '2.5× BB': 63, '3× BB': 75 })
})

// The big blind had 1 chip left, but you still have 2 to match, and 2 to call.
test('a big blind all in for less leaves the same bet to match', () => {
  sizing({ to_call: 2, min_raise_to: 4 }, [0, 1], { street: 'preflop', pot: 10 })
  expect(sizes()).toMatchObject({ '½ pot': 8, '¾ pot': 11, Pot: 14 })
})

test("sizes below the least you can raise to aren't offered", () => {
  // They raised to 8, so the next raise is to at least 14.
  sizing({ to_call: 6, min_raise_to: 14 }, [2, 8], { street: 'preflop', pot: 11 })
  expect(sizes()).toEqual({ '½ pot': 17, '¾ pot': 21, Pot: 25, 'All in': 100 })
})

test("sizes past all-in aren't offered, and one that comes to all-in is", () => {
  showing({ max_raise_to: 26 })
  expect(sizes()).toEqual({ '½ pot': 20, '¾ pot': 26, 'All in': 26 })
  fireEvent.click(screen.getByRole('button', { name: '¾ pot' }))
  expect(raiseButton().textContent).toBe('All in 26')
})

test('with nothing to pick, there are no sizes', () => {
  showing({ min_raise_to: 100, max_raise_to: 100 })
  expect(sizeButtons()).toEqual([])
  cleanup()
  showing({ min_raise_to: null, max_raise_to: null })
  expect(sizeButtons()).toEqual([])
})

const press = (key: string, target: Element = document.body, details = {}) =>
  fireEvent.keyDown(target, { key, ...details })
const CHECKING = { can_check: true, to_call: 0, min_raise_to: 2, max_raise_to: 96 }

test.each([
  ['f', {}, 'fold'],
  ['c', {}, 'call'],
  ['x', CHECKING, 'check'],
  // Caps Lock.
  ['F', {}, 'fold'],
])('pressing %s makes its move, once', (key, legal, action) => {
  const onMove = showing(legal)
  expect(press(key)).toBe(false)
  expect(onMove.mock.calls).toEqual([[{ action }]])
})

test("keys for moves that aren't open do nothing", () => {
  const onMove = showing({ min_raise_to: null, max_raise_to: null })
  expect(press('x')).toBe(true)
  expect(press('r')).toBe(true)
  expect(press('Enter')).toBe(true)
  cleanup()
  const checking = showing(CHECKING)
  expect(press('c')).toBe(true)
  expect([...onMove.mock.calls, ...checking.mock.calls]).toEqual([])
})

test('R goes to the slider without raising, and Enter there makes the raise', () => {
  const onMove = showing({})
  press('r')
  expect(document.activeElement).toBe(slider())
  press('r', slider())
  expect(onMove).not.toHaveBeenCalled()
  // What an arrow key does to a slider in a browser.
  fireEvent.change(slider(), { target: { value: '13' } })
  press('Enter', slider())
  expect(onMove.mock.calls).toEqual([[{ action: 'raise', amount: 13 }]])
})

test('from the slider you can still fold or call', () => {
  const onMove = showing({})
  press('r')
  press('c', slider())
  press('f', slider())
  expect(onMove.mock.calls).toEqual([[{ action: 'call' }], [{ action: 'fold' }]])
})

test('when all-in is the only raise, R goes to its button without pressing it', () => {
  const onMove = showing({ min_raise_to: 100, max_raise_to: 100 })
  press('r')
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'All in 100' }))
  expect(onMove).not.toHaveBeenCalled()
})

test('Enter in the amount box makes the raise typed, unless it is out of range', () => {
  const onMove = showing({})
  type('5')
  press('Enter', box())
  type('')
  press('Enter', box())
  expect(onMove).not.toHaveBeenCalled()
  type('25')
  press('Enter', box())
  expect(onMove.mock.calls).toEqual([[{ action: 'raise', amount: 25 }]])
})

test.each(['ctrlKey', 'metaKey', 'altKey', 'shiftKey', 'repeat', 'isComposing'])(
  'a key pressed with %s does nothing',
  (detail) => {
    const onMove = showing({})
    for (const key of ['f', 'c', 'r']) {
      expect(press(key, document.body, { [detail]: true })).toBe(true)
    }
    press('Enter', slider(), { [detail]: true })
    press('Enter', box(), { [detail]: true })
    expect(onMove).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(document.body)
  },
)

test('keys pressed in a field are left to it', () => {
  const onMove = showing({})
  const fields = document.createElement('div')
  fields.innerHTML =
    '<input /><textarea></textarea><select></select><div contenteditable><b>text</b></div>'
  document.body.append(fields)
  for (const field of [box(), ...fields.querySelectorAll('input, textarea, select, b')]) {
    for (const key of ['f', 'c', 'r']) expect(press(key, field)).toBe(true)
  }
  fields.remove()
  expect(onMove).not.toHaveBeenCalled()
})

test('keys go by the moves open now, and stop when your moves go', () => {
  const before = vi.fn()
  const after = vi.fn()
  const page = render(<Moves turn={turn({})} bigBlind={2} onMove={before} />)
  page.rerender(<Moves turn={turn(CHECKING, [0, 0])} bigBlind={2} onMove={after} />)
  press('c')
  press('x')
  page.unmount()
  press('f')
  expect(before).not.toHaveBeenCalled()
  expect(after.mock.calls).toEqual([[{ action: 'check' }]])
})
