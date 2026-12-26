import { useEffect, useState } from 'react'
import { ArrowLeft, CheckCircle2, Printer, ShieldAlert } from 'lucide-react'
import { ChamferPanel } from '../components/ChamferPanel'
import {
  ClaimTagBadge,
  HypothesisStatusBadge,
  ManualModeBadge,
  SessionStatusBadge,
  VerdictBadge,
} from '../components/Badges'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { apiClient } from '../services/api'
import type { SessionReportResponse } from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import {
  formatComponentName,
  formatMeasurementTolerance,
  formatMeasurementUnit,
  formatStudentText,
} from '../utils/formatters'

interface ReportPageProps {
  sessionId: string
  onBack: () => void
}

export function ReportPage({ sessionId, onBack }: ReportPageProps) {
  const [report, setReport] = useState<SessionReportResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    apiClient
      .getReport(sessionId)
      .then((res) => {
        if (!cancelled) setReport(res)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(
            formatApiErrorMessage(err, 'Failed to load diagnostic report.')
          )
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [sessionId])

  if (loading) {
    return <LoadingSkeleton message="Analysing evidence..." />
  }

  if (error || !report) {
    return (
      <div className="space-y-4">
        <div
          role="alert"
          className="border border-danger bg-danger/10 text-danger p-4 rounded-sm text-sm font-mono"
        >
          {error || 'Report unavailable.'}
        </div>
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm border border-border rounded-sm"
        >
          <ArrowLeft className="w-4 h-4" aria-hidden="true" />
          Back
        </button>
      </div>
    )
  }

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 no-print">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm border border-border text-text hover:bg-surface-raised rounded-sm"
        >
          <ArrowLeft className="w-4 h-4" aria-hidden="true" />
          Back to Workbench
        </button>

        <button
          type="button"
          onClick={() => window.print()}
          className="chamfer inline-flex items-center gap-2 px-4 py-1.5 bg-primary text-bg font-semibold text-sm hover:opacity-90"
        >
          <Printer className="w-4 h-4" aria-hidden="true" />
          Print / Save as PDF
        </button>
      </div>

      <ChamferPanel
        label="DIAGNOSTIC REPORT"
        rightSlot={
          <div className="flex flex-wrap items-center gap-2">
            {report.diagnostic_mode === 'manual_only' && <ManualModeBadge />}
            <SessionStatusBadge status={report.final_status} />
          </div>
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
            <div>
              <span className="text-text-muted print-muted">Session ID: </span>
              <span className="font-mono break-all">{report.session_id}</span>
            </div>
            <div>
              <span className="text-text-muted print-muted">Data Source: </span>
              <span className="font-mono">
                {report.circuit_source === 'demo_example'
                  ? 'Prepared NE555 Demo Example'
                  : report.circuit_source === 'student_manual'
                    ? 'Entered manually'
                    : 'Detected from photo and confirmed'}
              </span>
            </div>
            <div>
              <span className="text-text-muted print-muted">Updated: </span>
              <span className="font-mono">
                {new Date(report.updated_at).toLocaleString()}
              </span>
            </div>
          </div>

          {report.diagnostic_mode === 'manual_only' && (
            <div className="border border-warning/60 bg-warning/10 p-3 rounded-sm text-xs text-text">
              <strong className="text-warning">Manual circuit entry:</strong>{' '}
              This circuit was entered manually rather than detected from a photograph. Expected values are based
              on the available NE555 reference data. For unsupported circuits, expected values are shown as{' '}
              <span className="font-mono">Not available</span>.
            </div>
          )}

          {report.circuit_source === 'demo_example' && (
            <div className="border border-info/50 bg-info/10 p-3 rounded-sm text-xs text-text">
              <strong className="text-info">Prepared demo report:</strong>{' '}
              Circuit values and theoretical timing are calculated example data,
              not measurements from physical hardware.
            </div>
          )}

          <div
            className={`border p-3 rounded-sm flex items-start gap-2.5 ${
              report.verified
                ? 'border-primary bg-primary/10'
                : 'border-warning bg-warning/10'
            }`}
          >
            {report.verified ? (
              <CheckCircle2
                className="w-5 h-5 text-primary shrink-0 mt-0.5"
                aria-hidden="true"
              />
            ) : (
              <ShieldAlert
                className="w-5 h-5 text-warning shrink-0 mt-0.5"
                aria-hidden="true"
              />
            )}
            <div className="text-sm">
              <div className="font-semibold">
                {report.verified
                  ? 'Circuit Verified'
                  : `Not Fully Verified (${report.final_status})`}
              </div>
              {report.resolved_by_verdict_id && (
                <div className="font-mono text-xs text-text-muted print-muted">
                  Resolved by verdict: {report.resolved_by_verdict_id}
                </div>
              )}
            </div>
          </div>

          <div>
            <h3 className="text-xs uppercase tracking-wider text-text-muted print-muted">
              Problem Description
            </h3>
            <p className="text-sm mt-1">{formatStudentText(report.problem_description)}</p>
          </div>
        </div>
      </ChamferPanel>

      <ChamferPanel label="CONFIRMED CIRCUIT &amp; COMPONENTS">
        <div className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-sm">
            <div>
              <div className="text-xs text-text-muted print-muted">Topology</div>
              <div className="font-mono">
                {report.confirmed_circuit?.topology || 'Unconfirmed'}
              </div>
            </div>
            <div>
              <div className="text-xs text-text-muted print-muted">Variant</div>
              <div className="font-mono">
                {report.confirmed_circuit?.variant || '—'}
              </div>
            </div>
            <div>
              <div className="text-xs text-text-muted print-muted">Supply voltage</div>
              <div className="font-mono tabular-nums">
                {report.confirmed_circuit?.vcc_volts !== null &&
                report.confirmed_circuit?.vcc_volts !== undefined
                  ? `${report.confirmed_circuit.vcc_volts} V`
                  : 'Not available'}
              </div>
            </div>
          </div>

          <div>
            <h3 className="text-xs uppercase tracking-wider text-text-muted print-muted mb-2">
              Components ({report.components.length})
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {report.components.map((c, idx) => (
                <div
                  key={idx}
                  className="border border-border p-2 rounded-sm flex items-center justify-between text-xs"
                >
                  <span className="font-mono">
                    {formatComponentName(c.name, c.kind)}
                  </span>
                  <div className="flex items-center gap-2">
                    <span className="font-mono tabular-nums">
                      {c.value !== null && c.value !== undefined
                        ? `${c.value} ${formatMeasurementUnit(c.unit)}`
                        : '—'}
                    </span>
                    <ClaimTagBadge tag={c.tag} />
                  </div>
                </div>
              ))}
            </div>
          </div>

          {report.connections.length > 0 && (
            <div>
              <h3 className="text-xs uppercase tracking-wider text-text-muted print-muted mb-2">
                Connections ({report.connections.length})
              </h3>
              <ul className="space-y-1 text-xs font-mono">
                {report.connections.map((conn, idx) => (
                  <li key={idx} className="flex items-center justify-between border border-border px-2 py-1 rounded-sm">
                    <span>
                      {formatStudentText(conn.from_node)} → {formatStudentText(conn.to_node)}
                    </span>
                    <ClaimTagBadge tag={conn.tag} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </ChamferPanel>

      <ChamferPanel label={`TESTS PERFORMED (${report.tests_performed.length})`}>
        {report.tests_performed.length === 0 ? (
          <p className="text-sm text-text-muted print-muted">
            No diagnostic tests issued.
          </p>
        ) : (
          <ul className="space-y-2 text-xs">
            {report.tests_performed.map((t) => (
              <li
                key={t.test_id}
                className="border border-border p-2.5 rounded-sm space-y-1"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono font-semibold">
                    {t.test_id}: {formatStudentText(t.objective)}
                  </span>
                  <span className="font-mono uppercase text-text-muted print-muted">
                    {t.completed ? 'COMPLETED' : 'PENDING'}
                  </span>
                </div>
                <div className="font-mono text-text-muted print-muted">
                  Instrument: {formatStudentText(t.instrument)} | Point: {formatStudentText(t.test_point)} | Expected:{' '}
                  {formatStudentText(t.expected_result_text) || 'Not available'}
                </div>
              </li>
            ))}
          </ul>
        )}
      </ChamferPanel>

      {report.software_analysis && (
        <ChamferPanel
          label="CALCULATED CIRCUIT ANALYSIS"
          rightSlot={
            <span className="px-2 py-0.5 text-[10px] font-mono uppercase border border-info/50 bg-info/10 text-info rounded-sm">
              {report.software_analysis.source_label} — NOT MEASURED OR SIMULATED
            </span>
          }
        >
          {report.software_analysis.supported ? (
            <div className="space-y-2 text-xs">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 font-mono tabular-nums">
                <div>Frequency: {report.software_analysis.frequency_hz} Hz</div>
                <div>
                  Period: {((report.software_analysis.period_s ?? 0) * 1000).toFixed(2)} ms
                </div>
                <div>
                  tH: {((report.software_analysis.t_high_s ?? 0) * 1000).toFixed(2)} ms
                </div>
                <div>
                  tL: {((report.software_analysis.t_low_s ?? 0) * 1000).toFixed(2)} ms
                </div>
                <div>Duty: {report.software_analysis.output_waveform_duty_cycle}%</div>
              </div>
              <p className="text-text-muted print-muted">
                {report.software_analysis.notes}
              </p>
            </div>
          ) : (
            <p className="text-xs text-text-muted print-muted">
              {report.software_analysis.notes}
            </p>
          )}
        </ChamferPanel>
      )}

      <ChamferPanel label="MEASUREMENTS &amp; COMPARISONS">
        {report.measurements.length === 0 ? (
          <p className="text-sm text-text-muted print-muted">
            No measurements recorded.
          </p>
        ) : (
          <div className="space-y-3">
            {report.measurements.map((m, idx) => (
              <div
                key={idx}
                className="border border-border p-3 rounded-sm space-y-2 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono font-semibold">
                    {m.test_id} — {formatStudentText(m.target_quantity)}
                  </span>
                  <VerdictBadge verdict={m.verdict} />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono tabular-nums">
                  <div>
                    Expected:{' '}
                    {m.expected_value !== null && m.expected_value !== undefined
                      ? `${m.expected_value} ${formatMeasurementUnit(m.expected_unit)}`
                      : 'Not available'}
                  </div>
                  <div>
                    Measured:{' '}
                    {m.measured_value !== null && m.measured_value !== undefined
                      ? `${m.measured_value} ${formatMeasurementUnit(m.measured_unit)}`
                      : '—'}
                  </div>
                  <div>
                    Tolerance:{' '}
                    {formatMeasurementTolerance({
                      tolerancePct: m.tolerance_pct,
                      toleranceAbs: m.tolerance_abs,
                      unit: m.expected_unit,
                      emptyLabel: 'None',
                    })}
                  </div>
                </div>
                <p>{formatStudentText(m.reasoning)}</p>
                {m.tolerance_justification && (
                  <p className="text-text-muted print-muted">
                    Tolerance basis: {formatStudentText(m.tolerance_justification)}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
      </ChamferPanel>

      <ChamferPanel label="HYPOTHESIS HISTORY">
        {report.hypothesis_history.length === 0 ? (
          <p className="text-sm text-text-muted print-muted">
            No hypotheses recorded.
          </p>
        ) : (
          <ul className="space-y-2">
            {report.hypothesis_history.map((h) => (
              <li
                key={h.id}
                className="border border-border p-2.5 rounded-sm text-xs space-y-1"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold">
                    {h.id}: {formatStudentText(h.title)}
                  </span>
                  <HypothesisStatusBadge status={h.status} />
                </div>
                <p className="text-text-muted print-muted">
                  {formatStudentText(h.evidence_summary)}
                </p>
                {h.rationale && <p>{formatStudentText(h.rationale)}</p>}
              </li>
            ))}
          </ul>
        )}
      </ChamferPanel>

      {(report.unresolved_issues.length > 0 ||
        report.missing_information.length > 0) && (
        <ChamferPanel label="UNRESOLVED ISSUES &amp; MISSING INFORMATION">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div>
              <h3 className="uppercase tracking-wider text-text-muted print-muted mb-1">
                Unresolved Issues
              </h3>
              {report.unresolved_issues.length === 0 ? (
                <p className="text-text-muted">None</p>
              ) : (
                <ul className="list-disc list-inside space-y-0.5">
                  {report.unresolved_issues.map((item, i) => (
                    <li key={i}>{item}</li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h3 className="uppercase tracking-wider text-text-muted print-muted mb-1">
                Missing Information
              </h3>
              {report.missing_information.length === 0 ? (
                <p className="text-text-muted">None</p>
              ) : (
                <ul className="list-disc list-inside space-y-0.5">
                  {report.missing_information.map((item, i) => (
                    <li key={i}>{item}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </ChamferPanel>
      )}
    </div>
  )
}
