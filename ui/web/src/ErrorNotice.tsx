import type { ReactNode } from 'react'

const START_SERVER = <code>python ui/play.py</code>

// What to say when the server can't be reached.
export const NO_SERVER = (
  <>Couldn't reach the poker server. Check that {START_SERVER} is running, then try again.</>
)

// What to say when the server goes away during a match. It keeps no matches, so there's no going
// back to this one.
export const SERVER_LOST = (
  <>
    Lost the connection to the poker server, so this can't go on. Check that {START_SERVER} is
    running, then start over.
  </>
)

// What to say when the server crashed during a match. It doesn't say what went wrong, which only
// the server's log has.
export const SERVER_CRASHED = (
  <>
    Something went wrong on the poker server, so this can't go on. The terminal running{' '}
    {START_SERVER} has the details. You can start over.
  </>
)

type ErrorNoticeProps = {
  // What went wrong, and what to do about it.
  children: ReactNode
  // What the button says, and what it does.
  action: string
  onAction: () => void
}

// What stopped the page from going on, read out as it comes up, with a button to get going again.
export default function ErrorNotice({ children, action, onAction }: ErrorNoticeProps) {
  return (
    <div className="error-notice">
      <p className="error" role="alert">
        {children}
      </p>
      <button onClick={onAction}>{action}</button>
    </div>
  )
}
