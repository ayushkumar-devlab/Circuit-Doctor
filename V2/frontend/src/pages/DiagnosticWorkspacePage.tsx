import { useRef, useState } from 'react'
import { FileText, RefreshCw } from 'lucide-react'
import { AgentAssistantPanel } from '../components/AgentAssistantPanel'
import { ChamferPanel } from '../components/ChamferPanel'
import {
  ClaimTagBadge,
  ManualModeBadge,
  SessionStatusBadge,
} from '../components/Badges'
import { HypothesisLedger } from '../components/HypothesisLedger'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { MeasurementForm } from '../components/MeasurementForm'
import { TestInstructionCard } from '../components/TestInstructionCard'
import { VerdictBanner } from '../components/VerdictBanner'
import { WorkflowStepper } from '../components/WorkflowStepper'
import { apiClient } from '../services/api'
import type {
  ObservationRequest,
  ObservationResponse,
  SessionDetailResponse,
} from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import { mergeObservationResponse } from '../utils/recovery'
import {
  formatComponentName,
  formatMeasurementUnit,
  formatStudentText,
  isNe555Circuit,
} from '../utils/formatters'

interface DiagnosticWorkspacePageProps {
  session: SessionDetailResponse
  circuitImageUrl?: string | null
  lastObservationResult: ObservationResponse | null
  onSessionUpdated: (
    updated: SessionDetailResponse,
    obsRes?: ObservationResponse
  ) => void
  onOpenReport: () => void
}

export function DiagnosticWorkspacePage({
  session,
  circuitImageUrl = null,
  lastObservationResult,
  onSessionUpdated,
  onOpenReport,
}: DiagnosticWorkspacePageProps) {
  const submitLockRef = useRef(false)
  const [submitting, setSubmitting] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [obsError, setObsError] = useState<string | null>(null)

  const circuit = session.confirmed_circuit || session.detected_circuit
  const isNe555 = isNe555Circuit(circuit)
  const formatCtx = { isNe555 }
  const activeTests = session.tests.filter((t) => !t.completed)
  const completedTests = session.tests.filter((t) => t.completed)
  const latestObservation =
    session.observations[session.observations.length - 1] || null

  const handleRefresh = async () => {
    if (refreshing) return
    setRefreshing(true)
    setObsError(null)
    try {
      const fresh = await apiClient.getSession(session.session_id)
      onSessionUpdated(fresh)
    } catch (err) {
      setObsError(formatApiErrorMessage(err, 'Could not refresh the latest circuit details.'))
    } finally {
      setRefreshing(false)
    }
  }

  const handleSubmitObservation = async (payload: ObservationRequest) => {
    if (submitLockRef.current || submitting) return
    submitLockRef.current = true
    setObsError(null)
    setSubmitting(true)
    try {
      const res = await apiClient.submitObservation(session.session_id, payload)
      try {
        const fresh = await apiClient.getSession(session.session_id)
        onSessionUpdated(fresh, res)
      } catch {
        onSessionUpdated(mergeObservationResponse(session, res), res)
      }
    } catch (err) {
      setObsError(formatApiErrorMessage(err, 'Could not save this reading. Check your connection and try again.'))
    } finally {
      submitLockRef.current = false
      setSubmitting(false)
    }
  }

  return (
    <div className="space-y-5">
      {/* Top stepper + session meta */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <WorkflowStepper current={session.workflow_step} />
        <div className="flex flex-wrap items-center gap-2">
          {session.diagnostic_mode === 'manual_only' && <ManualModeBadge />}
          <button
            type="button"
            disabled={refreshing}
            onClick={handleRefresh}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs border border-border text-text-muted hover:text-text rounded-sm disabled:opacity-50"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            Refresh
          </button>
          <button
            type="button"
            onClick={onOpenReport}
            className="inline-flex items-center gap-1.5 px-3 py-1 text-xs border border-primary text-primary hover:bg-primary/10 rounded-sm"
          >
            <FileText className="w-3.5 h-3.5" aria-hidden="true" />
            View Report
          </button>
        </div>
      </div>

      {session.circuit_source === 'demo_example' && (
        <div className="border border-info/50 bg-info/10 p-3 rounded-sm text-xs text-text">
          <strong className="text-info">Prepared NE555 Demo:</strong>{' '}
          Component values and theoretical timing are calculated example data.
          Enter measurements from real hardware only if you have built and tested
          the circuit; demo values are not physical measurements.
        </div>
      )}

      {/* 3-Column Debugging Lab (stacks below 1024px in order: test+form, hypotheses, circuit) */}
      <div className="grid grid-cols-1 lg:grid-cols-[280px_1fr_320px] gap-5 items-start">
        {/* Left Column: Circuit Overview (order-4 on mobile, order-1 on desktop) */}
        <div className="order-4 lg:order-1 space-y-4">
          <ChamferPanel label="YOUR CIRCUIT">
            <div className="space-y-3 text-sm">
              {circuitImageUrl && (
                <img
                  src={circuitImageUrl}
                  alt="Session circuit"
                  className="max-h-40 w-full object-contain bg-bg border border-border rounded-sm"
                />
              )}
              <div>
                <div className="text-xs text-text-muted">Circuit type</div>
                <div className="font-mono text-text">{circuit.topology}</div>
                {circuit.topology.toLowerCase().includes('astable') && (
                  <p className="mt-1 text-xs text-text-muted">“Astable” means it repeats its on-and-off cycle.</p>
                )}
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <div className="text-xs text-text-muted">Main chip or part</div>
                  <div className="font-mono text-xs text-text">
                    {circuit.variant}
                  </div>
                </div>
                <div>
                  <div className="text-xs text-text-muted">Supply voltage</div>
                  <div className="font-mono text-xs text-text tabular-nums">
                    {circuit.vcc_volts !== null &&
                    circuit.vcc_volts !== undefined
                      ? `${circuit.vcc_volts} V`
                      : 'Not available'}
                    {circuit.vcc_tolerance_pct !== null &&
                    circuit.vcc_tolerance_pct !== undefined
                      ? ` (±${circuit.vcc_tolerance_pct}%)`
                      : ''}
                  </div>
                </div>
              </div>

              <div>
                <div className="text-xs text-text-muted mb-1.5">
                  Components ({circuit.components.length})
                </div>
                <ul className="space-y-1.5">
                  {circuit.components.map((c, idx) => (
                    <li
                      key={idx}
                      className="flex items-center justify-between gap-1 text-xs border border-border bg-surface-raised/40 px-2 py-1 rounded-sm"
                    >
                      <span className="font-mono text-text">
                        {formatComponentName(c.name, c.kind, formatCtx)}{' '}
                        <span className="text-text-muted">({c.kind})</span>
                      </span>
                      <span className="font-mono text-primary tabular-nums">
                        {c.value !== null && c.value !== undefined
                          ? `${c.value} ${formatMeasurementUnit(c.unit)}`
                          : '—'}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>

              {session.missing_information.length > 0 && (
                <div className="border border-warning/50 bg-warning/5 p-2.5 rounded-sm space-y-1">
                  <div className="font-display text-[11px] uppercase text-warning">
                    Missing Info
                  </div>
                  <ul className="list-disc list-inside text-xs text-text space-y-0.5">
                    {session.missing_information.map((m, idx) => (
                      <li key={idx}>{formatStudentText(m, formatCtx)}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </ChamferPanel>
        </div>

        {/* Center Column: Current Test, Measurement Form, Verdict, History (order-1 on mobile, order-2 on desktop) */}
        <div className="order-1 lg:order-2 space-y-5">
          <ChamferPanel label="YOUR NEXT CHECK" accentBorder="info">
            {activeTests.length === 0 ? (
              <div className="text-sm text-text-muted space-y-3">
                <p className="text-text">
                  {session.status === 'Resolved'
                    ? 'The diagnosis is complete. Open the report to review the checks and readings.'
                    : session.observations.length > 0 &&
                        session.observations[session.observations.length - 1]
                          .verdict.verdict === 'MISMATCH'
                      ? 'The latest reading was different from the reference value. Review the test and possible causes below before changing the circuit.'
                      : session.software_analysis?.supported
                        ? 'There are no more checks to do right now. Compare your readings with the calculated reference values below, or open the report.'
                        : 'There are no more checks to do right now. Review the possible causes and open the report for the full results.'}
                </p>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={onOpenReport}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs border border-primary text-primary hover:bg-primary/10 rounded-sm"
                  >
                    <FileText className="w-3.5 h-3.5" aria-hidden="true" />
                    View report
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                {activeTests.map((t) => (
                  <TestInstructionCard key={t.test_id} test={t} isActive isNe555={isNe555} />
                ))}
              </div>
            )}
          </ChamferPanel>

          {session.software_analysis && (
            <ChamferPanel
              label="CALCULATED CIRCUIT VALUES"
              rightSlot={
                <span className="px-2 py-0.5 text-[10px] font-mono uppercase border border-info/50 bg-info/10 text-info rounded-sm">
                  Calculated, not measured
                </span>
              }
            >
              {session.software_analysis.supported ? (
                <div className="space-y-3 text-xs">
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                    <div className="border border-border bg-surface-raised/40 p-2 rounded-sm">
                      <div className="text-text-muted">Frequency (how often it repeats)</div>
                      <div className="font-mono text-primary tabular-nums">
                        {session.software_analysis.frequency_hz != null
                          ? `${Number(session.software_analysis.frequency_hz).toFixed(4)} Hz`
                          : 'Not available'}
                      </div>
                    </div>
                    <div className="border border-border bg-surface-raised/40 p-2 rounded-sm">
                      <div className="text-text-muted">Period (one full cycle)</div>
                      <div className="font-mono text-text tabular-nums">
                        {session.software_analysis.period_s != null
                          ? `${(session.software_analysis.period_s * 1000).toFixed(2)} ms`
                          : 'Not available'}
                      </div>
                    </div>
                    <div className="border border-border bg-surface-raised/40 p-2 rounded-sm">
                      <div className="text-text-muted">HIGH time</div>
                      <div className="font-mono text-text tabular-nums">
                        {session.software_analysis.t_high_s != null
                          ? `${(session.software_analysis.t_high_s * 1000).toFixed(2)} ms`
                          : 'Not available'}
                      </div>
                    </div>
                    <div className="border border-border bg-surface-raised/40 p-2 rounded-sm">
                      <div className="text-text-muted">LOW time</div>
                      <div className="font-mono text-text tabular-nums">
                        {session.software_analysis.t_low_s != null
                          ? `${(session.software_analysis.t_low_s * 1000).toFixed(2)} ms`
                          : 'Not available'}
                      </div>
                    </div>
                    <div className="border border-border bg-surface-raised/40 p-2 rounded-sm">
                      <div className="text-text-muted">Duty cycle (share of time HIGH)</div>
                      <div className="font-mono text-text tabular-nums">
                        {session.software_analysis.output_waveform_duty_cycle != null
                          ? `${session.software_analysis.output_waveform_duty_cycle}%`
                          : 'Not available'}
                      </div>
                    </div>
                  </div>
                  {session.software_analysis.frequency_min_hz != null &&
                    session.software_analysis.frequency_max_hz != null && (
                      <div className="font-mono text-text-muted">
                        Expected frequency range: {session.software_analysis.frequency_min_hz} Hz –{' '}
                        {session.software_analysis.frequency_max_hz} Hz
                      </div>
                    )}
                  <p className="text-text-muted">
                    {session.software_analysis.notes}
                  </p>
                  <p className="text-xs text-text-muted">These are calculated reference values, not measurements from your circuit.</p>
                </div>
              ) : (
                <p className="text-xs text-text-muted">
                  {session.software_analysis.notes}
                </p>
              )}
            </ChamferPanel>
          )}

          {session.status !== 'Resolved' && (
            <ChamferPanel label="ENTER YOUR READING">
              {submitting ? (
                <LoadingSkeleton
                  message="Saving your reading..."
                  detail="Comparing your measurement against the reference values."
                  showElapsedHint
                />
              ) : (
                <MeasurementForm
                  activeTests={activeTests}
                  submitting={submitting}
                  error={obsError}
                  isNe555={isNe555}
                  onSubmit={handleSubmitObservation}
                />
              )}
            </ChamferPanel>
          )}

          {latestObservation && (
            <ChamferPanel label="READING COMPARISON">
              <VerdictBanner
                verdict={latestObservation.verdict}
                aiFollowupError={lastObservationResult?.ai_followup_error}
                nextTest={lastObservationResult?.next_test}
                isNe555={isNe555}
              />
            </ChamferPanel>
          )}

          {completedTests.length > 0 && (
            <ChamferPanel label={`COMPLETED CHECKS (${completedTests.length})`}>
              <div className="space-y-3">
                {completedTests.map((t) => (
                  <TestInstructionCard
                    key={t.test_id}
                    test={t}
                    isActive={false}
                    isNe555={isNe555}
                  />
                ))}
              </div>
            </ChamferPanel>
          )}

          <details className="rounded-md border border-border bg-surface p-4">
            <summary className="cursor-pointer text-sm font-medium text-text">Advanced diagnostic history</summary>
            {session.evidence_log.length === 0 ? (
              <p className="mt-3 text-sm text-text-muted">No detailed history is available yet.</p>
            ) : (
              <ul className="space-y-2 max-h-72 overflow-y-auto pr-1">
                {session.evidence_log.map((entry, idx) => (
                  <li
                    key={idx}
                    className="border border-border bg-surface-raised/40 p-2.5 rounded-sm text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-info">{entry.step}</span>
                      <div className="flex items-center gap-2">
                        <ClaimTagBadge tag={entry.tag} />
                        <span className="font-mono text-[11px] text-text-muted">
                          {new Date(entry.timestamp).toLocaleTimeString()}
                        </span>
                      </div>
                    </div>
                    <p className="text-text">{formatStudentText(entry.message, formatCtx)}</p>
                  </li>
                ))}
              </ul>
            )}
          </details>

          <AgentAssistantPanel
            sessionId={session.session_id}
            missingInformation={session.missing_information}
          />
        </div>

        {/* Right Column: Hypothesis Ledger & Session Status (order-3) */}
        <div className="order-3 space-y-4">
          <ChamferPanel
            label="CASE STATUS"
            rightSlot={<SessionStatusBadge status={session.status} />}
          >
            <div className="space-y-2 text-xs">
              <div>
                <span className="text-text-muted">What you described: </span>
                <span className="text-text">{session.problem_description}</span>
              </div>
            </div>
          </ChamferPanel>

          <ChamferPanel label="POSSIBLE CAUSES">
            <HypothesisLedger hypotheses={session.hypotheses} isNe555={isNe555} />
          </ChamferPanel>
        </div>
      </div>
    </div>
  )
}
