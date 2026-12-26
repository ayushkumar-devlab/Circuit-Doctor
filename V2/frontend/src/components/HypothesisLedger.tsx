import { useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import type { Hypothesis } from '../types/api'
import { formatStudentText } from '../utils/formatters'
import { ClaimTagBadge, HypothesisStatusBadge } from './Badges'

export function HypothesisLedger({
  hypotheses,
}: {
  hypotheses: Hypothesis[]
}) {
  const [showEliminated, setShowEliminated] = useState(false)

  const active = hypotheses.filter((h) => h.status !== 'eliminated')
  const eliminated = hypotheses.filter((h) => h.status === 'eliminated')

  if (hypotheses.length === 0) {
    return (
      <p className="text-sm text-text-muted">
        No fault hypotheses registered yet.
      </p>
    )
  }

  return (
    <div className="space-y-3">
      <div className="space-y-2.5">
        {active.map((hyp) => (
          <div
            key={hyp.id}
            className="border border-border bg-surface-raised/60 p-3 rounded-sm space-y-1.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <span className="font-mono text-xs text-text-muted">
                {hyp.id}
              </span>
              <div className="flex items-center gap-1.5">
                <ClaimTagBadge tag={hyp.tag} />
                <HypothesisStatusBadge status={hyp.status} />
              </div>
            </div>
            <h3 className="text-sm font-semibold text-text">{formatStudentText(hyp.title)}</h3>
            <p className="text-xs text-text-muted">{formatStudentText(hyp.evidence_summary)}</p>
            {hyp.rationale && (
              <p className="text-xs text-text border-t border-border/60 pt-1.5">
                {formatStudentText(hyp.rationale)}
              </p>
            )}
          </div>
        ))}
      </div>

      {eliminated.length > 0 && (
        <div className="border-t border-border pt-2">
          <button
            type="button"
            onClick={() => setShowEliminated((prev) => !prev)}
            className="flex items-center gap-1.5 text-xs font-mono text-text-muted hover:text-text"
          >
            {showEliminated ? (
              <ChevronDown className="w-3.5 h-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="w-3.5 h-3.5" aria-hidden="true" />
            )}
            Eliminated hypotheses ({eliminated.length})
          </button>

          {showEliminated && (
            <div className="mt-2 space-y-2">
              {eliminated.map((hyp) => (
                <div
                  key={hyp.id}
                  className="border border-border/60 bg-surface p-2.5 rounded-sm space-y-1 opacity-80"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="font-mono text-xs text-neutral">
                      {hyp.id}
                    </span>
                    <HypothesisStatusBadge status={hyp.status} />
                  </div>
                  <h3 className="text-xs font-medium text-neutral line-through">
                    {hyp.title}
                  </h3>
                  {hyp.rationale && (
                    <p className="text-xs text-text-muted">{formatStudentText(hyp.rationale)}</p>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
