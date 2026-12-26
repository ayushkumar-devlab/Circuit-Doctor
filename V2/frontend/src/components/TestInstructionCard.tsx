import { AlertOctagon, CheckSquare, Compass, Wrench } from 'lucide-react'
import type { TestStep } from '../types/api'
import { formatMeasurementUnit, formatStudentText } from '../utils/formatters'

interface TestInstructionCardProps {
  test: TestStep
  isActive?: boolean
}

export function TestInstructionCard({
  test,
  isActive = true,
}: TestInstructionCardProps) {
  return (
    <article
      className={`border border-border border-l-4 ${
        test.completed
          ? 'border-l-neutral bg-surface/70'
          : isActive
          ? 'border-l-info bg-surface'
          : 'border-l-border bg-surface'
      } p-4 rounded-sm space-y-3`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-display text-xs uppercase text-info">
            {test.test_id}
          </span>
          {test.completed && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-mono uppercase border border-neutral text-neutral rounded-full">
              <CheckSquare className="w-3 h-3" aria-hidden="true" />
              COMPLETED
            </span>
          )}
        </div>
        {test.investigates_hypothesis_ids.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            <span className="text-xs text-text-muted">Investigates:</span>
            {test.investigates_hypothesis_ids.map((hid) => (
              <span
                key={hid}
                className="px-1.5 py-0.5 text-xs font-mono border border-border bg-surface-raised text-text rounded-sm"
              >
                {hid}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* 1. Objective */}
      <div>
        <div className="text-xs uppercase tracking-wider text-text-muted">
          Objective
        </div>
        <p className="text-sm font-medium text-text mt-0.5">{formatStudentText(test.objective)}</p>
      </div>

      {/* 2. Instrument & 3. Test point */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
        <div className="border border-border bg-surface-raised/50 p-2.5 rounded-sm">
          <div className="flex items-center gap-1.5 text-xs text-text-muted">
            <Wrench className="w-3.5 h-3.5 text-info" aria-hidden="true" />
            Instrument
          </div>
          <div className="font-mono text-sm text-text mt-0.5">
            {formatStudentText(test.instrument)}
          </div>
        </div>
        <div className="border border-border bg-surface-raised/50 p-2.5 rounded-sm">
          <div className="flex items-center gap-1.5 text-xs text-text-muted">
            <Compass className="w-3.5 h-3.5 text-info" aria-hidden="true" />
            Test point
          </div>
          <div className="font-mono text-sm text-text mt-0.5">
            {formatStudentText(test.test_point)}
          </div>
        </div>
      </div>

      {/* Safety (visible before procedure per DESIGN.md) */}
      <div className="border border-danger/50 bg-danger/10 p-2.5 rounded-sm flex items-start gap-2">
        <AlertOctagon
          className="w-4 h-4 text-danger shrink-0 mt-0.5"
          aria-hidden="true"
        />
        <div className="text-xs text-text">
          <span className="font-mono uppercase text-danger font-semibold mr-1.5">
            Safety:
          </span>
          {formatStudentText(test.safety)}
        </div>
      </div>

      {/* 4. Procedure (numbered) */}
      <div>
        <div className="text-xs uppercase tracking-wider text-text-muted mb-1">
          Procedure
        </div>
        <ol className="list-decimal list-inside space-y-1 text-sm text-text">
          {test.procedure.map((step, idx) => (
            <li key={idx} className="leading-relaxed">
              {formatStudentText(step)}
            </li>
          ))}
        </ol>
      </div>

      {/* 5. Calculated or reference result */}
      <div className="border-t border-border pt-2.5 flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="text-xs uppercase tracking-wider text-text-muted mr-2">
            Expected result:
          </span>
          <span
            className={`font-mono text-sm tabular-nums ${
              test.expected_result_text === 'Unknown' ||
              test.expected_result_text === 'Not available'
                ? 'text-warning'
                : 'text-primary'
            }`}
          >
            {formatStudentText(test.expected_result_text) || 'Not available'}
          </span>
          {test.expected_unit &&
            test.expected_result_text !== 'Unknown' &&
            test.expected_result_text !== 'Not available' && (
            <span className="font-mono text-xs text-text-muted ml-1">
              ({formatMeasurementUnit(test.expected_unit)})
            </span>
          )}
        </div>
        {test.tolerance_justification && (
          <div className="text-xs text-text-muted">
            Tolerance basis:{' '}
            <span className="font-mono text-text">
              {test.tolerance_justification}
            </span>
          </div>
        )}
      </div>

      {test.repeat_reason && (
        <div className="text-xs text-warning font-mono">
          Repeat reason: {test.repeat_reason}
        </div>
      )}
    </article>
  )
}
