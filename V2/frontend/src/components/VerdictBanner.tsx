import { AlertTriangle } from 'lucide-react'
import type { ComparisonVerdict, TestStep } from '../types/api'
import { sanitizeErrorText } from '../utils/errors'
import {
  formatMeasurementTolerance,
  formatMeasurementUnit,
  formatStudentText,
} from '../utils/formatters'
import { VerdictBadge } from './Badges'

interface VerdictBannerProps {
  verdict: ComparisonVerdict
  aiFollowupError?: string | null
  nextTest?: TestStep | null
  isNe555?: boolean
}

function formatQuantity(
  val: number | string | null | undefined,
  unit: string | null | undefined
): string {
  if (val === null || val === undefined) return 'Not available'
  const displayUnit = formatMeasurementUnit(unit)
  return displayUnit && displayUnit !== 'LOGIC' ? `${val} ${displayUnit}` : String(val)
}

export function VerdictBanner({
  verdict,
  aiFollowupError,
  nextTest,
  isNe555 = false,
}: VerdictBannerProps) {
  const formatCtx = { isNe555 }
  const borderClass =
    verdict.verdict === 'MATCH'
      ? 'border-primary bg-primary/5'
      : verdict.verdict === 'MISMATCH'
      ? 'border-danger bg-danger/5'
      : 'border-warning bg-warning/5'

  return (
    <div className={`border ${borderClass} p-4 rounded-sm space-y-3`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <VerdictBadge verdict={verdict.verdict} />
        </div>
        <span className="text-xs text-text-muted">
          Reading comparison
        </span>
      </div>

      {/* Expected vs Measured side-by-side */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="border border-border bg-surface p-2.5 rounded-sm">
          <div className="text-xs text-text-muted">Expected value</div>
          <div className="font-mono text-sm text-text tabular-nums mt-0.5">
            {formatQuantity(verdict.expected_value, verdict.expected_unit)}
          </div>
        </div>
        <div className="border border-border bg-surface p-2.5 rounded-sm">
          <div className="text-xs text-text-muted">Your reading</div>
          <div className="font-mono text-sm text-text tabular-nums mt-0.5">
            {formatQuantity(verdict.measured_value, verdict.measured_unit)}
          </div>
        </div>
        <div className="border border-border bg-surface p-2.5 rounded-sm">
          <div className="text-xs text-text-muted">Allowed difference</div>
          <div className="font-mono text-sm text-text tabular-nums mt-0.5">
            {formatMeasurementTolerance({
              tolerancePct: verdict.tolerance_pct,
              toleranceAbs: verdict.tolerance_abs,
              unit: verdict.expected_unit,
              preferAbs: true,
              emptyLabel: 'Not established',
            })}
          </div>
          <p className="text-xs text-text-muted">The expected value is a reference. Your reading is the actual value you entered.</p>
        </div>
      </div>

      <p className="text-sm text-text">{formatStudentText(verdict.reasoning, formatCtx)}</p>

      {verdict.tolerance_justification && (
        <p className="text-xs text-text-muted">
          Why this difference is allowed:{' '}
          <span className="font-mono text-text">
            {formatStudentText(verdict.tolerance_justification, formatCtx)}
          </span>
        </p>
      )}

      {nextTest && (
        <div className="text-sm text-info border-t border-border pt-2">
          Next check: {formatStudentText(nextTest.objective, formatCtx)}
        </div>
      )}

      {aiFollowupError && (
        <div
          role="status"
          aria-live="polite"
          className="border border-warning bg-warning/10 text-warning p-3 rounded-sm text-xs flex items-start gap-2.5"
        >
          <AlertTriangle
            className="w-4 h-4 shrink-0 mt-0.5"
            aria-hidden="true"
          />
          <div className="space-y-1">
            <div className="font-semibold">
              Reading saved — more explanation unavailable
            </div>
            <p className="text-text">
              {sanitizeErrorText(
                aiFollowupError,
                'Additional explanation could not be generated. Your measurement and comparison above are safely saved.'
              )}
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
