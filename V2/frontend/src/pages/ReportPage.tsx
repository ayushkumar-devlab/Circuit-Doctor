import { useEffect, useState } from 'react'
import { ArrowLeft, ChevronDown, Printer, ShieldAlert } from 'lucide-react'
import { VerdictBadge } from '../components/Badges'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { apiClient } from '../services/api'
import type { SessionReportResponse, TestStep } from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import {
  formatComponentName,
  formatMeasurementTolerance,
  formatMeasurementUnit,
  formatStudentText,
  isNe555Circuit,
} from '../utils/formatters'

interface ReportPageProps {
  sessionId: string
  onBack: () => void
}

function expectedTestValue(test: TestStep, isNe555: boolean): string {
  if (test.expected_numeric !== null && test.expected_numeric !== undefined) {
    return `${test.expected_numeric} ${formatMeasurementUnit(test.expected_unit)}`
  }
  return formatStudentText(test.expected_result_text, { isNe555 }) || 'Not available'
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
      .then((response) => {
        if (!cancelled) setReport(response)
      })
      .catch((caught) => {
        if (!cancelled) {
          setError(formatApiErrorMessage(caught, 'Could not load this report. Please try again.'))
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
    return (
      <LoadingSkeleton
        message="Loading diagnostic report..."
        detail="Fetching your circuit summary and recorded checks."
        showElapsedHint
      />
    )
  }

  if (error || !report) {
    return (
      <div className="space-y-4">
        <div role="alert" className="border border-danger bg-danger/10 p-4 rounded-sm text-sm font-mono text-danger">
          {error || 'Report unavailable.'}
        </div>
        <button type="button" onClick={onBack} className="inline-flex items-center gap-2 rounded-sm border border-border px-3 py-2 text-sm text-text hover:bg-surface-raised">
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          Back
        </button>
      </div>
    )
  }

  const isNe555 = isNe555Circuit({
    ...report.confirmed_circuit,
    components: report.components,
  })
  const formatCtx = { isNe555 }
  const pendingTest = report.tests_performed.find((test) => !test.completed)
  const completedTests = report.tests_performed.filter((test) => test.completed)
  const componentOrder = ['NE555', 'R1', 'R2', 'C1', 'C2']
  const components = [...report.components].sort((a, b) => {
    const ai = componentOrder.indexOf(formatComponentName(a.name, a.kind, formatCtx))
    const bi = componentOrder.indexOf(formatComponentName(b.name, b.kind, formatCtx))
    return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi)
  })

  const statusTitle =
    report.final_status === 'Resolved'
      ? 'The circuit diagnosis is resolved'
      : report.final_status === 'Partially verified'
        ? 'Some circuit checks are verified'
        : report.final_status === 'Unresolved'
          ? 'The diagnosis remains unresolved'
          : 'The circuit is still being investigated'

  const statusExplanation = report.verified
    ? 'The recorded evidence supports this resolved result. Any remaining open possibilities are not confirmed faults.'
    : [
        pendingTest ? `${report.tests_performed.filter((test) => !test.completed).length} check${report.tests_performed.filter((test) => !test.completed).length === 1 ? '' : 's'} remain to do` : '',
        report.missing_information.length ? `${report.missing_information.length} detail${report.missing_information.length === 1 ? '' : 's'} still need to be identified` : '',
        report.unresolved_issues.length ? `${report.unresolved_issues.length} issue${report.unresolved_issues.length === 1 ? '' : 's'} still need review` : '',
        !pendingTest && report.missing_information.length === 0 ? 'No further check is pending, but the diagnosis is not verified' : '',
        `Current status: ${report.final_status.toLowerCase()}`,
      ].filter(Boolean).join('. ') + '.'

  const pendingHypotheses = report.hypothesis_history.filter((hypothesis) =>
    pendingTest?.investigates_hypothesis_ids.includes(hypothesis.id)
  )

  return (
    <main className="mx-auto max-w-5xl space-y-5 rounded-sm border border-border bg-surface p-4 text-text print-surface sm:p-6 md:p-8">
      <div className="flex flex-wrap items-center justify-between gap-3 no-print">
        <button type="button" onClick={onBack} className="inline-flex items-center gap-2 rounded-sm border border-border px-3 py-2 text-sm font-medium text-text hover:bg-surface-raised">
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          Back to workbench
        </button>
        <button type="button" onClick={() => window.print()} className="chamfer inline-flex items-center gap-2 bg-primary px-4 py-2 text-sm font-semibold text-bg hover:opacity-90">
          <Printer className="h-4 w-4" aria-hidden="true" />
          Print or save PDF
        </button>
      </div>

      <header className="border-b border-border pb-5">
        <p className="font-display text-xs uppercase tracking-wider text-text-muted print-muted">Diagnostic report</p>
        <h1 className="mt-2 text-2xl font-semibold leading-tight text-text sm:text-3xl">
          {formatStudentText(report.confirmed_circuit?.topology?.replace(/\bastable\b/i, 'repeating timer'), formatCtx) || 'Circuit'} diagnosis
        </h1>
      </header>

      <section aria-labelledby="diagnosis-summary" className="rounded-sm border border-border bg-surface-raised/40 p-5 print-surface">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p id="diagnosis-summary" className="font-display text-xs uppercase tracking-wider text-text-muted print-muted">Diagnosis summary</p>
            <h2 className="mt-1 text-xl font-semibold text-text">{statusTitle}</h2>
          </div>
          <span className={`rounded-full border px-3 py-1 font-mono text-xs uppercase font-semibold ${report.verified ? 'border-primary bg-primary/15 text-primary' : 'border-warning bg-warning/15 text-warning'}`}>
            {report.final_status}
          </span>
        </div>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-text-muted print-muted">{statusExplanation}</p>
        {(report.missing_information.length > 0 || report.unresolved_issues.length > 0) && (
          <div className="mt-4 grid grid-cols-1 gap-4 border-t border-border pt-4 sm:grid-cols-2">
            {report.missing_information.length > 0 && (
              <div>
                <h3 className="text-sm font-semibold text-text">Still unknown</h3>
                <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-text-muted print-muted">
                  {report.missing_information.map((item, index) => <li key={index}>{formatStudentText(item, formatCtx)}</li>)}
                </ul>
              </div>
            )}
            {report.unresolved_issues.length > 0 && (
              <div>
                <h3 className="text-sm font-semibold text-text">Needs review</h3>
                <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-text-muted print-muted">
                  {report.unresolved_issues.map((item, index) => <li key={index}>{formatStudentText(item, formatCtx)}</li>)}
                </ul>
              </div>
            )}
          </div>
        )}
      </section>

      <section aria-labelledby="next-action" className="rounded-sm border border-info/50 bg-info/5 p-5 print-surface">
        <p id="next-action" className="font-display text-xs uppercase tracking-wider text-info">Recommended next action</p>
        {pendingTest ? (
          <div className="mt-3">
            <h2 className="text-lg font-semibold text-text">{formatStudentText(pendingTest.objective, formatCtx)}</h2>
            <p className="mt-1 text-sm leading-6 text-text-muted print-muted">
              {pendingHypotheses.length > 0
                ? `This check helps investigate: ${pendingHypotheses.map((hypothesis) => `${formatStudentText(hypothesis.title, formatCtx)}${hypothesis.rationale ? ` — ${formatStudentText(hypothesis.rationale, formatCtx)}` : ''}`).join(' ')}`
                : 'This check gathers evidence needed to verify what is happening in the circuit.'}
            </p>
            {pendingTest.safety && (
              <div className="mt-3 flex items-start gap-2 rounded-sm border border-danger/50 bg-danger/10 px-3 py-2 text-sm text-text">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
                <span><strong className="text-danger">Safety:</strong> {formatStudentText(pendingTest.safety, formatCtx)}</span>
              </div>
            )}
            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-sm border border-border bg-surface p-3 print-surface">
                <p className="text-xs font-semibold uppercase tracking-wide text-text-muted print-muted">Meter or tool</p>
                <p className="mt-1 font-mono text-sm text-text">{formatStudentText(pendingTest.instrument, formatCtx) || 'Not specified'}</p>
              </div>
              <div className="rounded-sm border border-border bg-surface p-3 print-surface">
                <p className="text-xs font-semibold uppercase tracking-wide text-text-muted print-muted">Where to measure</p>
                <p className="mt-1 font-mono text-sm text-text">{formatStudentText(pendingTest.test_point, formatCtx) || 'Not specified'}</p>
              </div>
              <div className="rounded-sm border border-border bg-surface p-3 print-surface">
                <p className="text-xs font-semibold uppercase tracking-wide text-text-muted print-muted">Expected reference</p>
                <p className="mt-1 font-mono text-sm font-semibold text-primary tabular-nums">{expectedTestValue(pendingTest, isNe555)}</p>
                <p className="mt-1 text-xs text-text-muted print-muted">
                  {pendingTest.expected_numeric != null
                    ? 'Reference value, not your actual reading'
                    : 'Reference only, not your actual reading'}
                </p>
              </div>
            </div>
            {pendingTest.procedure.length > 0 && (
              <ol className="mt-4 list-decimal space-y-2 pl-5 text-sm leading-6 text-text">
                {pendingTest.procedure.map((step, index) => <li key={index}>{formatStudentText(step, formatCtx)}</li>)}
              </ol>
            )}
          </div>
        ) : (
          <div className="mt-3">
            <h2 className="text-lg font-semibold text-text">No further test is currently pending</h2>
            <p className="mt-1 text-sm text-text-muted print-muted">Review the completed results and diagnostic findings below.</p>
          </div>
        )}
      </section>

      <section aria-labelledby="circuit-config" className="rounded-sm border border-border bg-surface-raised/40 p-5 print-surface">
        <p id="circuit-config" className="font-display text-xs uppercase tracking-wider text-text-muted print-muted">Understanding your circuit</p>
        <h2 className="mt-1 text-xl font-semibold text-text">{formatStudentText(report.confirmed_circuit?.topology || 'Circuit configuration', formatCtx)}</h2>
        {report.confirmed_circuit?.topology.toLowerCase().includes('astable') && (
          <p className="mt-1 text-sm text-text-muted print-muted">“Astable” means this timer is designed to repeat its on-and-off cycle.</p>
        )}
        {report.confirmed_circuit?.variant.toUpperCase().includes('NE555') && (
          <p className="mt-1 text-sm text-text-muted print-muted">NE555 is the timer chip. A pin is one of its numbered legs; VCC is the positive power connection.</p>
        )}
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="rounded-sm border border-border bg-surface p-3 print-surface"><p className="text-xs text-text-muted print-muted">Main chip or part</p><p className="mt-1 font-mono text-sm font-medium text-text">{formatStudentText(report.confirmed_circuit?.variant, formatCtx) || 'Not available'}</p></div>
          <div className="rounded-sm border border-border bg-surface p-3 print-surface"><p className="text-xs text-text-muted print-muted">Supply voltage</p><p className="mt-1 font-mono text-sm font-medium text-primary tabular-nums">{report.confirmed_circuit?.vcc_volts != null ? `${report.confirmed_circuit.vcc_volts} V` : 'Not available'}</p></div>
          <div className="rounded-sm border border-border bg-surface p-3 print-surface"><p className="text-xs text-text-muted print-muted">Component count</p><p className="mt-1 font-mono text-sm font-medium text-text tabular-nums">{components.length}</p></div>
        </div>
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
          {components.map((component, index) => {
            const name = formatComponentName(component.name, component.kind, formatCtx)
            return (
              <div key={`${name}-${index}`} className="rounded-sm border border-border bg-surface p-3 text-center print-surface">
                <p className="font-mono text-sm font-semibold text-text">{name}</p>
                <p className="mt-1 font-mono text-xs text-primary tabular-nums">{component.value != null ? `${component.value} ${formatMeasurementUnit(component.unit)}` : 'Value not confirmed'}</p>
              </div>
            )
          })}
        </div>
      </section>

      {report.software_analysis && (
        <section aria-labelledby="behaviour" className="rounded-sm border border-border bg-surface-raised/40 p-5 print-surface">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <p id="behaviour" className="font-display text-xs uppercase tracking-wider text-text-muted print-muted">Expected circuit behaviour</p>
              <h2 className="mt-1 text-lg font-semibold text-text">Calculated timing values</h2>
            </div>
            <span className="rounded-sm border border-info/50 bg-info/10 px-2.5 py-1 font-mono text-xs text-info">Calculated, not measured</span>
          </div>
          {report.software_analysis.supported ? (
            <>
              <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-5">
                {[
                  ['Frequency', report.software_analysis.frequency_hz != null ? `${Number(report.software_analysis.frequency_hz).toFixed(4)} Hz` : 'Not available', 'How often the output repeats'],
                  ['Period', report.software_analysis.period_s != null ? `${(report.software_analysis.period_s * 1000).toFixed(2)} ms` : 'Not available', 'Time for one complete cycle'],
                  ['HIGH time', report.software_analysis.t_high_s != null ? `${(report.software_analysis.t_high_s * 1000).toFixed(2)} ms` : 'Not available', 'Time the output signal stays HIGH (higher state)'],
                  ['LOW time', report.software_analysis.t_low_s != null ? `${(report.software_analysis.t_low_s * 1000).toFixed(2)} ms` : 'Not available', 'Time the output signal stays LOW (lower state)'],
                  ['Duty cycle', report.software_analysis.output_waveform_duty_cycle != null ? `${report.software_analysis.output_waveform_duty_cycle}%` : 'Not available', 'Share of each cycle spent in the HIGH state'],
                ].map(([label, value, explanation]) => (
                  <div key={label} className="rounded-sm border border-border bg-surface p-3 print-surface">
                    <p className="text-xs font-semibold uppercase tracking-wide text-text-muted print-muted">{label}</p>
                    <p className="mt-2 font-mono text-base font-semibold tabular-nums text-primary">{value}</p>
                    <p className="mt-1 text-xs leading-5 text-text-muted print-muted">{explanation}</p>
                  </div>
                ))}
              </div>
              <p className="mt-3 text-xs text-text-muted print-muted">These are calculated reference values. They are not measurements or simulation results.</p>
            </>
          ) : (
            <p className="mt-3 text-sm text-text-muted print-muted">{report.software_analysis.notes}</p>
          )}
        </section>
      )}

      <section aria-labelledby="findings" className="rounded-sm border border-border bg-surface-raised/40 p-5 print-surface">
        <p id="findings" className="font-display text-xs uppercase tracking-wider text-text-muted print-muted">Diagnostic findings</p>
        <h2 className="mt-1 text-xl font-semibold text-text">What is being investigated</h2>
        {report.hypothesis_history.length === 0 ? (
          <p className="mt-3 text-sm text-text-muted print-muted">No hypotheses have been recorded.</p>
        ) : (
          <div className="mt-4 space-y-3">
            {report.hypothesis_history.map((hypothesis) => {
              const statusLabel =
                hypothesis.status === 'open' ? 'Open possibility'
                : hypothesis.status === 'supported' ? 'Evidence supports this possibility'
                : hypothesis.status === 'weakened' ? 'Evidence has weakened this possibility'
                : 'Eliminated by evidence'
              return (
                <article key={hypothesis.id} className="rounded-sm border border-border bg-surface p-4 print-surface">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <h3 className="font-semibold text-text">{formatStudentText(hypothesis.title, formatCtx)}</h3>
                    <span className="font-mono text-xs font-semibold text-text-muted print-muted">{statusLabel}</span>
                  </div>
                  <p className="mt-2 text-sm leading-6 text-text-muted print-muted"><strong className="text-text">Why it matters:</strong> {hypothesis.rationale ? formatStudentText(hypothesis.rationale, formatCtx) : 'This possibility could affect circuit operation.'}</p>
                  <p className="mt-2 text-sm leading-6 text-text-muted print-muted"><strong className="text-text">Evidence so far:</strong> {formatStudentText(hypothesis.evidence_summary, formatCtx) || 'No evidence summary is available.'}</p>
                  {hypothesis.status !== 'eliminated' && <p className="mt-2 text-xs text-warning">This is still a possibility, not a confirmed fault. More evidence is needed.</p>}
                </article>
              )
            })}
          </div>
        )}
      </section>

      <section aria-labelledby="progress" className="rounded-sm border border-border bg-surface-raised/40 p-5 print-surface">
        <p id="progress" className="font-display text-xs uppercase tracking-wider text-text-muted print-muted">Measurements and progress</p>
        <h2 className="mt-1 text-xl font-semibold text-text">{completedTests.length} of {report.tests_performed.length} checks completed</h2>
        <div className="mt-4 space-y-2">
          {report.tests_performed.map((test) => (
            <article key={test.test_id} className="rounded-sm border border-border bg-surface p-3 print-surface">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-medium text-text">Check {test.test_id.replace(/^T/i, '')}: {formatStudentText(test.objective, formatCtx)}</p>
                <span className={`rounded-full border px-2.5 py-0.5 font-mono text-xs uppercase font-semibold ${test.completed ? 'border-primary bg-primary/15 text-primary' : 'border-info bg-info/15 text-info'}`}>{test.completed ? 'Completed' : 'Pending'}</span>
              </div>
              <p className="mt-1 text-sm text-text-muted print-muted">Meter or tool: {formatStudentText(test.instrument, formatCtx) || 'Not specified'} · Where to measure: {formatStudentText(test.test_point, formatCtx) || 'Not specified'}</p>
              <p className="mt-1 text-sm text-text-muted print-muted">Expected reference: <span className="font-mono text-text">{expectedTestValue(test, isNe555)}</span></p>
            </article>
          ))}
          {report.tests_performed.length === 0 && <p className="text-sm text-text-muted print-muted">No diagnostic tests have been issued.</p>}
        </div>
        {report.measurements.length > 0 && (
          <div className="mt-5 border-t border-border pt-4">
            <h3 className="font-semibold text-text">Measurement history</h3>
            <div className="mt-3 space-y-3">
              {report.measurements.map((measurement, index) => (
                <article key={`${measurement.test_id}-${index}`} className="rounded-sm border border-border bg-surface p-3 print-surface">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-medium text-text">Check {measurement.test_id.replace(/^T/i, '')} · {formatStudentText(measurement.target_quantity, formatCtx)}</p>
                    <VerdictBadge verdict={measurement.verdict} />
                  </div>
                  <div className="mt-2 grid grid-cols-1 gap-2 text-sm sm:grid-cols-3">
                    <p className="text-text-muted print-muted">Expected reference: <strong className="font-mono text-text tabular-nums">{measurement.expected_value != null ? `${measurement.expected_value} ${formatMeasurementUnit(measurement.expected_unit)}` : 'Not available'}</strong></p>
                    <p className="text-text-muted print-muted">Actual: <strong className="font-mono text-primary tabular-nums">{measurement.measured_value != null ? `${measurement.measured_value} ${formatMeasurementUnit(measurement.measured_unit)}` : 'Not recorded'}</strong></p>
                    <p className="text-text-muted print-muted">Allowed difference from reference: <strong className="font-mono text-text tabular-nums">{formatMeasurementTolerance({ tolerancePct: measurement.tolerance_pct, toleranceAbs: measurement.tolerance_abs, unit: measurement.expected_unit, emptyLabel: 'Not established' })}</strong></p>
                  </div>
                  {measurement.reasoning && <p className="mt-2 text-sm text-text-muted print-muted">{formatStudentText(measurement.reasoning, formatCtx)}</p>}
                </article>
              ))}
            </div>
          </div>
        )}
      </section>

      <details className="rounded-sm border border-border bg-surface-raised/40 p-4 print-surface">
        <summary className="cursor-pointer list-none text-sm font-semibold text-text">
          <span className="inline-flex items-center gap-2"><ChevronDown className="h-4 w-4" aria-hidden="true" />Technical details</span>
        </summary>
        <div className="mt-4 space-y-4 text-sm text-text-muted print-muted">
          <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div><dt className="text-xs text-text-muted print-muted">Session ID</dt><dd className="mt-1 break-all font-mono text-xs text-text">{report.session_id}</dd></div>
            <div><dt className="text-xs text-text-muted print-muted">Updated</dt><dd className="mt-1 text-text">{new Date(report.updated_at).toLocaleString()}</dd></div>
            <div><dt className="text-xs text-text-muted print-muted">Data source</dt><dd className="mt-1 text-text">{report.circuit_source === 'demo_example' ? 'Prepared demo' : report.circuit_source === 'student_manual' ? 'Entered manually' : 'Detected and confirmed'}</dd></div>
          </dl>
          {report.connections.length > 0 && (
 <div><h3 className="font-semibold text-text">Raw connections</h3><ul className="mt-2 space-y-1 font-mono text-xs text-text">{report.connections.map((connection, index) => <li key={index}>{formatStudentText(connection.from_node, formatCtx)} → {formatStudentText(connection.to_node, formatCtx)}</li>)}</ul></div>
          )}
          {(report.unresolved_issues.length > 0 || report.missing_information.length > 0) && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div><h3 className="font-semibold text-text">Unresolved issues</h3><ul className="mt-2 list-disc pl-5">{report.unresolved_issues.length ? report.unresolved_issues.map((item, index) => <li key={index}>{formatStudentText(item, formatCtx)}</li>) : <li>None</li>}</ul></div>
              <div><h3 className="font-semibold text-text">Missing information</h3><ul className="mt-2 list-disc pl-5">{report.missing_information.length ? report.missing_information.map((item, index) => <li key={index}>{formatStudentText(item, formatCtx)}</li>) : <li>None</li>}</ul></div>
            </div>
          )}
        </div>
      </details>
    </main>
  )
}
