import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Standing } from './protocol.ts'
import Standings from './Standings.tsx'

afterEach(cleanup)

// Two players out in the same hand, whose places the server gave by seat order, not by name or by
// the chips they had.
const STANDINGS: Standing[] = [
  { name: 'Tuned 4', chips: 300, place: 1 },
  { name: 'You', chips: 0, place: 2 },
  { name: 'Calling 3', chips: 0, place: 3 },
  { name: 'Aggressive 1', chips: 0, place: 4 },
]

const rows = () =>
  within(screen.getByRole('region', { name: 'Standings' }))
    .getAllByRole('row')
    .map((row) => [...row.children].map((cell) => cell.textContent))

test('lists everyone with their place and chips, in the order the server gives', () => {
  render(<Standings standings={STANDINGS} seed={7} onRematch={() => {}} />)
  expect(rows()).toEqual([
    ['Place', 'Player', 'Chips'],
    ['1st', 'Tuned 4', '300'],
    ['2nd', 'You', 'Out'],
    ['3rd', 'Calling 3', 'Out'],
    ['4th', 'Aggressive 1', 'Out'],
  ])
})

test('players still in with the same chips share a place, in the order the server gives', () => {
  // A match the hand limit ended. The server lists level players in seat order.
  const reported = [
    { name: 'Tight 2', chips: 1001, place: 1 },
    { name: 'Tight 3', chips: 1000, place: 2 },
    { name: 'Tight 4', chips: 1000, place: 3 },
    { name: 'Tight 1', chips: 999, place: 4 },
  ]
  render(<Standings standings={reported} seed={7} onRematch={() => {}} />)
  expect(rows().slice(1)).toEqual([
    ['1st', 'Tight 2', '1001'],
    ['Tied for =2nd', 'Tight 3', '1000'],
    ['Tied for =2nd', 'Tight 4', '1000'],
    ['4th', 'Tight 1', '999'],
  ])
  // The = is what you see, and "Tied for" what a screen reader says.
  const tied = screen.getByRole('row', { name: /Tight 3/ }).firstElementChild!
  expect(tied.querySelector('[aria-hidden="true"]')!.textContent).toBe('=')
  expect(tied.querySelector('.visually-hidden')!.textContent).toBe('Tied for ')
})

test('everyone level at the end shares first place', () => {
  const reported = [
    { name: 'Calling 1', chips: 100, place: 1 },
    { name: 'Calling 2', chips: 100, place: 2 },
  ]
  render(<Standings standings={reported} seed={7} onRematch={() => {}} />)
  expect(rows().slice(1).map((row) => row[0])).toEqual(['Tied for =1st', 'Tied for =1st'])
})

test('players who ran out in the same hand keep their own places', () => {
  render(<Standings standings={STANDINGS} seed={7} onRematch={() => {}} />)
  expect(rows().slice(1).map((row) => row[0])).toEqual(['1st', '2nd', '3rd', '4th'])
})

test('names each player in their row, for a screen reader', () => {
  render(<Standings standings={STANDINGS} seed={7} onRematch={() => {}} />)
  const row = screen.getByRole('row', { name: /Calling 3/ })
  expect(within(row).getByRole('rowheader').textContent).toBe('Calling 3')
})

test('takes you to the standings when they come up', () => {
  render(<Standings standings={STANDINGS} seed={7} onRematch={() => {}} />)
  expect(document.activeElement).toBe(screen.getByRole('region', { name: 'Standings' }))
})

test('a rematch asks for a new seed, and a replay for the same one', () => {
  const onRematch = vi.fn()
  render(<Standings standings={STANDINGS} seed={7} onRematch={onRematch} />)
  fireEvent.click(screen.getByRole('button', { name: 'Rematch' }))
  expect(onRematch).toHaveBeenLastCalledWith()
  fireEvent.click(screen.getByRole('button', { name: 'Replay seed 7' }))
  expect(onRematch).toHaveBeenLastCalledWith(7)
})

test('the buttons come after the standings, in the order Tab reaches them', () => {
  render(<Standings standings={STANDINGS} seed={7} onRematch={() => {}} />)
  const box = screen.getByRole('region', { name: 'Standings' })
  expect(within(box).getAllByRole('button').map((button) => button.textContent)).toEqual([
    'Rematch',
    'Replay seed 7',
  ])
})

test('offers no replay without a seed', () => {
  render(<Standings standings={STANDINGS} seed={null} onRematch={() => {}} />)
  expect(screen.getAllByRole('button').map((button) => button.textContent)).toEqual(['Rematch'])
})
