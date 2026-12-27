import { useEffect, useState } from 'react'

export function LoadingSkeleton({
  message = 'Checking the circuit information...',
  detail,
  showElapsedHint = false,
  action,
}: {
  message?: string
  detail?: string
  showElapsedHint?: boolean
  action?: { label: string; onClick: () => void }
}) {
  const [elapsedSeconds, setElapsedSeconds] = useState(0)

  useEffect(() => {
    setElapsedSeconds(0)
    const id = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1)
    }, 1000)
    return () => clearInterval(id)
  }, [message])

  return (
    <div
      role="status"
      aria-live="polite"
      className="border border-border bg-surface p-4 rounded-sm space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-mono text-xs text-info uppercase tracking-wider">
          {message}
          {elapsedSeconds >= 3 ? ` (${elapsedSeconds}s)` : ''}
        </span>
        {action && (
          <button
            type="button"
            onClick={action.onClick}
            className="text-xs font-mono text-text-muted hover:text-text underline"
          >
            {action.label}
          </button>
        )}
      </div>
      {detail && <p className="text-xs text-text-muted">{detail}</p>}
      {showElapsedHint && elapsedSeconds >= 5 && (
        <p className="text-xs text-warning">
          Still waiting on the server. If it was asleep, waking it up can take 30–50 seconds.
        </p>
      )}
      <div className="space-y-2 animate-pulse">
        <div className="h-3 bg-surface-raised rounded-sm w-3/4" />
        <div className="h-3 bg-surface-raised rounded-sm w-full" />
        <div className="h-3 bg-surface-raised rounded-sm w-5/6" />
      </div>
    </div>
  )
}
