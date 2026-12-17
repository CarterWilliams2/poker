import { useEffect, useRef, useState, type ReactNode } from 'react'
import { CRASHED, type Connection } from './api.ts'
import { NO_SERVER, SERVER_CRASHED, SERVER_LOST } from './ErrorNotice.tsx'
import { usePlayback, type StopBefore } from './Playback.tsx'
import type { Message, TableMessage } from './protocol.ts'

type Open = (onMessage: (message: Message) => void, onClose: (code: number) => void) => Connection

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
  // What to say about a connection that ended too soon.
  const [lost, setLost] = useState<ReactNode>(null)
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
      (code) => {
        if (finished) return
        setLost(code === CRASHED ? SERVER_CRASHED : messages.length > 0 ? SERVER_LOST : NO_SERVER)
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
    problem: error ?? (playback.waiting ? null : lost),
    refusals,
    send: (message: object) => connection.current!.send(message),
  }
}
