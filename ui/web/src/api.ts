import type { Message } from './protocol.ts'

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

export type Connection = {
  // Sends a message to the server, once connected.
  send: (message: object) => void
  // Stops listening and closes the connection.
  close: () => void
}

// Opens one of the server's sockets and sends start once connected. Calls onMessage with each
// message the server sends, and onClose when the connection ends or can't be made, which also
// happens once the server has nothing more to say.
function connect(
  path: string,
  onMessage: (message: Message) => void,
  onClose: () => void,
): Connection {
  const socket = new WebSocket(`ws://${location.host}${path}`)
  socket.onopen = () => socket.send(JSON.stringify({ type: 'start' }))
  socket.onmessage = (event) => onMessage(JSON.parse(event.data))
  socket.onclose = onClose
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

// Asks the server to play a match between bots.
export function watchMatch(onMessage: (message: Message) => void, onClose: () => void) {
  return connect('/ws/watch', onMessage, onClose)
}

// Asks the server for a game against bots, with you in the first seat.
export function playGame(onMessage: (message: Message) => void, onClose: () => void) {
  return connect('/ws/play', onMessage, onClose)
}
