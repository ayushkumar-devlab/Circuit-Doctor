import type { WorkflowStep } from '../types/api'

const STEPS: WorkflowStep[] = [
  'OBSERVE',
  'INVESTIGATE',
  'TEST',
  'ANALYSE',
  'ADAPT',
  'VERIFY',
]

const STEP_LABELS: Record<WorkflowStep, string> = {
  OBSERVE: 'Describe',
  INVESTIGATE: 'Plan checks',
  TEST: 'Measure',
  ANALYSE: 'Compare results',
  ADAPT: 'Review causes',
  VERIFY: 'Confirm',
}

export function WorkflowStepper({ current }: { current: WorkflowStep }) {
  const currentIdx = STEPS.indexOf(current)

  return (
    <nav aria-label="Diagnostic workflow steps" className="w-full sm:overflow-x-auto">
      <ol className="grid grid-cols-2 gap-1.5 sm:flex sm:items-center sm:gap-1.5 sm:min-w-max">
        {STEPS.map((step, idx) => {
          const isCurrent = step === current
          const isDone = idx < currentIdx
          return (
            <li key={step} className="flex items-center gap-1.5">
              <div
                aria-current={isCurrent ? 'step' : undefined}
                className={`w-full sm:w-auto px-2 py-1 sm:px-2.5 border font-display text-xs uppercase tracking-wide rounded-sm transition-colors whitespace-nowrap ${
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
                {STEP_LABELS[step]}
              </div>
              {idx < STEPS.length - 1 && (
                <span className="hidden sm:inline text-border font-mono text-xs" aria-hidden="true">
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
