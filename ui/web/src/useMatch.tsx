import { useEffect, useRef, useState } from 'react'
import type { Connection } from './api.ts'
import { usePlayback, type StopBefore } from './Playback.tsx'
import type { Message, TableMessage } from './protocol.ts'

// What to say when the server can't be reached.
export const NO_SERVER = (
  <>
    Couldn't reach the poker server. Is <code>python ui/play.py</code> running? Reload this page to
    try again.
  </>
)

type Open = (onMessage: (message: Message) => void, onClose: () => void) => Connection

// Follows a match from the server, opened with open, and plays it back at a pace you can follow,
// stopping before the messages stopBefore picks out. The server sends everything as soon as it
// happens. Loading the page starts a new match.
export function useMatch(open: Open, stopBefore?: StopBefore) {
  // Every message so far. A long match has thousands, so they're added to one list rather than
  // copied into a new one each time, and setReceived tells React when there's another.
  const messages = useRef<TableMessage[]>([]).current
  const [, setReceived] = useState(0)
  // An error before the match starts means the server couldn't start it, and it never will.
  const [error, setError] = useState<string | null>(null)
  // Errors once it has started, which say why the server turned down a move. The match goes on.
  const [refusals, setRefusals] = useState<string[]>([])
  const [lost, setLost] = useState(false)
  const connection = useRef<Connection | null>(null)
  const playback = usePlayback(messages, stopBefore)

  useEffect(() => {
    // The server closes the connection once it has said all it has to say.
    let finished = false
    const opened = open(
      (message) => {
        if (message.type === 'error') {
          if (messages.length > 0) {
            setRefusals((before) => [...before, message.message])
            return
          }
          finished = true
          setError(message.message)
          return
        }
        messages.push(message)
        setReceived(messages.length)
        if (message.type === 'match_over') finished = true
      },
      () => {
        if (!finished) setLost(true)
      },
    )
    connection.current = opened
    return opened.close
  }, [messages, open])

  return {
    messages,
    playback,
    // What stops the match from going on, if anything. A lost connection only matters once
    // everything that did arrive has been played.
    problem: error ?? (lost && !playback.waiting ? NO_SERVER : null),
    refusals,
    send: (message: object) => connection.current!.send(message),
  }
}
