export function LoadingSkeleton({
  message = 'Analysing evidence...',
}: {
  message?: string
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="border border-border bg-surface p-4 rounded-sm space-y-3"
    >
      <div className="flex items-center justify-between">
        <span className="font-mono text-xs text-info uppercase tracking-wider">
          {message}
        </span>
        <span className="font-mono text-xs text-text-muted">WAIT</span>
      </div>
      <div className="space-y-2 animate-pulse">
        <div className="h-3 bg-surface-raised rounded-sm w-3/4" />
        <div className="h-3 bg-surface-raised rounded-sm w-full" />
        <div className="h-3 bg-surface-raised rounded-sm w-5/6" />
      </div>
    </div>
  )
}
