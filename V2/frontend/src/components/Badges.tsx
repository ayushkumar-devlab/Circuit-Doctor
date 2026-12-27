import {
  AlertTriangle,
  ArrowDown,
  CheckCircle2,
  CircleDot,
  HelpCircle,
  MinusCircle,
  Search,
  ShieldAlert,
  XCircle,
} from 'lucide-react'
import type {
  ClaimTag,
  HypothesisStatus,
  SessionStatus,
  VerdictType,
} from '../types/api'

export function ClaimTagBadge({ tag }: { tag: ClaimTag }) {
  if (tag === 'OBSERVED') {
    return (
      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-mono uppercase border border-primary text-primary rounded-sm">
        <CheckCircle2 className="w-3 h-3" aria-hidden="true" />
        Seen in photo
      </span>
    )
  }
  if (tag === 'STUDENT_ENTERED') {
    return (
      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-mono uppercase border border-info text-info rounded-sm">
        <CheckCircle2 className="w-3 h-3" aria-hidden="true" />
        Entered by you
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-mono uppercase border border-warning text-warning rounded-sm">
      <HelpCircle className="w-3 h-3" aria-hidden="true" />
      Uncertain
    </span>
  )
}

export function ManualModeBadge() {
  return (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-mono uppercase border border-warning bg-warning/10 text-warning rounded-sm">
      <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
      Manual checks
    </span>
  )
}

export function HypothesisStatusBadge({ status }: { status: HypothesisStatus }) {
  switch (status) {
    case 'open':
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-mono uppercase border border-warning/60 bg-warning/10 text-warning rounded-full">
          <HelpCircle className="w-3 h-3" aria-hidden="true" />
          Needs checking
        </span>
      )
    case 'supported':
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-mono uppercase border border-danger/60 bg-danger/10 text-danger rounded-full">
          <CircleDot className="w-3 h-3" aria-hidden="true" />
          Evidence supports it
        </span>
      )
    case 'weakened':
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-mono uppercase border border-info/60 bg-info/10 text-info rounded-full">
          <ArrowDown className="w-3 h-3" aria-hidden="true" />
          Less likely
        </span>
      )
    case 'eliminated':
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-mono uppercase border border-neutral/60 bg-neutral/10 text-neutral rounded-full">
          <MinusCircle className="w-3 h-3" aria-hidden="true" />
          Ruled out
        </span>
      )
  }
}

export function SessionStatusBadge({ status }: { status: SessionStatus }) {
  switch (status) {
    case 'Investigating':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-mono uppercase border border-info bg-info/10 text-info rounded-full">
          <Search className="w-3.5 h-3.5" aria-hidden="true" />
          Investigating
        </span>
      )
    case 'Partially verified':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-mono uppercase border border-warning bg-warning/10 text-warning rounded-full">
          <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
          Partially verified
        </span>
      )
    case 'Resolved':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-mono uppercase border border-primary bg-primary/10 text-primary rounded-full">
          <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
          Resolved
        </span>
      )
    case 'Unresolved':
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-mono uppercase border border-danger bg-danger/10 text-danger rounded-full">
          <ShieldAlert className="w-3.5 h-3.5" aria-hidden="true" />
          Unresolved
        </span>
      )
  }
}

export function VerdictBadge({ verdict }: { verdict: VerdictType | string }) {
  if (verdict === 'MATCH') {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono font-semibold uppercase border border-primary bg-primary/15 text-primary rounded-sm">
        <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
        Matches reference
      </span>
    )
  }
  if (verdict === 'MISMATCH') {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono font-semibold uppercase border border-danger bg-danger/15 text-danger rounded-sm">
        <XCircle className="w-4 h-4" aria-hidden="true" />
        Different from reference
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono font-semibold uppercase border border-warning bg-warning/15 text-warning rounded-sm">
      <HelpCircle className="w-4 h-4" aria-hidden="true" />
      Cannot compare yet
    </span>
  )
}
