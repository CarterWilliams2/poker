import type { Message, PlaySettings } from './protocol.ts'

// A player's two cards, the name of the best hand they make with the board, like "Full House",
// and whether it wins. When hands tie for the best, they all win.
export type Hand = { cards: string[]; name: string; wins: boolean }

export type Deal = { hands: Hand[]; board: string[] }

// Asks the server for two hands and a five-card board from the engine's deck, with each hand
// named and the winner marked.
export async function fetchDeal(): Promise<Deal> {
  const response = await fetch('/api/deal')
  if (!response.ok) {
    throw new Error(`The server answered ${response.status}`)
  }
  return response.json()
}

// A bot the server can seat, by the name a start message uses for it, with what it does.
export type Bot = { name: string; description: string }

// Asks the server for the engine's bots, in the order to offer them.
export async function fetchBots(): Promise<Bot[]> {
  const response = await fetch('/api/bots')
  if (!response.ok) {
    throw new Error(`The server answered ${response.status}`)
  }
  return response.json()
}

export type Connection = {
  // Sends a message to the server, once connected.
  send: (message: object) => void
  // Stops listening and closes the connection.
  close: () => void
}

// The code the server closes a socket with when it crashed, the same as CRASHED in server/app.py.
export const CRASHED = 1011

// Opens one of the server's sockets and sends start once connected. Calls onMessage with each
// message the server sends, and onClose with the socket's close code when the connection ends or
// can't be made, which also happens once the server has nothing more to say.
function connect(
  path: string,
  start: object,
  onMessage: (message: Message) => void,
  onClose: (code: number) => void,
): Connection {
  const socket = new WebSocket(`ws://${location.host}${path}`)
  socket.onopen = () => socket.send(JSON.stringify({ type: 'start', ...start }))
  socket.onmessage = (event) => onMessage(JSON.parse(event.data))
  socket.onclose = (event) => onClose(event.code)
  return {
    send: (message) => socket.send(JSON.stringify(message)),
    close: () => {
      socket.onmessage = socket.onclose = null
      // Closing a socket that's still connecting logs an error in the browser's console.
      if (socket.readyState === WebSocket.CONNECTING) {
        socket.onopen = () => socket.close()
      } else {
        socket.close()
      }
    },
  }
}

// Opens a match between bots when the function it returns is called. Without a seed, the server
// picks one.
export function watchMatch(settings: { seed?: number } = {}) {
  return (onMessage: (message: Message) => void, onClose: (code: number) => void) =>
    connect('/ws/watch', settings, onMessage, onClose)
}

// Opens a game against bots, chosen by settings, when the function it returns is called.
export function playGame(settings: PlaySettings) {
  return (onMessage: (message: Message) => void, onClose: (code: number) => void) =>
    connect('/ws/play', settings, onMessage, onClose)
}
