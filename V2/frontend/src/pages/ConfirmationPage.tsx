import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { ChamferPanel } from '../components/ChamferPanel'
import {
  ClaimTagBadge,
  ManualModeBadge,
  SessionStatusBadge,
} from '../components/Badges'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { WorkflowStepper } from '../components/WorkflowStepper'
import { ApiError, apiClient } from '../services/api'
import type {
  CircuitModel,
  ConfirmSessionResponse,
  SessionDetailResponse,
} from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import { formatMeasurementUnit, formatStudentText } from '../utils/formatters'
import { normalizeNE555ComponentNames } from '../utils/templates'

interface ConfirmationPageProps {
  session: SessionDetailResponse
  circuitImageUrl?: string | null
  onConfirmed: (res: ConfirmSessionResponse) => void
}

export function ConfirmationPage({
  session,
  circuitImageUrl = null,
  onConfirmed,
}: ConfirmationPageProps) {
  const submitLockRef = useRef(false)
  const [model, setModel] = useState<CircuitModel>(() =>
    normalizeNE555ComponentNames(
      structuredClone(session.confirmed_circuit ?? session.detected_circuit)
    )
  )
  const [savedConfirmedOnServer, setSavedConfirmedOnServer] = useState(() =>
    Boolean(session.confirmed_circuit)
  )
  const [dialogOpen, setDialogOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setModel(
      normalizeNE555ComponentNames(
        structuredClone(session.confirmed_circuit ?? session.detected_circuit)
      )
    )
    setSavedConfirmedOnServer(Boolean(session.confirmed_circuit))
  }, [session.session_id, session.confirmed_circuit, session.detected_circuit])

  const updateComponent = (
    idx: number,
    patch: Partial<CircuitModel['components'][number]>
  ) => {
    setModel((prev) => {
      const next = [...prev.components]
      next[idx] = { ...next[idx], ...patch }
      return { ...prev, components: next }
    })
  }

  const addComponent = () => {
    setModel((prev) => ({
      ...prev,
      components: [
        ...prev.components,
        {
          name: `COMP_${prev.components.length + 1}`,
          kind: 'resistor',
          value: null,
          unit: 'Ohm',
          tolerance_pct: null,
          confidence: 1.0,
          tag: 'OBSERVED',
        },
      ],
    }))
  }

  const removeComponent = (idx: number) => {
    setModel((prev) => ({
      ...prev,
      components: prev.components.filter((_, i) => i !== idx),
    }))
  }

  const updateConnection = (
    idx: number,
    patch: Partial<CircuitModel['connections'][number]>
  ) => {
    setModel((prev) => {
      const next = [...prev.connections]
      next[idx] = { ...next[idx], ...patch }
      return { ...prev, connections: next }
    })
  }

  const addConnection = () => {
    setModel((prev) => ({
      ...prev,
      connections: [
        ...prev.connections,
        {
          from_node: 'NE555.pin_1',
          to_node: 'GND.neg',
          tag: 'OBSERVED',
          notes: '',
        },
      ],
    }))
  }

  const removeConnection = (idx: number) => {
    setModel((prev) => ({
      ...prev,
      connections: prev.connections.filter((_, i) => i !== idx),
    }))
  }

  const handleConfirm = async (forceManualOnly = false) => {
    if (submitLockRef.current || submitting) return
    const trimmedVariant = model.variant.trim()
    const trimmedTopology = model.topology.trim()
    if (!trimmedTopology || !trimmedVariant) {
      setError('Topology and timer IC are required before confirming.')
      return
    }
    submitLockRef.current = true
    setError(null)
    setSubmitting(true)
    const useManualOnly =
      forceManualOnly || session.diagnostic_mode === 'manual_only'
    try {
      const res = await apiClient.confirmSession(session.session_id, {
        circuit_model: {
          ...model,
          topology: trimmedTopology,
          variant: trimmedVariant,
          confirmed_by_student: false,
        },
        manual_only: useManualOnly,
      })
      setDialogOpen(false)
      onConfirmed(res)
    } catch (err) {
      setDialogOpen(false)
      if (
        err instanceof ApiError &&
        (err.status === 503 || err.status === 504 || err.status === 502)
      ) {
        setSavedConfirmedOnServer(true)
      }
      setError(formatApiErrorMessage(err, 'Failed to confirm circuit model.'))
    } finally {
      submitLockRef.current = false
      setSubmitting(false)
    }
  }

  const inputsLocked = submitting || savedConfirmedOnServer
  const isManualSource = session.circuit_source === 'student_manual'
  const isManualMode = session.diagnostic_mode === 'manual_only'
  const isDemo = session.circuit_source === 'demo_example'

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <WorkflowStepper current={session.workflow_step} />
        <div className="flex flex-wrap items-center gap-2">
          {isManualMode && <ManualModeBadge />}
          <SessionStatusBadge status={session.status} />
        </div>
      </div>

      {savedConfirmedOnServer ? (
        <div
          role="status"
          aria-live="polite"
          className="border border-warning bg-warning/10 p-4 rounded-sm flex items-start gap-3"
        >
          <AlertTriangle
            className="w-5 h-5 text-warning shrink-0 mt-0.5"
            aria-hidden="true"
          />
          <div className="text-sm space-y-1">
            <p className="font-semibold text-warning">
              Confirmed Circuit Saved — Retry Initial Diagnosis
            </p>
            <p className="text-text-muted">
              Your confirmed circuit model is saved under session{' '}
              <span className="font-mono text-text">{session.session_id}</span>.
              Retry initial diagnosis below to generate hypotheses and the first
              test without re-entering your circuit.
            </p>
          </div>
        </div>
      ) : (
        <div className="border border-warning bg-warning/10 p-4 rounded-sm flex items-start gap-3">
          <AlertTriangle
            className="w-5 h-5 text-warning shrink-0 mt-0.5"
            aria-hidden="true"
          />
          <div className="text-sm">
            <h2 className="font-semibold text-warning">
              {isDemo
                ? 'Prepared NE555 Demo — Review and Confirm'
                : isManualSource
                ? 'Student-Entered Circuit — Confirmation Required'
                : 'Confirmation Required — Circuit Not Yet Verified'}
            </h2>
            <p className="text-text-muted mt-0.5">
              {isDemo
                ? 'Review the prepared 5 V circuit, component values, and all 12 connections. The timing values below are calculated examples, not measurements from physical hardware.'
                : isManualSource
                ? 'Review the components, tolerances, and connections you entered. Correct anything that does not match your circuit before starting the diagnosis.'
                : 'Review the detected components, values, and connections below. Correct any missing or misread details before starting the diagnosis.'}
            </p>
          </div>
        </div>
      )}

      {circuitImageUrl && (
        <ChamferPanel label="UPLOADED CIRCUIT IMAGE">
          <img
            src={circuitImageUrl}
            alt="Uploaded circuit for confirmation"
            className="max-h-64 w-full object-contain bg-bg border border-border rounded-sm"
          />
        </ChamferPanel>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <ChamferPanel label="DETECTED TOPOLOGY & SUPPLY" accentBorder="warning">
          <div className="space-y-4">
            <div>
              <label
                htmlFor="conf-topology"
                className="block text-xs text-text-muted mb-1"
              >
                Topology
              </label>
              <input
                id="conf-topology"
                type="text"
                value={model.topology}
                disabled={inputsLocked}
                onChange={(e) =>
                  setModel((p) => ({ ...p, topology: e.target.value }))
                }
                className="w-full bg-surface-raised border border-border rounded-sm px-3 py-1.5 text-sm text-text"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label
                  htmlFor="conf-variant"
                  className="block text-xs text-text-muted mb-1"
                >
                  Timer IC
                </label>
                <input
                  id="conf-variant"
                  type="text"
                  value={model.variant}
                  disabled={inputsLocked}
                  onChange={(e) =>
                    setModel((p) => ({ ...p, variant: e.target.value }))
                  }
                  className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
                />
              </div>

              <div>
                <label
                  htmlFor="conf-vcc"
                  className="block text-xs text-text-muted mb-1"
                >
                  Supply voltage (V)
                </label>
                <input
                  id="conf-vcc"
                  type="number"
                  step="any"
                  min="0.1"
                  max="50"
                  value={model.vcc_volts ?? ''}
                  disabled={inputsLocked}
                  onChange={(e) =>
                    setModel((p) => ({
                      ...p,
                      vcc_volts: e.target.value ? Number(e.target.value) : null,
                    }))
                  }
                  placeholder="e.g. 9.0"
                  className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
                />
              </div>

              <div>
                <label
                  htmlFor="conf-vcc-tol"
                  className="block text-xs text-text-muted mb-1"
                >
                  Supply tolerance (±%)
                </label>
                <input
                  id="conf-vcc-tol"
                  type="number"
                  step="any"
                  min="0"
                  max="99"
                  value={model.vcc_tolerance_pct ?? ''}
                  disabled={inputsLocked}
                  onChange={(e) =>
                    setModel((p) => ({
                      ...p,
                      vcc_tolerance_pct: e.target.value
                        ? Number(e.target.value)
                        : null,
                    }))
                  }
                  placeholder="Optional"
                  className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
                />
              </div>
            </div>

            {(model.variant.trim().toUpperCase() === 'UNKNOWN' ||
              model.vcc_volts === null ||
              model.vcc_volts === undefined) && (
              <div className="border border-info/40 bg-info/10 p-2.5 rounded-sm text-xs text-text-muted">
                Specify the timer IC (for example <span className="font-mono text-text">NE555</span>) and supply voltage (for example <span className="font-mono text-text">5</span> V) to enable reference checks.
              </div>
            )}

            {model.missing_info.length > 0 && (
              <div className="border border-warning/50 bg-warning/5 p-3 rounded-sm space-y-1">
                <div className="font-display text-xs uppercase text-warning">
                  Missing Information
                </div>
                <ul className="list-disc list-inside text-xs text-text space-y-0.5">
                  {model.missing_info.map((m, idx) => (
                    <li key={idx}>{formatStudentText(m)}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </ChamferPanel>

        <ChamferPanel
          label="PIN CONNECTIONS"
          rightSlot={
            <button
              type="button"
              disabled={inputsLocked}
              onClick={addConnection}
              className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
            >
              <Plus className="w-3 h-3" aria-hidden="true" />
              Add Connection
            </button>
          }
        >
          {model.connections.length === 0 ? (
            <p className="text-sm text-text-muted">
              No connections were extracted from the photograph.
            </p>
          ) : (
            <ul className="space-y-2 max-h-80 overflow-y-auto pr-1">
              {model.connections.map((conn, idx) => (
                <li
                  key={idx}
                  className="border border-border bg-surface-raised/50 p-2.5 rounded-sm space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-1 min-w-0">
                      <input
                        type="text"
                        aria-label={`Connection ${idx + 1} from`}
                        value={conn.from_node}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateConnection(idx, { from_node: e.target.value })
                        }
                        className="w-28 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                      />
                      <span className="font-mono text-xs text-text-muted">→</span>
                      <input
                        type="text"
                        aria-label={`Connection ${idx + 1} to`}
                        value={conn.to_node}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateConnection(idx, { to_node: e.target.value })
                        }
                        className="w-28 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                      />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <ClaimTagBadge tag={conn.tag} />
                      <button
                        type="button"
                        disabled={inputsLocked}
                        aria-label={`Remove connection ${idx + 1}`}
                        onClick={() => removeConnection(idx)}
                        className="p-1 text-danger hover:bg-danger/10 rounded-sm disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                  <input
                    type="text"
                    aria-label={`Connection ${idx + 1} notes`}
                    value={conn.notes || ''}
                    disabled={inputsLocked}
                    placeholder="Connection notes..."
                    onChange={(e) =>
                      updateConnection(idx, { notes: e.target.value || null })
                    }
                    className="w-full bg-surface-raised border border-border rounded-sm px-2 py-1 text-xs text-text-muted"
                  />
                </li>
              ))}
            </ul>
          )}
        </ChamferPanel>
      </div>

      {isDemo && session.software_analysis && (
        <ChamferPanel
          label="CALCULATED NE555 TIMING EXAMPLE"
          rightSlot={
            <span className="px-2 py-0.5 text-[10px] font-mono uppercase border border-info/50 bg-info/10 text-info rounded-sm">
              Calculated — Not Hardware Measurements
            </span>
          }
        >
          {session.software_analysis.supported ? (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                <div>
                  <div className="text-text-muted">Frequency</div>
                  <div className="font-mono text-primary">
                    {session.software_analysis.frequency_hz} Hz
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">Period</div>
                  <div className="font-mono text-text">
                    {((session.software_analysis.period_s ?? 0) * 1000).toFixed(2)} ms
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">HIGH time</div>
                  <div className="font-mono text-text">
                    {((session.software_analysis.t_high_s ?? 0) * 1000).toFixed(2)} ms
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">LOW time</div>
                  <div className="font-mono text-text">
                    {((session.software_analysis.t_low_s ?? 0) * 1000).toFixed(2)} ms
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">Duty cycle</div>
                  <div className="font-mono text-text">
                    {session.software_analysis.output_waveform_duty_cycle}%
                  </div>
                </div>
              </div>
              <p className="text-text-muted">{session.software_analysis.notes}</p>
            </div>
          ) : (
            <p className="text-xs text-text-muted">
              {session.software_analysis.notes}
            </p>
          )}
        </ChamferPanel>
      )}

      <ChamferPanel
        label="DETECTED COMPONENTS"
        rightSlot={
          <button
            type="button"
            disabled={inputsLocked}
            onClick={addComponent}
            className="inline-flex items-center gap-1 px-2.5 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            Add Component
          </button>
        }
      >
        {model.components.length === 0 ? (
          <p className="text-sm text-text-muted">
            No components detected. Add components manually before confirming.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="border-b border-border text-xs text-text-muted">
                  <th className="py-2 pr-2">Name</th>
                  <th className="py-2 pr-2">Kind</th>
                  <th className="py-2 pr-2">Value</th>
                  <th className="py-2 pr-2">Unit</th>
                  <th className="py-2 pr-2">Tol (%)</th>
                  <th className="py-2 pr-2">Confidence</th>
                  <th className="py-2 pr-2">Tag</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {model.components.map((comp, idx) => (
                  <tr key={idx}>
                    <td className="py-2 pr-2">
                      <input
                        type="text"
                        aria-label={`Component ${idx + 1} name`}
                        value={comp.name}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateComponent(idx, { name: e.target.value })
                        }
                        className="w-24 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                      />
                    </td>
                    <td className="py-2 pr-2">
                      <input
                        type="text"
                        aria-label={`Component ${idx + 1} kind`}
                        value={comp.kind}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateComponent(idx, { kind: e.target.value })
                        }
                        className="w-24 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                      />
                    </td>
                    <td className="py-2 pr-2">
                      <input
                        type="number"
                        step="any"
                        aria-label={`Component ${idx + 1} value`}
                        value={comp.value ?? ''}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateComponent(idx, {
                            value: e.target.value ? Number(e.target.value) : null,
                          })
                        }
                        className="w-20 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text tabular-nums"
                      />
                    </td>
                    <td className="py-2 pr-2">
                              <select
                        aria-label={`Component ${idx + 1} unit`}
                        value={comp.unit ?? ''}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateComponent(idx, {
                            unit: e.target.value || null,
                          })
                        }
                        className="w-20 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                              >
                                <option value="">—</option>
                                {['Ohm', 'kOhm', 'MOhm', 'uF', 'nF', 'V', 'mA', 'Hz'].map((unit) => (
                                  <option key={unit} value={unit}>
                                    {formatMeasurementUnit(unit)}
                                  </option>
                                ))}
                              </select>
                    </td>
                    <td className="py-2 pr-2">
                      <input
                        type="number"
                        step="any"
                        min="0"
                        max="100"
                        aria-label={`Component ${idx + 1} tolerance`}
                        value={comp.tolerance_pct ?? ''}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateComponent(idx, {
                            tolerance_pct: e.target.value
                              ? Number(e.target.value)
                              : null,
                          })
                        }
                        className="w-16 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text tabular-nums"
                      />
                    </td>
                    <td className="py-2 pr-2 font-mono text-xs text-text-muted tabular-nums">
                      {(comp.confidence * 100).toFixed(0)}%
                    </td>
                    <td className="py-2 pr-2">
                      <ClaimTagBadge tag={comp.tag} />
                    </td>
                    <td className="py-2 text-right">
                      <button
                        type="button"
                        disabled={inputsLocked}
                        aria-label={`Remove ${comp.name}`}
                        onClick={() => removeComponent(idx)}
                        className="p-1 text-danger hover:bg-danger/10 rounded-sm disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </ChamferPanel>

      {error && (
        <div
          role="alert"
          className="border border-danger bg-danger/10 text-danger p-3 rounded-sm text-sm font-mono"
        >
          {error}
        </div>
      )}

      {submitting ? (
        <LoadingSkeleton message="Analysing evidence..." />
      ) : (
        <div className="flex flex-wrap justify-end gap-3">
          {savedConfirmedOnServer ? (
            <>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => handleConfirm(true)}
                className="px-4 py-2.5 border border-warning text-warning hover:bg-warning/10 font-semibold text-sm rounded-sm disabled:opacity-40"
              >
                Continue with Manual Entry
              </button>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => handleConfirm(false)}
                className="chamfer inline-flex items-center gap-2 px-5 py-2.5 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <RefreshCw className="w-4 h-4" aria-hidden="true" />
                Retry Initial Diagnosis
              </button>
            </>
          ) : isManualMode ? (
            <button
              type="button"
              disabled={submitting}
              aria-busy={submitting}
              onClick={() => setDialogOpen(true)}
              className="chamfer inline-flex items-center gap-2 px-5 py-2.5 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
              {isDemo
                ? 'Confirm Circuit & Start NE555 Demo'
                : 'Confirm Circuit & Start Manual Diagnosis'}
            </button>
          ) : (
            <>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => handleConfirm(true)}
                className="px-4 py-2.5 border border-border text-text hover:bg-surface-raised text-sm rounded-sm disabled:opacity-40"
              >
                Continue with Manual Entry
              </button>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => setDialogOpen(true)}
                className="chamfer inline-flex items-center gap-2 px-5 py-2.5 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                Confirm Circuit &amp; Start Diagnosis
              </button>
            </>
          )}
        </div>
      )}

      <ConfirmDialog
        open={dialogOpen}
        title="Confirm Circuit Model"
        description={
          isDemo
            ? 'Confirm the prepared NE555 example to begin the checks. The timing values are calculated examples, not physical measurements.'
            : isManualMode
            ? 'Confirming will lock this student-entered circuit for the diagnosis. No external explanation service is used. Proceed?'
            : 'Confirming will lock this circuit as the reference for the diagnosis and expected readings. Proceed?'
        }
        confirmLabel={
          isDemo
            ? 'Confirm & Start NE555 Example'
            : isManualMode
              ? 'Confirm & Start Manual Mode'
              : 'Confirm & Generate Tests'
        }
        busy={submitting}
        onConfirm={() => handleConfirm(isManualMode)}
        onCancel={() => setDialogOpen(false)}
      />
    </div>
  )
}
