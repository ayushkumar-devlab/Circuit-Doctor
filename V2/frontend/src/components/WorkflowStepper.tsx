import type { WorkflowStep } from '../types/api'

const STEPS: WorkflowStep[] = [
  'OBSERVE',
  'INVESTIGATE',
  'TEST',
  'ANALYSE',
  'ADAPT',
  'VERIFY',
]

export function WorkflowStepper({ current }: { current: WorkflowStep }) {
  const currentIdx = STEPS.indexOf(current)

  return (
    <nav aria-label="Diagnostic workflow steps" className="w-full overflow-x-auto">
      <ol className="flex items-center gap-1.5 min-w-max">
        {STEPS.map((step, idx) => {
          const isCurrent = step === current
          const isDone = idx < currentIdx
          return (
            <li key={step} className="flex items-center gap-1.5">
              <div
                aria-current={isCurrent ? 'step' : undefined}
                className={`px-2.5 py-1 border font-display text-xs uppercase tracking-wide rounded-sm transition-colors ${
                  isCurrent
                    ? 'border-primary bg-primary/15 text-primary'
                    : isDone
                    ? 'border-border bg-surface-raised text-text'
                    : 'border-border bg-surface text-text-muted'
                }`}
              >
                <span className="font-mono text-[11px] mr-1 opacity-75">
                  0{idx + 1}
                </span>
                {step}
              </div>
              {idx < STEPS.length - 1 && (
                <span className="text-border font-mono text-xs" aria-hidden="true">
                  /
                </span>
              )}
            </li>
          )
        })}
      </ol>
    </nav>
  )
}
