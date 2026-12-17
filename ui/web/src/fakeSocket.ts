import { act } from '@testing-library/react'
import { vi } from 'vitest'

// Stands in for the browser's WebSocket, so that a test decides what the server does and when.
// Every one made is in sockets, which useFakeSockets empties before each test.
export class FakeSocket {
  static CONNECTING = 0
  static OPEN = 1
  static CLOSED = 3

  readyState = FakeSocket.CONNECTING
  sent: string[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  url: string

  constructor(url: string) {
    this.url = url
    sockets.push(this)
  }

  send(text: string) {
    this.sent.push(text)
  }

  close() {
    this.readyState = FakeSocket.CLOSED
  }

  connect() {
    this.readyState = FakeSocket.OPEN
    this.onopen?.()
  }

  receive(message: object) {
    act(() => this.onmessage?.({ data: JSON.stringify(message) }))
  }

  // Ends the connection, with the code a browser gives when the server has gone unless told
  // another.
  drop(code = 1006) {
    this.readyState = FakeSocket.CLOSED
    act(() => this.onclose?.({ code }))
  }
}

export const sockets: FakeSocket[] = []

// Puts FakeSocket in place of WebSocket, with fake timers, for a test.
export function useFakeSockets() {
  sockets.length = 0
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.useFakeTimers()
}
